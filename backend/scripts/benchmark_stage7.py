"""Stage 7 performance benchmark: Direct MySQL vs Redis cache HIT, and HTTP redirect comparison.

Clearly distinguishes:
  1. Direct data-layer lookup (MySQL `get_url_by_short_code` vs Redis `get_cached_url`)
  2. Full FastAPI HTTP redirect (`GET /{short_code}` uncached MySQL vs cached Redis HIT)

Uses a temporary URL record and cleans up both MySQL and Redis afterward.
"""

import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Ensure `backend/` is on sys.path when running as `python scripts/benchmark_stage7.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cache import build_url_cache_key, get_cached_url, set_cached_url  # noqa: E402
from app.crud import get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.redis_client import get_redis_client  # noqa: E402

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
DIRECT_WARMUP = 10
DIRECT_ITERATIONS = 200
HTTP_WARMUP = 10
HTTP_ITERATIONS = 100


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
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def _summarize(samples_ms: list[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)
    p95_index = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return {
        "avg_ms": round(statistics.mean(ordered), 3),
        "median_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[p95_index], 3),
    }


def main() -> int:
    r = get_redis_client()
    assert r.ping() is True, "Redis must be running to run Stage 7 benchmark."

    # Create a single temporary benchmark URL via the API
    st, txt = _request(
        "POST",
        "/api/urls",
        {"original_url": "https://example.com/stage7-benchmark-target"},
    )
    assert st == 201, (st, txt)
    bench_code = json.loads(txt)["short_code"]
    cache_key = build_url_cache_key(bench_code)

    db = SessionLocal()
    try:
        # --- Benchmark A: Direct Data-Layer Lookup (MySQL vs Redis) ---
        # Warm-up direct MySQL (fresh Session per lookup so identity map isn't reused)
        for _ in range(DIRECT_WARMUP):
            s = SessionLocal()
            try:
                assert get_url_by_short_code(s, bench_code) is not None
            finally:
                s.close()

        mysql_direct_ms: list[float] = []
        for _ in range(DIRECT_ITERATIONS):
            s = SessionLocal()
            try:
                t0 = time.perf_counter()
                row = get_url_by_short_code(s, bench_code)
                elapsed = (time.perf_counter() - t0) * 1000.0
                assert row is not None
                mysql_direct_ms.append(elapsed)
            finally:
                s.close()

        # Populate & warm up direct Redis cache HIT
        set_cached_url(
            short_code=bench_code,
            original_url="https://example.com/stage7-benchmark-target",
            expires_at=None,
            record_metrics=False,
        )
        for _ in range(DIRECT_WARMUP):
            cached, expired = get_cached_url(bench_code, record_metrics=False)
            assert cached is not None and not expired

        redis_direct_ms: list[float] = []
        for _ in range(DIRECT_ITERATIONS):
            t0 = time.perf_counter()
            cached, expired = get_cached_url(bench_code, record_metrics=False)
            elapsed = (time.perf_counter() - t0) * 1000.0
            assert cached is not None and not expired
            redis_direct_ms.append(elapsed)

        # --- Benchmark B: Complete HTTP GET /{short_code} Redirect ---
        _, metrics_before_txt = _request("GET", "/metrics/cache")
        metrics_before = json.loads(metrics_before_txt)

        # Warm-up HTTP path
        for _ in range(HTTP_WARMUP):
            st_w, _ = _request("GET", f"/{bench_code}")
            assert st_w == 302

        # B1: HTTP uncached (delete key before timing each request so MySQL path runs)
        http_uncached_ms: list[float] = []
        for _ in range(HTTP_ITERATIONS):
            r.delete(cache_key)
            t0 = time.perf_counter()
            st_u, _ = _request("GET", f"/{bench_code}")
            elapsed = (time.perf_counter() - t0) * 1000.0
            assert st_u == 302
            http_uncached_ms.append(elapsed)

        # B2: HTTP cached (Redis HIT path)
        st_seed, _ = _request("GET", f"/{bench_code}")
        assert st_seed == 302
        http_cached_ms: list[float] = []
        for _ in range(HTTP_ITERATIONS):
            t0 = time.perf_counter()
            st_c, _ = _request("GET", f"/{bench_code}")
            elapsed = (time.perf_counter() - t0) * 1000.0
            assert st_c == 302
            http_cached_ms.append(elapsed)

        _, metrics_after_txt = _request("GET", "/metrics/cache")
        metrics_after = json.loads(metrics_after_txt)

        mysql_stats = _summarize(mysql_direct_ms)
        redis_stats = _summarize(redis_direct_ms)
        http_miss_stats = _summarize(http_uncached_ms)
        http_hit_stats = _summarize(http_cached_ms)

        print("\n=== Stage 7 Benchmark Results ===")
        print(f"Target short_code: {bench_code}")
        print(f"\n[1] Direct Lookup ({DIRECT_ITERATIONS} iterations, {DIRECT_WARMUP} warmup):")
        print(f"  MySQL direct lookup : {mysql_stats}")
        print(f"  Redis cache HIT     : {redis_stats}")
        print(f"\n[2] Full HTTP Redirect GET /{bench_code} ({HTTP_ITERATIONS} iterations, {HTTP_WARMUP} warmup):")
        print(f"  HTTP uncached (MISS): {http_miss_stats}")
        print(f"  HTTP cached   (HIT) : {http_hit_stats}")
        print("\n[3] Server Cache Metrics Delta During HTTP Benchmark:")
        print(
            {
                "hits_delta": metrics_after["cache_hits"] - metrics_before["cache_hits"],
                "misses_delta": metrics_after["cache_misses"] - metrics_before["cache_misses"],
                "redis_errors_delta": metrics_after["redis_errors"] - metrics_before["redis_errors"],
                "mysql_fallbacks_delta": metrics_after["mysql_fallbacks"] - metrics_before["mysql_fallbacks"],
            }
        )
        return 0
    finally:
        r.delete(cache_key)
        db.rollback()
        row = get_url_by_short_code(db, bench_code)
        if row is not None:
            db.delete(row)
        db.commit()
        db.close()
        print(f"\n[PASS] Cleaned up benchmark record {bench_code} from MySQL and Redis.")


if __name__ == "__main__":
    raise SystemExit(main())
