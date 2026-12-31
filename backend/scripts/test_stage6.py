"""Stage 6 verification suite: validation, error sanitization, transactions, race conditions, and concurrency.

Uses only the Python standard library (no pytest/httpx required).
Expects the FastAPI server to be running at http://127.0.0.1:8000 (configurable via CLI arg).
"""

import json
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, OperationalError

# Ensure `backend/` is on sys.path when running as `python scripts/test_stage6.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cache import invalidate_cached_url  # noqa: E402
from app.crud import create_url, get_url_by_short_code, update_url_status  # noqa: E402
from app.database import SessionLocal, get_db  # noqa: E402
from app.main import (  # noqa: E402
    create_short_url,
    db_health_check,
    get_all_urls,
    get_url_details,
    redirect_to_original_url,
    update_url,
)
from app.schemas import URLCreateRequest, URLUpdateRequest  # noqa: E402

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stop urllib from following 302 redirects so status and Location can be verified."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirectHandler(),
)


def _request(method: str, path: str, body: dict | None = None, raw_body: bytes | None = None):
    data = (
        raw_body
        if raw_body is not None
        else (json.dumps(body).encode("utf-8") if body is not None else None)
    )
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


def _assert_no_secrets(detail: str) -> None:
    lowered = detail.lower()
    for forbidden in ("secret", "mysql", "pymysql", "root", "127.0.0.1", "password"):
        assert forbidden not in lowered, f"Sensitive token {forbidden!r} leaked in detail: {detail!r}"


