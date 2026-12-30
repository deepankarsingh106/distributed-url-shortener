"""Stage 4 verification tests: URL redirection, 404 handling, DB failure, and regressions.

Uses only the Python standard library (no pytest/httpx required).
Expects the FastAPI server to be running at http://127.0.0.1:8000 (configurable via BASE_URL arg).
"""

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

# Ensure `backend/` is on sys.path when running as `python scripts/test_redirect.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.crud import create_url, get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import redirect_to_original_url  # noqa: E402

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stop urllib from following 302 redirects so we can inspect status and Location."""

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


def main() -> int:
    db = SessionLocal()
    created_codes: list[str] = []

    try:
        # 1. Existing Stage 1, 2, 3 route regressions
        status_code, _, body = _request("GET", "/")
        assert status_code == 200 and json.loads(body)["status"] == "running"

        status_code, _, body = _request("GET", "/health")
        assert status_code == 200 and json.loads(body) == {"status": "ok"}

        status_code, _, body = _request("GET", "/health/db")
        assert status_code == 200 and json.loads(body) == {
            "status": "ok",
            "database": "connected",
        }

        status_code, _, body = _request("GET", "/docs")
        assert status_code == 200 and "swagger" in body.lower()

        status_code, _, body = _request("GET", "/openapi.json")
        openapi = json.loads(body)
        assert status_code == 200
        assert "/api/urls" in openapi["paths"]
        assert "/{short_code}" in openapi["paths"]

        status_code, _, body = _request("GET", "/api/urls")
        list_payload = json.loads(body)
        assert status_code == 200 and "items" in list_payload and "total" in list_payload, (
            f"Expected 200 paginated list for GET /api/urls, got {status_code}: {body}"
        )
        print("[PASS] Existing routes (/, /health, /health/db, /docs, /openapi.json, GET /api/urls -> 200) unaffected.")

        # 2. Successful redirect after creating a URL via POST /api/urls (Stage 3 -> Stage 4)
        target_url = "https://www.example.com/stage4/redirect-target?foo=bar"
        status_code, _, body = _request("POST", "/api/urls", {"original_url": target_url})
        assert status_code == 201, (status_code, body)
        created = json.loads(body)
        code = created["short_code"]
        created_codes.append(code)

        status_code, headers, _ = _request("GET", f"/{code}")
        location = _get_header(headers, "Location")
        assert status_code == 302, (status_code, headers)
        assert location == target_url, f"Expected Location={target_url!r}, got {location!r}"
        print(f"[PASS] GET /{code} -> 302 Location: {location}")

        # 3. Case-sensitive redirects (aB12xY9 vs ab12xy9, and AB12XY9 -> 404)
        create_url(db, "https://example.com/mixed-case", "aB12xY9")
        created_codes.append("aB12xY9")
        create_url(db, "https://example.com/lower-case", "ab12xy9")
        created_codes.append("ab12xy9")

        st1, hdr1, _ = _request("GET", "/aB12xY9")
        assert st1 == 302 and _get_header(hdr1, "Location") == "https://example.com/mixed-case"
        st2, hdr2, _ = _request("GET", "/ab12xy9")
        assert st2 == 302 and _get_header(hdr2, "Location") == "https://example.com/lower-case"
        st3, _, body3 = _request("GET", "/AB12XY9")
        assert st3 == 404 and "AB12XY9" in json.loads(body3)["detail"]
        print("[PASS] Case-sensitive redirects: /aB12xY9 and /ab12xy9 -> 302 distinct targets; /AB12XY9 -> 404.")

        # 4. Non-existent / invalid short codes return HTTP 404 with meaningful message
        for bad_code in [
            "doesNotExist99",
            "bad!code",
            "x" * 40,
            urllib.parse.quote("héllo"),
        ]:
            st, _, txt = _request("GET", f"/{bad_code}")
            assert st == 404, (bad_code, st, txt)
            detail = json.loads(txt).get("detail", "")
            assert "not found" in detail.lower(), (bad_code, detail)
        print("[PASS] Missing, invalid, overlong, and non-ASCII short codes -> 404 with detail message.")

        # 5. Database failure returns HTTP 503 without exposing credentials
        with patch(
            "app.main.get_url_by_short_code",
            side_effect=OperationalError(
                "SELECT",
                {},
                Exception("mysql+pymysql://root:SECRET@127.0.0.1/url_shortener down"),
            ),
        ):
            try:
                redirect_to_original_url(short_code="abc1234", db=db)
                assert False, "Expected HTTPException 503"
            except HTTPException as exc:
                assert exc.status_code == 503
                assert "SECRET" not in exc.detail
                assert "mysql" not in exc.detail.lower()
        print("[PASS] Database failure on redirect -> 503 with safe error message (no credentials leaked).")

        return 0
    finally:
        for short_code in created_codes:
            row = get_url_by_short_code(db, short_code)
            if row is not None:
                db.delete(row)
        db.commit()
        db.close()
        print(f"[PASS] Cleaned up {len(created_codes)} temporary test row(s).")


if __name__ == "__main__":
    raise SystemExit(main())
