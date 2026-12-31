"""Stage 7 verification suite: Redis cache-aside, TTL, invalidation, fallback, concurrency, and metrics.

Uses only Python stdlib + installed packages (redis, fastapi, sqlalchemy).
Expects the FastAPI server to be running at http://127.0.0.1:8000 (configurable via CLI arg)
with Redis running on REDIS_HOST:REDIS_PORT and RATE_LIMIT_REQUESTS high enough for the test batch.
"""

import json
import logging
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import redis
from redis.exceptions import ConnectionError as RedisConnectionError

# Ensure `backend/` is on sys.path when running as `python scripts/test_stage7.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cache import (  # noqa: E402
    build_url_cache_key,
    cache_metrics,
    compute_cache_ttl,
    logger as cache_logger,
)
from app.config import get_cache_ttl_seconds  # noqa: E402
from app.crud import create_url, get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import (  # noqa: E402
    create_short_url,
    redirect_to_original_url,
    update_url,
)
from app.redis_client import get_redis_client  # noqa: E402
from app.schemas import URLCreateRequest, URLUpdateRequest  # noqa: E402

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirectHandler(),
)


def _request(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        with _opener.open(req) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8")


def _get_header(headers: dict[str, str], name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def _get_metrics() -> dict:
    st, _, txt = _request("GET", "/metrics/cache")
    assert st == 200, (st, txt)
    return json.loads(txt)


def main() -> int:
    db = SessionLocal()
    r = get_redis_client()
    created_codes: list[str] = []

    def track(code: str) -> None:
        if code not in created_codes:
            created_codes.append(code)

    try:
        # Ensure Redis is live before running Stage 7 cache tests
        assert r.ping() is True

        # Create primary URL via API
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/stage7-primary"},
        )
        assert st == 201, (st, txt)
        code1 = json.loads(txt)["short_code"]
        track(code1)
        r.delete(build_url_cache_key(code1))

        # 1. First request produces cache MISS
        m_before = _get_metrics()
        st, hdr, _ = _request("GET", f"/{code1}")
        assert st == 302 and _get_header(hdr, "Location") == "https://example.com/stage7-primary"
        m_after_miss = _get_metrics()
        assert m_after_miss["cache_misses"] == m_before["cache_misses"] + 1
        assert m_after_miss["cache_hits"] == m_before["cache_hits"]
        print("[PASS] 1. First redirect request produced cache MISS and returned 302")

        # 2 & 3. Second request produces cache HIT + Redis holds expected mapping
        raw_cached = r.get(build_url_cache_key(code1))
        assert raw_cached is not None
        cached_obj = json.loads(raw_cached)
        assert cached_obj["original_url"] == "https://example.com/stage7-primary"
        assert cached_obj["expires_at"] is None

        st, hdr, _ = _request("GET", f"/{code1}")
        assert st == 302 and _get_header(hdr, "Location") == "https://example.com/stage7-primary"
        m_after_hit = _get_metrics()
        assert m_after_hit["cache_hits"] == m_after_miss["cache_hits"] + 1
        assert m_after_hit["cache_misses"] == m_after_miss["cache_misses"]
        print("[PASS] 2 & 3. Second request produced cache HIT; Redis contains url:<code> mapping")

        # 4. Different short codes return different URLs
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/stage7-secondary"},
        )
        assert st == 201, (st, txt)
        code2 = json.loads(txt)["short_code"]
        track(code2)
        st2, hdr2, _ = _request("GET", f"/{code2}")
        assert st2 == 302 and _get_header(hdr2, "Location") == "https://example.com/stage7-secondary"
        assert _get_header(hdr2, "Location") != _get_header(hdr, "Location")
        print("[PASS] 4. Different short codes return different target URLs")

        # 5. Cache TTL correctly assigned (default TTL & bounded expiration TTL)
        default_ttl = get_cache_ttl_seconds()
        ttl1 = r.ttl(build_url_cache_key(code1))
        assert 0 < ttl1 <= default_ttl, f"Expected 0 < ttl <= {default_ttl}, got {ttl1}"

        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/stage7-exp-1h", "expires_in_hours": 1},
        )
        assert st == 201
        exp_1h_code = json.loads(txt)["short_code"]
        track(exp_1h_code)
        assert _request("GET", f"/{exp_1h_code}")[0] == 302
        ttl_1h = r.ttl(build_url_cache_key(exp_1h_code))
        assert 0 < ttl_1h <= min(default_ttl, 3600), f"Unexpected TTL for 1h URL: {ttl_1h}"

        short_future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=120)
        bounded_ttl = compute_cache_ttl(short_future)
        assert bounded_ttl is not None and 0 < bounded_ttl <= 120
        print(f"[PASS] 5. Cache TTL assigned accurately (permanent ttl={ttl1}s, 1h ttl={ttl_1h}s)")

        # 6 & 7. URL expiration respected in real time & expired URLs return HTTP 410 (never cached)
        short_lived_code = "s7Exp3s"
        exp_in_3s = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=3)
        create_url(
            db,
            original_url="https://example.com/stage7-short-lived",
            short_code=short_lived_code,
            is_active=True,
            expires_at=exp_in_3s,
        )
        track(short_lived_code)
        assert _request("GET", f"/{short_lived_code}")[0] == 302
        ttl_short = r.ttl(build_url_cache_key(short_lived_code))
        assert 0 < ttl_short <= 3, f"Expected TTL <= 3s, got {ttl_short}"
        time.sleep(3.2)
        assert _request("GET", f"/{short_lived_code}")[0] == 410
        assert r.get(build_url_cache_key(short_lived_code)) is None
        print("[PASS] 6 & 7. URL expiration respected by Redis TTL and HTTP 410 returned (not cached)")

        # 8. Deactivation invalidates the cache and blocks redirects with 410
        assert r.exists(build_url_cache_key(code1)) == 1
        st, _, txt = _request("PATCH", f"/api/urls/{code1}", {"is_active": False})
        assert st == 200 and json.loads(txt)["is_active"] is False
        assert r.exists(build_url_cache_key(code1)) == 0
        assert _request("GET", f"/{code1}")[0] == 410
        assert r.exists(build_url_cache_key(code1)) == 0
        print("[PASS] 8. Deactivation invalidated Redis key and blocked redirect with 410")

        # 9. Reactivation does not use stale data; reloads from MySQL and caches again
        st, _, txt = _request("PATCH", f"/api/urls/{code1}", {"is_active": True})
        assert st == 200 and json.loads(txt)["is_active"] is True
        assert r.exists(build_url_cache_key(code1)) == 0
        st, hdr, _ = _request("GET", f"/{code1}")
        assert st == 302 and _get_header(hdr, "Location") == "https://example.com/stage7-primary"
        assert r.exists(build_url_cache_key(code1)) == 1
        print("[PASS] 9. Reactivation reloaded active URL from MySQL and refreshed Redis cache")

        # 10. Missing short codes return HTTP 404 and are not cached
        missing_code = "missingS7Code"
        assert _request("GET", f"/{missing_code}")[0] == 404
        assert r.exists(build_url_cache_key(missing_code)) == 0
        print("[PASS] 10. Missing short code returned 404 and was not cached")

        # 14. Case-sensitive aliases map to distinct Redis keys and target URLs
        alias_upper = "Stage7Case"
        alias_lower = "stage7case"
        st_u, _, _ = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/case-upper", "custom_alias": alias_upper},
        )
        st_l, _, _ = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/case-lower", "custom_alias": alias_lower},
        )
        assert st_u == 201 and st_l == 201
        track(alias_upper)
        track(alias_lower)

        st1, hdr1, _ = _request("GET", f"/{alias_upper}")
        st2, hdr2, _ = _request("GET", f"/{alias_lower}")
        assert st1 == 302 and _get_header(hdr1, "Location") == "https://example.com/case-upper"
        assert st2 == 302 and _get_header(hdr2, "Location") == "https://example.com/case-lower"
        assert json.loads(r.get(build_url_cache_key(alias_upper)))["original_url"] == "https://example.com/case-upper"
        assert json.loads(r.get(build_url_cache_key(alias_lower)))["original_url"] == "https://example.com/case-lower"
        print("[PASS] 14. Case-sensitive aliases stored under distinct Redis keys and redirect accurately")

        # 15. Concurrent cache misses do not produce incorrect results
        conc_code = code2
        r.delete(build_url_cache_key(conc_code))
        barrier = threading.Barrier(15)

        def hit_redirect(_: int):
            barrier.wait(timeout=5)
            st_c, hdr_c, _ = _request("GET", f"/{conc_code}")
            return st_c, _get_header(hdr_c, "Location")

        with ThreadPoolExecutor(max_workers=15) as pool:
            conc_results = list(pool.map(hit_redirect, range(15)))
        assert all(
            st_c == 302 and loc == "https://example.com/stage7-secondary"
            for st_c, loc in conc_results
        ), conc_results
        assert json.loads(r.get(build_url_cache_key(conc_code)))["original_url"] == "https://example.com/stage7-secondary"
        print("[PASS] 15. 15 concurrent cache-miss requests all returned 302 with consistent cached state")

        # 11, 12, 13. Redis unavailable: MySQL fallback, URL creation, and URL management still work
        # Test via unreachable Redis client patched into get_redis_client() + verify sanitized logs
        down_client = redis.Redis(
            host="127.0.0.1",
            port=6399,
            db=0,
            decode_responses=True,
            socket_connect_timeout=0.3,
            socket_timeout=0.3,
        )
        cache_logs: list[str] = []

        class _ListHandler(logging.Handler):
            def emit(self, record):
                cache_logs.append(self.format(record))

        ch = _ListHandler()
        ch.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        cache_logger.addHandler(ch)
        old_prop = cache_logger.propagate
        cache_logger.propagate = False

        metrics_before_down = cache_metrics.snapshot()
        try:
            with patch("app.cache.get_redis_client", return_value=down_client):
                # 11. Redirect falls back to MySQL when Redis GET and SET fail
                redir_resp = redirect_to_original_url(short_code=code1, db=db)
                assert redir_resp.status_code == 302
                assert redir_resp.headers["location"] == "https://example.com/stage7-primary"

                # 12. URL creation works while Redis is down
                created_down = create_short_url(
                    URLCreateRequest(original_url="https://example.com/stage7-redis-down"),
                    db=db,
                )
                track(created_down.short_code)
                assert created_down.short_code

                # 13. URL management (PATCH deactivation) succeeds even when Redis invalidation fails
                updated_down = update_url(
                    short_code=created_down.short_code,
                    payload=URLUpdateRequest(is_active=False),
                    db=db,
                )
                assert updated_down.is_active is False

            metrics_after_down = cache_metrics.snapshot()
            assert metrics_after_down["mysql_fallbacks"] == metrics_before_down["mysql_fallbacks"] + 1
            assert metrics_after_down["redis_errors"] >= metrics_before_down["redis_errors"] + 3
            for log_line in cache_logs:
                for forbidden in ("127.0.0.1", "6399", "6379", "password"):
                    assert forbidden not in log_line, f"Leaked {forbidden!r} in cache log: {log_line!r}"
        finally:
            cache_logger.removeHandler(ch)
            cache_logger.propagate = old_prop

        print("[PASS] 11, 12, 13. Redis unavailable: redirect fallback, URL creation, and PATCH management succeeded with sanitized logs")

        # 16. Cache metrics endpoint accuracy & no infrastructure details exposed
        final_metrics = _get_metrics()
        expected_keys = {
            "cache_hits",
            "cache_misses",
            "redis_errors",
            "mysql_fallbacks",
            "hit_rate_percent",
        }
        assert set(final_metrics.keys()) == expected_keys, final_metrics
        assert final_metrics["cache_hits"] >= 2
        assert final_metrics["cache_misses"] >= 6
        raw_metrics_text = json.dumps(final_metrics).lower()
        for forbidden in ("127.0.0.1", "6379", "3306", "password", "root", "url_shortener"):
            assert forbidden not in raw_metrics_text
        print(f"[PASS] 16. Cache metrics endpoint verified cleanly: {final_metrics}")

        return 0
    finally:
        db.rollback()
        for code in created_codes:
            r.delete(build_url_cache_key(code))
            row = get_url_by_short_code(db, code)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()
        print(f"[PASS] Cleaned up {len(created_codes)} temporary MySQL row(s) and Redis key(s).")


if __name__ == "__main__":
    raise SystemExit(main())