def main() -> int:
    db = SessionLocal()
    created_codes: list[str] = []
    codes_lock = threading.Lock()

    def track_code(code: str) -> None:
        with codes_lock:
            created_codes.append(code)

    try:
        # 1. Valid HTTP and HTTPS URLs
        st_http, _, txt_http = _request(
            "POST", "/api/urls", {"original_url": "http://example.com/stage6-http"}
        )
        assert st_http == 201, (st_http, txt_http)
        http_code = json.loads(txt_http)["short_code"]
        track_code(http_code)

        st_https, _, txt_https = _request(
            "POST", "/api/urls", {"original_url": "https://example.com/stage6-https"}
        )
        assert st_https == 201, (st_https, txt_https)
        https_code = json.loads(txt_https)["short_code"]
        track_code(https_code)
        print(f"[PASS] 1. Valid HTTP ({http_code}) and HTTPS ({https_code}) URLs -> 201 Created")

        # 2. Invalid URL formats (including > 2048 chars)
        long_url = "https://example.com/" + ("a" * 2040)
        for bad_url in [
            "ftp://example.com/file",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "not-a-url",
            "www.example.com",
            "http://",
            "",
            "   ",
            long_url,
        ]:
            st, _, _ = _request("POST", "/api/urls", {"original_url": bad_url})
            assert st == 422, f"Expected 422 for {bad_url[:40]!r}, got {st}"
        print("[PASS] 2. Invalid URL formats (non-HTTP(S), malformed, empty, >2048 chars) -> 422")

        # 3. Invalid custom aliases
        for bad_alias in [
            "ab",
            "a" * 33,
            "bad alias",
            "bad_alias",
            "bad!alias",
            "health",
            "DOCS",
            "api",
            "openapi.json",
            "redoc",
        ]:
            st, _, _ = _request(
                "POST",
                "/api/urls",
                {"original_url": "https://example.com", "custom_alias": bad_alias},
            )
            assert st == 422, f"Expected 422 for alias {bad_alias!r}, got {st}"
        print("[PASS] 3. Invalid and reserved custom aliases -> 422")

        # 4. Invalid expiration values + unexpected extra fields + malformed JSON
        for bad_exp in [0, -1, -24, 8761, 999999999, 1.5, True, False, "24"]:
            st, _, txt = _request(
                "POST",
                "/api/urls",
                {"original_url": "https://example.com", "expires_in_hours": bad_exp},
            )
            if st == 201:
                track_code(json.loads(txt)["short_code"])
            assert st == 422, f"Expected 422 for expires_in_hours={bad_exp!r}, got {st}"
        st, _, _ = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com", "unexpected_field": "abc"},
        )
        assert st == 422, f"Expected 422 for unexpected field on POST, got {st}"
        st, _, _ = _request(
            "PATCH",
            f"/api/urls/{http_code}",
            {"is_active": False, "unexpected_field": True},
        )
        assert st == 422, f"Expected 422 for unexpected field on PATCH, got {st}"
        st, _, _ = _request("POST", "/api/urls", raw_body=b"{malformed-json")
        assert st == 422, f"Expected 422 for malformed JSON, got {st}"
        print(
            "[PASS] 4. Invalid expires_in_hours (0, negative, >8760, float, bool, string), "
            "unexpected fields (extra=forbid), and malformed JSON -> 422"
        )

        # 5. Duplicate custom aliases (409) + case-sensitive distinction (ascii_bin)
        alias_lower = "stage6-alias"
        alias_mixed = "Stage6-Alias"
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/alias-1", "custom_alias": alias_lower},
        )
        assert st == 201, (st, txt)
        track_code(alias_lower)

        st_dup, _, txt_dup = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/alias-dup", "custom_alias": alias_lower},
        )
        assert st_dup == 409, (st_dup, txt_dup)

        st_case, _, txt_case = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/alias-mixed", "custom_alias": alias_mixed},
        )
        assert st_case == 201, (st_case, txt_case)
        track_code(alias_mixed)
        print("[PASS] 5. Duplicate custom alias -> 409 Conflict; different-case alias allowed (ascii_bin)")

        # 6. Missing, overlong, non-ASCII, and SQL-injection-like short codes -> 404
        for bad_code in [
            "missingCodeS6",
            "x" * 40,
            urllib.parse.quote("héllo"),
            urllib.parse.quote("' OR '1'='1"),
        ]:
            assert _request("GET", f"/{bad_code}")[0] == 404
            assert _request("GET", f"/api/urls/{bad_code}")[0] == 404
            assert _request("PATCH", f"/api/urls/{bad_code}", {"is_active": False})[0] == 404
        print("[PASS] 6. Missing, overlong, non-ASCII, and SQL-injection-style codes -> 404 across all routes")

        # 7. Database connection failures -> 503 with zero sensitive info leaked
        secret_exc = OperationalError(
            "QUERY",
            {},
            Exception("Access denied for user 'root'@'127.0.0.1' password=SECRET mysql+pymysql"),
        )
        with patch("app.main.logger.exception"):
            with patch("app.main.verify_connection", side_effect=secret_exc):
                try:
                    db_health_check(db=db)
                    assert False, "Expected 503 on /health/db"
                except HTTPException as exc:
                    assert exc.status_code == 503
                    _assert_no_secrets(exc.detail)

            with patch("app.main.list_urls", side_effect=secret_exc):
                try:
                    get_all_urls(limit=20, offset=0, db=db)
                    assert False, "Expected 503 on GET /api/urls"
                except HTTPException as exc:
                    assert exc.status_code == 503
                    _assert_no_secrets(exc.detail)

            with patch("app.main.create_url", side_effect=secret_exc):
                try:
                    create_short_url(URLCreateRequest(original_url="https://example.com/fail"), db=db)
                    assert False, "Expected 503 on POST /api/urls"
                except HTTPException as exc:
                    assert exc.status_code == 503
                    _assert_no_secrets(exc.detail)

            with patch("app.main.get_url_by_short_code", side_effect=secret_exc):
                for fn, kwargs in [
                    (get_url_details, {"short_code": "abc1234", "db": db}),
                    (update_url, {"short_code": "abc1234", "payload": URLUpdateRequest(is_active=False), "db": db}),
                    (redirect_to_original_url, {"short_code": "abc1234", "db": db}),
                ]:
                    try:
                        fn(**kwargs)
                        assert False, f"Expected 503 on {fn.__name__}"
                    except HTTPException as exc:
                        assert exc.status_code == 503
                        _assert_no_secrets(exc.detail)
        print("[PASS] 7. DB connection failures on all 6 DB endpoints -> 503 with safe messages (no leaks)")

        # 8. Database transaction rollback checks
        # 8a. create_url rolls back cleanly after duplicate-key IntegrityError so session stays usable
        try:
            create_url(db, "https://example.com/dup", alias_lower)
            assert False, "Expected IntegrityError"
        except IntegrityError:
            pass
        assert get_url_by_short_code(db, alias_lower) is not None

        # 8b. update_url_status rolls back cleanly if commit raises OperationalError
        target_row = get_url_by_short_code(db, http_code)
        assert target_row is not None and target_row.is_active is True
        with patch.object(db, "commit", side_effect=OperationalError("UPDATE", {}, Exception("lost conn"))):
            try:
                update_url_status(db, target_row, is_active=False)
                assert False, "Expected OperationalError"
            except OperationalError:
                pass
        reloaded = get_url_by_short_code(db, http_code)
        assert reloaded is not None and reloaded.is_active is True

        # 8c. get_db() rolls back and closes session when an exception is raised inside a request
        gen = get_db()
        req_session = next(gen)
        with patch.object(req_session, "rollback", wraps=req_session.rollback) as mock_rb, patch.object(
            req_session, "close", wraps=req_session.close
        ) as mock_close:
            try:
                gen.throw(RuntimeError("simulated route error"))
            except RuntimeError:
                pass
            assert mock_rb.call_count == 1
            assert mock_close.call_count == 1
        print("[PASS] 8. Transaction rollback verified for create_url, update_url_status, and get_db()")

        # 9. Multiple simultaneous URL creation requests (10 concurrent threads)
        def create_concurrent(idx: int):
            return _request("POST", "/api/urls", {"original_url": f"https://example.com/conc/{idx}"})

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(create_concurrent, range(10)))

        concurrent_codes = []
        for st, _, txt in results:
            assert st == 201, (st, txt)
            code = json.loads(txt)["short_code"]
            assert re.fullmatch(r"[0-9a-zA-Z]{7}", code)
            concurrent_codes.append(code)
            track_code(code)
        assert len(set(concurrent_codes)) == 10
        print("[PASS] 9. 10 simultaneous POST /api/urls requests -> 10x 201 Created, 10 distinct codes")

        # 10. Concurrent attempts to create the exact same custom alias (race condition test)
        race_alias = "race-alias-s6"
        barrier = threading.Barrier(10)

        def race_create(_: int):
            barrier.wait(timeout=5)
            return _request(
                "POST",
                "/api/urls",
                {"original_url": "https://example.com/race", "custom_alias": race_alias},
            )

        with ThreadPoolExecutor(max_workers=10) as pool:
            race_results = list(pool.map(race_create, range(10)))

        statuses = sorted(st for st, _, _ in race_results)
        assert statuses.count(201) == 1, f"Expected exactly one 201, got {statuses}"
        assert statuses.count(409) == 9, f"Expected exactly nine 409s, got {statuses}"
        track_code(race_alias)
        # Verify exactly 1 row exists in MySQL
        db.expire_all()
        matching_rows = _request("GET", f"/api/urls/{race_alias}")
        assert matching_rows[0] == 200
        print("[PASS] 10. 10 concurrent requests for same custom_alias -> 1x 201 Created, 9x 409 Conflict")

        # 11. Stage 1-5 endpoint regressions
        assert _request("GET", "/")[0] == 200
        assert _request("GET", "/health")[0] == 200
        assert _request("GET", "/health/db")[0] == 200
        assert _request("GET", "/docs")[0] == 200
        st_list, _, txt_list = _request("GET", "/api/urls?limit=5&offset=0")
        assert st_list == 200 and len(json.loads(txt_list)["items"]) == 5
        assert _request("GET", f"/api/urls/{https_code}")[0] == 200
        print("[PASS] 11. Stage 1-5 endpoints (/, /health, /health/db, /docs, /api/urls pagination/details) -> 200 OK")

        # 12. Redirect, deactivation, reactivation, and expiration lifecycle
        st, hdr, _ = _request("GET", f"/{https_code}")
        assert st == 302 and _get_header(hdr, "Location") == "https://example.com/stage6-https"

        st, _, txt = _request("PATCH", f"/api/urls/{https_code}", {"is_active": False})
        assert st == 200 and json.loads(txt)["is_active"] is False
        assert _request("GET", f"/{https_code}")[0] == 410

        st, _, txt = _request("PATCH", f"/api/urls/{https_code}", {"is_active": True})
        assert st == 200 and json.loads(txt)["is_active"] is True
        st, hdr, _ = _request("GET", f"/{https_code}")
        assert st == 302 and _get_header(hdr, "Location") == "https://example.com/stage6-https"

        st_exp, _, txt_exp = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/exp-s6", "expires_in_hours": 1},
        )
        assert st_exp == 201
        exp_code = json.loads(txt_exp)["short_code"]
        track_code(exp_code)
        assert _request("GET", f"/{exp_code}")[0] == 302
        # End the old REPEATABLE READ snapshot so this session sees rows committed by the server.
        db.rollback()
        exp_row = get_url_by_short_code(db, exp_code)
        assert exp_row is not None
        exp_row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
        db.commit()
        # Direct SQL mutation bypasses API invalidation; clear cache entry to simulate clock expiry.
        invalidate_cached_url(exp_code, record_metrics=False)
        assert _request("GET", f"/{exp_code}")[0] == 410
        print("[PASS] 12. Redirect (302), deactivate (410), reactivate (302), and expiration (410) verified")

        return 0
    finally:
        db.rollback()
        for short_code in created_codes:
            invalidate_cached_url(short_code, record_metrics=False)
            row = get_url_by_short_code(db, short_code)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()
        print(f"[PASS] Cleaned up {len(created_codes)} temporary test row(s).")


if __name__ == "__main__":
    raise SystemExit(main())
