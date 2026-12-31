"""Stage 6.1.2 verification suite: stronger URL validation, destination policy, and regressions.

Uses only the Python standard library (no pytest/httpx required).
Expects the FastAPI server to be running at http://127.0.0.1:8000 (configurable via CLI arg).
Start the server with BLOCK_PRIVATE_URLS=true to test the live policy enforcement, or let
Part A test both policies directly via `validate_raw_url()`.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

# Ensure `backend/` is on sys.path when running as `python scripts/test_stage6_1_2.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_block_private_urls  # noqa: E402
from app.crud import count_urls, get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import create_short_url  # noqa: E402
from app.schemas import URLCreateRequest  # noqa: E402
from app.security.url_validator import validate_raw_url  # noqa: E402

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


def _assert_rejected(url: str, label: str) -> None:
    try:
        URLCreateRequest(original_url=url)
        raise AssertionError(f"Expected rejection for {label}: {url!r}")
    except ValidationError:
        pass


def main() -> int:
    # --- Part A: Unit tests covering rules 1-17 (both BLOCK_PRIVATE_URLS policies) ---
    # 1-4. Valid URLs (HTTP, HTTPS, query parameters, fragments, valid percent encoding)
    for valid_url in [
        "http://example.com",
        "https://example.com/path/to/page",
        "https://example.com/search?q=url+shortener&page=2",
        "https://example.com/docs/intro#section-2",
        "https://example.com/files/hello%20world.pdf",
    ]:
        URLCreateRequest(original_url=valid_url)
    print("[PASS] 1-4. Valid HTTP, HTTPS, query params, fragments, and valid percent-encoding accepted")

    # 5-6. Missing and unsupported schemes
    for bad_scheme in [
        "www.example.com",
        "example.com/path",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
    ]:
        _assert_rejected(bad_scheme, "scheme")
    print("[PASS] 5-6. Missing and unsupported schemes (ftp, file, javascript, data) rejected")

    # 7-8. Missing and malformed hostnames / authority
    for bad_host in [
        "http://",
        "https:///path",
        "http://example..com/",
        "http://-bad.com/",
        "http://bad-.com/",
        "http://example.com\\evil/",
        "http://999.999.999.999/",
        "http://2130706433/",
    ]:
        _assert_rejected(bad_host, "hostname")
    print("[PASS] 7-8. Missing, malformed, backslash-authority, and invalid numeric hostnames rejected")

    # 9. Invalid ports
    for bad_port in [
        "http://example.com:0/",
        "http://example.com:65536/",
        "http://example.com:99999/",
        "http://example.com:abc/",
    ]:
        _assert_rejected(bad_port, "port")
    assert URLCreateRequest(original_url="https://example.com:8443/ok")
    print("[PASS] 9. Invalid ports (0, 65536, 99999, abc) rejected; valid port 8443 accepted")

    # 10. Whitespace-only and leading/trailing whitespace
    for ws in ["", "   ", "\t\n", "  https://example.com", "https://example.com  "]:
        _assert_rejected(ws, "whitespace")
    print("[PASS] 10. Empty, whitespace-only, and padded URLs rejected")

    # 11. Control characters
    for ctrl in [
        "http://example.com/\x00evil",
        "http://example.com/\r\nSet-Cookie:a=b",
        "http://example.com/\tfoo",
        "http://example.com/\x7fbar",
    ]:
        _assert_rejected(ctrl, "control char")
    print("[PASS] 11. Control characters (NUL, CRLF, TAB, DEL) rejected before Pydantic stripping")

    # 12. Malformed percent encoding
    for pct in [
        "http://example.com/hello%ZZworld",
        "http://example.com/hello%2world",
        "http://example.com/trailing%",
    ]:
        _assert_rejected(pct, "percent encoding")
    print("[PASS] 12. Malformed percent encoding (%ZZ, %2, trailing %) rejected")

    # 13. URL exceeding 2048 characters
    _assert_rejected("https://example.com/" + ("a" * 2040), "max length")
    print("[PASS] 13. URL exceeding 2048 characters rejected")

    # 14-15. Public IPv4 and IPv6 addresses allowed even when BLOCK_PRIVATE_URLS=true
    with patch.dict(os.environ, {"BLOCK_PRIVATE_URLS": "true"}):
        assert get_block_private_urls() is True
        URLCreateRequest(original_url="http://93.184.216.34/page")
        URLCreateRequest(original_url="http://[2606:2800:220:1:248:1893:25c8:1946]/page")
    print("[PASS] 14-15. Public IPv4 and IPv6 addresses allowed under BLOCK_PRIVATE_URLS=true")

    # 16-17. Localhost, loopback, private, link-local, and IPv4-mapped IPv6 policy
    private_targets = [
        "http://localhost:8000/",
        "http://sub.localhost/test",
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[fc00::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:192.168.1.10]/",
    ]
    with patch.dict(os.environ, {"BLOCK_PRIVATE_URLS": "false"}):
        assert get_block_private_urls() is False
        for target in private_targets:
            assert validate_raw_url(target) == target
    with patch.dict(os.environ, {"BLOCK_PRIVATE_URLS": "true"}):
        for target in private_targets:
            _assert_rejected(target, "private/local target")
    with patch.dict(os.environ, {"BLOCK_PRIVATE_URLS": "maybe"}):
        try:
            get_block_private_urls()
            assert False, "Expected ValueError for invalid BLOCK_PRIVATE_URLS"
        except ValueError:
            pass
    print("[PASS] 16-17. BLOCK_PRIVATE_URLS policy verified (false allows, true blocks local/private/IPv4-mapped IPv6)")

    # --- Part B: Live HTTP + MySQL verification (18-22) ---
    db = SessionLocal()
    created_codes: list[str] = []
    try:
        # 22. Existing Stage 1-6 routes functional
        assert _request("GET", "/")[0] == 200
        assert _request("GET", "/health")[0] == 200
        assert _request("GET", "/health/db")[0] == 200
        assert _request("GET", "/docs")[0] == 200
        assert _request("GET", "/api/urls")[0] == 200
        print("[PASS] 22. Existing Stage 1-6 routes remain functional")

        # Verify invalid requests over HTTP return 422 and do NOT create MySQL records
        initial_count = count_urls(db)
        for bad_url in [
            "ftp://example.com/file",
            "http://example.com/bad%ZZ",
            "http://example..com/",
            "http://example.com/\x00evil",
            "http://example.com:0/",
        ]:
            st, _, _ = _request("POST", "/api/urls", {"original_url": bad_url})
            assert st == 422, (bad_url, st)
        db.rollback()
        assert count_urls(db) == initial_count
        print("[PASS] Live invalid URL payloads return 422 and create 0 MySQL records")

        # 18. Existing custom alias behaviour
        alias = "val-alias-612"
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/path?a=1#frag", "custom_alias": alias},
        )
        assert st == 201, (st, txt)
        created_codes.append(alias)
        assert _request("GET", f"/{alias}")[0] == 302
        print("[PASS] 18. Custom alias creation and 302 redirect preserved")

        # 19. Existing expiration behaviour
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/exp-612", "expires_in_hours": 1},
        )
        assert st == 201, (st, txt)
        exp_code = json.loads(txt)["short_code"]
        created_codes.append(exp_code)
        db.rollback()
        row = get_url_by_short_code(db, exp_code)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=5)
        db.commit()
        assert _request("GET", f"/{exp_code}")[0] == 410
        print("[PASS] 19. Expiration behaviour (410 Gone) preserved")

        # 21. Existing database error handling
        with patch("app.main.logger.exception"), patch(
            "app.main.create_url",
            side_effect=OperationalError("INSERT", {}, Exception("mysql root SECRET down")),
        ):
            try:
                create_short_url(URLCreateRequest(original_url="https://example.com/err-612"), db=db)
                assert False, "Expected HTTPException 503"
            except HTTPException as exc:
                assert exc.status_code == 503
                assert "SECRET" not in exc.detail and "mysql" not in exc.detail.lower()
        print("[PASS] 21. Database error handling (sanitized 503) preserved")

        # 20. Existing rate limiter still returns 429 (send requests until 429 is observed)
        got_429 = False
        for i in range(15):
            st, headers, txt = _request(
                "POST", "/api/urls", {"original_url": f"https://example.com/rl612-{i}"}
            )
            if st == 201:
                created_codes.append(json.loads(txt)["short_code"])
            elif st == 429:
                got_429 = True
                retry_after = next(
                    (v for k, v in headers.items() if k.lower() == "retry-after"), None
                )
                assert retry_after is not None and int(retry_after) >= 1
                break
        assert got_429, "Expected rate limiter to return HTTP 429 within 15 requests"
        print(f"[PASS] 20. Rate limiter still returns 429 with Retry-After={retry_after}")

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
