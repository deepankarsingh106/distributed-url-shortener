"""Stage 6.1 verification suite: Sliding Window Log IP rate limiting on POST /api/urls.

Uses only the Python standard library (no pytest/httpx required).
Expects the FastAPI server to be running at http://127.0.0.1:8000 with default
RATE_LIMIT_REQUESTS=10 and RATE_LIMIT_WINDOW_SECONDS=60 (configurable via CLI arg).
"""

import json
import os
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

# Ensure `backend/` is on sys.path when running as `python scripts/test_stage6_1.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_rate_limit_settings  # noqa: E402
from app.crud import count_urls, get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import create_short_url  # noqa: E402
from app.schemas import URLCreateRequest  # noqa: E402
from app.security.rate_limiter import SlidingWindowRateLimiter  # noqa: E402

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


class _FakeClock:
    """Controllable monotonic clock so sliding-window tests run instantaneously."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirectHandler(),
)


def _request(method: str, path: str, body: dict | None = None, extra_headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if extra_headers:
        headers.update(extra_headers)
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


def main() -> int:
    # --- Part A: Isolated unit tests for SlidingWindowRateLimiter & config ---
    # 1. First request is allowed
    clock = _FakeClock()
    limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=10, clock=clock)
    allowed, retry_after = limiter.allow_request("10.0.0.1")
    assert allowed is True and retry_after == 0
    print("[PASS] 1. First request is allowed")

    # 2. Requests within the configured limit are allowed
    assert limiter.allow_request("10.0.0.1") == (True, 0)
    assert limiter.allow_request("10.0.0.1") == (True, 0)
    print("[PASS] 2. Requests within configured limit (3/10s) are allowed")

    # 3 & 6. Request exceeding the limit returns blocked + meaningful Retry-After
    clock.advance(2.5)
    allowed, retry_after = limiter.allow_request("10.0.0.1")
    assert allowed is False
    # Oldest request at t=1000 expires at t=1010; remaining at t=1002.5 is 7.5s -> ceil = 8
    assert retry_after == 8, f"Expected retry_after=8, got {retry_after}"
    print(f"[PASS] 3 & 6 (unit). Exceeding limit blocked with retry_after={retry_after}s")

    # 4. Different client IPs have independent limits
    assert limiter.allow_request("10.0.0.2") == (True, 0)
    assert limiter.allow_request("10.0.0.2") == (True, 0)
    assert limiter.allow_request("10.0.0.2") == (True, 0)
    assert limiter.allow_request("10.0.0.2")[0] is False
    print("[PASS] 4. Different client IPs have independent limits")

    # 5. Requests become available again after the sliding window expires (and stale entries pruned)
    clock.advance(7.5)  # now = 1010.0 -> t=1000.0 is evicted (1010 - 10 == 1000)
    assert limiter.allow_request("10.0.0.1") == (True, 0)
    clock.advance(11.0)  # now = 1021.0 -> both clients' old entries expired
    assert limiter.allow_request("10.0.0.3") == (True, 0)  # triggers inactive cleanup
    assert "10.0.0.1" not in limiter._requests
    assert "10.0.0.2" not in limiter._requests
    print("[PASS] 5. Requests allowed again after sliding window expires; inactive clients pruned")

    # 7. Concurrent requests cannot exceed the configured limit
    conc_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60, clock=_FakeClock())
    barrier = threading.Barrier(25)

    def attempt(_: int) -> bool:
        barrier.wait(timeout=5)
        ok, _ = conc_limiter.allow_request("192.168.1.50")
        return ok

    with ThreadPoolExecutor(max_workers=25) as pool:
        outcomes = list(pool.map(attempt, range(25)))
    assert outcomes.count(True) == 10, f"Expected 10 allowed, got {outcomes.count(True)}"
    assert outcomes.count(False) == 15, f"Expected 15 rejected, got {outcomes.count(False)}"
    print("[PASS] 7. Concurrency: 25 simultaneous calls with limit=10 -> exactly 10 allowed, 15 blocked")

    # 12. Rate limiting can be configured through environment variables
    with patch.dict(os.environ, {"RATE_LIMIT_REQUESTS": "25", "RATE_LIMIT_WINDOW_SECONDS": "120"}):
        assert get_rate_limit_settings() == (25, 120)
    for bad_env in [
        {"RATE_LIMIT_REQUESTS": "0", "RATE_LIMIT_WINDOW_SECONDS": "60"},
        {"RATE_LIMIT_REQUESTS": "10", "RATE_LIMIT_WINDOW_SECONDS": "-5"},
        {"RATE_LIMIT_REQUESTS": "abc", "RATE_LIMIT_WINDOW_SECONDS": "60"},
    ]:
        with patch.dict(os.environ, bad_env):
            try:
                get_rate_limit_settings()
                assert False, f"Expected ValueError for {bad_env}"
            except ValueError:
                pass
    print("[PASS] 12. Environment variable configuration (valid & invalid values) verified")

    # --- Part B: Live HTTP tests against running FastAPI server (10 req / 60s) ---
    db = SessionLocal()
    created_codes: list[str] = []
    try:
        # 10. Database failure handling still works
        with patch("app.main.logger.exception"), patch(
            "app.main.create_url",
            side_effect=OperationalError("INSERT", {}, Exception("mysql root SECRET down")),
        ):
            try:
                create_short_url(URLCreateRequest(original_url="https://example.com/db-err"), db=db)
                assert False, "Expected HTTPException 503"
            except HTTPException as exc:
                assert exc.status_code == 503
                assert "SECRET" not in exc.detail and "mysql" not in exc.detail.lower()
        print("[PASS] 10. Database failure handling still returns sanitized 503")

        initial_count = count_urls(db)

        # 9. Existing URL validation still works (HTTP 422) and counts toward request quota
        st, _, _ = _request("POST", "/api/urls", {"original_url": "ftp://invalid.example.com"})
        assert st == 422
        print("[PASS] 9. Existing URL validation still rejects invalid schemes with 422 (counts as 1/10 quota)")

        # Send 9 more valid POST /api/urls requests (total 10 in window) -> all should return 201
        for i in range(9):
            st, _, txt = _request(
                "POST", "/api/urls", {"original_url": f"https://example.com/rl-{i}"}
            )
            assert st == 201, f"Request {i + 2}/10 failed: {st} {txt}"
            created_codes.append(json.loads(txt)["short_code"])

        db.rollback()
        after_quota_count = count_urls(db)
        assert after_quota_count == initial_count + 9

        # 11th request must return 429 with Retry-After header (even with spoofed X-Forwarded-For!)
        st_429, headers_429, txt_429 = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/rl-blocked"},
            extra_headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert st_429 == 429, (st_429, txt_429)
        retry_after_hdr = _get_header(headers_429, "Retry-After")
        assert retry_after_hdr is not None and int(retry_after_hdr) >= 1, headers_429
        assert "rate limit exceeded" in json.loads(txt_429)["detail"].lower()
        print(
            f"[PASS] 3 & 6 (live). 11th POST /api/urls (with spoofed X-Forwarded-For) -> 429 "
            f"with Retry-After: {retry_after_hdr}"
        )

        # 8. Neither the invalid 422 nor the rejected 429 created a MySQL record
        db.rollback()
        assert count_urls(db) == after_quota_count
        print("[PASS] 8. Rejected 429 request (and 422 request) did not create a MySQL record")

        # 11. Unrelated Stage 1-6 endpoints remain unaffected (not rate-limited)
        assert _request("GET", "/")[0] == 200
        assert _request("GET", "/health")[0] == 200
        assert _request("GET", "/health/db")[0] == 200
        assert _request("GET", "/docs")[0] == 200
        assert _request("GET", "/api/urls")[0] == 200
        assert _request("GET", f"/api/urls/{created_codes[0]}")[0] == 200
        assert _request("GET", f"/{created_codes[0]}")[0] == 302
        print("[PASS] 11. Existing Stage 1-6 endpoints remain unaffected (not rate-limited)")

        return 0
    finally:
        db.rollback()
        for code in created_codes:
            row = get_url_by_short_code(db, code)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()
        print(f"[PASS] Cleaned up {len(created_codes)} temporary test row(s).")


if __name__ == "__main__":
    raise SystemExit(main())
