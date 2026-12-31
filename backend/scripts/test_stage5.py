"""Stage 5 verification suite: URL management, custom aliases, expiration, and Stages 1-4 regressions.

Uses only the Python standard library (no pytest/httpx required).
Expects the FastAPI server to be running at http://127.0.0.1:8000 (configurable via CLI arg).
"""

import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

# Ensure `backend/` is on sys.path when running as `python scripts/test_stage5.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cache import invalidate_cached_url  # noqa: E402
from app.crud import get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import MAX_SHORT_CODE_RETRIES, create_short_url  # noqa: E402
from app.schemas import URLCreateRequest  # noqa: E402

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevent urllib from following 302 redirects so status and Location can be verified."""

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
        # 15a. Confirm Stages 1-2 & OpenAPI routes still work
        st, _, txt = _request("GET", "/")
        assert st == 200 and json.loads(txt)["status"] == "running"
        st, _, txt = _request("GET", "/health")
        assert st == 200 and json.loads(txt) == {"status": "ok"}
        st, _, txt = _request("GET", "/health/db")
        assert st == 200 and json.loads(txt) == {"status": "ok", "database": "connected"}
        st, _, txt = _request("GET", "/docs")
        assert st == 200 and "swagger" in txt.lower()
        print("[PASS] 15a. Stages 1-2 endpoints (/, /health, /health/db, /docs) -> 200 OK")

        # 7. Create a URL with a custom alias (+ validate invalid aliases)
        alias = "my-portfolio-s5"
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/portfolio", "custom_alias": alias},
        )
        assert st == 201, (st, txt)
        data = json.loads(txt)
        assert data["short_code"] == alias
        assert data["short_url"] == f"http://localhost:8000/{alias}"
        assert data["is_active"] is True
        assert data["expires_at"] is None
        created_codes.append(alias)
        print(f"[PASS] 7. Created URL with custom alias: {alias}")

        # Invalid aliases -> 422
        for bad_alias in ["ab", "a" * 33, "bad alias", "bad_alias", "bad!alias", "health"]:
            st, _, txt = _request(
                "POST",
                "/api/urls",
                {"original_url": "https://example.com", "custom_alias": bad_alias},
            )
            assert st == 422, (bad_alias, st, txt)
        print("[PASS] 7b. Rejected invalid and reserved custom aliases -> 422")

        # 8. Duplicate custom alias -> 409 Conflict
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/other", "custom_alias": alias},
        )
        assert st == 409, (st, txt)
        assert "already in use" in json.loads(txt)["detail"].lower()

        # Verify case-sensitive alias distinction (ascii_bin)
        upper_alias = "My-Portfolio-S5"
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/portfolio-case", "custom_alias": upper_alias},
        )
        assert st == 201, (st, txt)
        created_codes.append(upper_alias)
        print("[PASS] 8. Duplicate custom alias -> 409 Conflict; different-case alias allowed (ascii_bin)")

        # 9. Create a URL with expiration duration (expires_in_hours)
        before_create = datetime.now(timezone.utc).replace(tzinfo=None)
        st, _, txt = _request(
            "POST",
            "/api/urls",
            {"original_url": "https://example.com/expiring", "expires_in_hours": 24},
        )
        assert st == 201, (st, txt)
        exp_data = json.loads(txt)
        exp_code = exp_data["short_code"]
        created_codes.append(exp_code)
        assert re.fullmatch(r"[0-9a-zA-Z]{7}", exp_code)
        assert exp_data["expires_at"] is not None
        expires_at_dt = datetime.fromisoformat(exp_data["expires_at"])
        expected_min = before_create + timedelta(hours=23, minutes=59)
        expected_max = before_create + timedelta(hours=24, minutes=2)
        assert expected_min <= expires_at_dt <= expected_max, (expires_at_dt, before_create)
        print(f"[PASS] 9. Created URL with expires_in_hours=24: {exp_code}, expires_at={exp_data['expires_at']}")

        # 10. Create a URL without expiration (random Base62 code)
        st, _, txt = _request("POST", "/api/urls", {"original_url": "https://example.com/permanent"})
        assert st == 201, (st, txt)
        perm_data = json.loads(txt)
        perm_code = perm_data["short_code"]
        created_codes.append(perm_code)
        assert re.fullmatch(r"[0-9a-zA-Z]{7}", perm_code)
        assert perm_data["is_active"] is True
        assert perm_data["expires_at"] is None
        print(f"[PASS] 10. Created URL without expiration: {perm_code}, expires_at=None")

        # 11. Reject invalid expiration durations -> 422
        for bad_hours in [0, -1, -24, 1.5, "abc"]:
            st, _, txt = _request(
                "POST",
                "/api/urls",
                {"original_url": "https://example.com", "expires_in_hours": bad_hours},
            )
            assert st == 422, (bad_hours, st, txt)
        print("[PASS] 11. Rejected invalid expires_in_hours (0, -1, -24, 1.5, 'abc') -> 422")

        # 1. List all URLs
        st, _, txt = _request("GET", "/api/urls")
        assert st == 200, (st, txt)
        list_data = json.loads(txt)
        assert list_data["limit"] == 20 and list_data["offset"] == 0
        assert list_data["total"] >= len(created_codes)
        assert len(list_data["items"]) >= len(created_codes)
        sample_item = list_data["items"][0]
        for key in ("original_url", "short_code", "created_at", "is_active", "expires_at"):
            assert key in sample_item, sample_item
        print(f"[PASS] 1. Listed URLs successfully: total={list_data['total']}, returned={len(list_data['items'])}")

        # 2. Pagination using limit and offset (+ invalid bounds)
        st1, _, txt1 = _request("GET", "/api/urls?limit=2&offset=0")
        st2, _, txt2 = _request("GET", "/api/urls?limit=2&offset=2")
        assert st1 == 200 and st2 == 200
        page1 = json.loads(txt1)
        page2 = json.loads(txt2)
        assert len(page1["items"]) == 2 and page1["limit"] == 2 and page1["offset"] == 0
        assert len(page2["items"]) == 2 and page2["limit"] == 2 and page2["offset"] == 2
        codes_p1 = {item["short_code"] for item in page1["items"]}
        codes_p2 = {item["short_code"] for item in page2["items"]}
        assert codes_p1.isdisjoint(codes_p2), (codes_p1, codes_p2)
        assert _request("GET", "/api/urls?limit=0")[0] == 422
        assert _request("GET", "/api/urls?limit=101")[0] == 422
        assert _request("GET", "/api/urls?offset=-1")[0] == 422
        print("[PASS] 2. Pagination with limit & offset returned disjoint pages; invalid bounds -> 422")

        # 3. Retrieve details of an existing URL
        st, _, txt = _request("GET", f"/api/urls/{alias}")
        assert st == 200, (st, txt)
        detail = json.loads(txt)
        assert detail["short_code"] == alias
        assert detail["original_url"] == "https://example.com/portfolio"
        assert detail["is_active"] is True
        assert detail["expires_at"] is None
        assert detail["created_at"] is not None
        print(f"[PASS] 3. Retrieved details for existing URL: {alias}")

        # 4. Retrieve nonexistent URL -> 404
        st, _, txt = _request("GET", "/api/urls/doesNotExistS5")
        assert st == 404 and "not found" in json.loads(txt)["detail"].lower()
        print("[PASS] 4. Nonexistent URL details -> 404")

        # 12. Redirect active, non-expired URLs -> 302
        st, headers, _ = _request("GET", f"/{perm_code}")
        assert st == 302 and _get_header(headers, "Location") == "https://example.com/permanent"
        st, headers, _ = _request("GET", f"/{exp_code}")
        assert st == 302 and _get_header(headers, "Location") == "https://example.com/expiring"
        print("[PASS] 12. Active permanent & non-expired URLs redirected with 302")

        # 5. Deactivate an existing URL (record preserved in MySQL)
        st, _, txt = _request("PATCH", f"/api/urls/{alias}", {"is_active": False})
        assert st == 200, (st, txt)
        patched = json.loads(txt)
        assert patched["is_active"] is False
        # Verify still exists via GET details
        st, _, txt = _request("GET", f"/api/urls/{alias}")
        assert st == 200 and json.loads(txt)["is_active"] is False
        print(f"[PASS] 5. Deactivated {alias}; database record preserved (is_active=False)")

        # 13. Deactivated URL cannot redirect -> 410 Gone
        st, _, txt = _request("GET", f"/{alias}")
        assert st == 410 and "deactivated" in json.loads(txt)["detail"].lower()
        print(f"[PASS] 13. Deactivated URL /{alias} blocked from redirecting -> 410 Gone")

        # 6. Attempt to deactivate nonexistent URL -> 404; invalid PATCH body -> 422
        st, _, txt = _request("PATCH", "/api/urls/doesNotExistS5", {"is_active": False})
        assert st == 404 and "not found" in json.loads(txt)["detail"].lower()
        st, _, _ = _request("PATCH", f"/api/urls/{alias}", {})
        assert st == 422
        st, _, _ = _request("PATCH", f"/api/urls/{alias}", {"is_active": "invalid-bool"})
        assert st == 422
        print("[PASS] 6. Deactivating nonexistent URL -> 404; invalid PATCH payloads -> 422")

        # 14. Expired URL returns 410 Gone
        exp_row = get_url_by_short_code(db, exp_code)
        assert exp_row is not None
        exp_row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
        db.commit()
        # Direct SQL mutation bypasses API invalidation; clear cache entry to simulate clock expiry.
        invalidate_cached_url(exp_code, record_metrics=False)
        st, _, txt = _request("GET", f"/{exp_code}")
        assert st == 410 and "expired" in json.loads(txt)["detail"].lower()
        print(f"[PASS] 14. Expired URL /{exp_code} -> 410 Gone")

        # 15b. Stage 3 collision retry preserved + safe DB failure handling
        with patch("app.main.generate_short_code", side_effect=[perm_code, "rtOkS51"]):
            retry_resp = create_short_url(
                URLCreateRequest(original_url="https://example.com/retry-s5"),
                db=db,
            )
        assert retry_resp.short_code == "rtOkS51"
        created_codes.append("rtOkS51")

        with patch("app.main.generate_short_code", return_value=perm_code):
            try:
                create_short_url(
                    URLCreateRequest(original_url="https://example.com/exhaust-s5"),
                    db=db,
                )
                assert False, "Expected HTTPException 500"
            except HTTPException as exc:
                assert exc.status_code == 500

        with patch(
            "app.main.create_url",
            side_effect=OperationalError(
                "INSERT",
                {},
                Exception("mysql+pymysql://root:SECRET@127.0.0.1/url_shortener"),
            ),
        ):
            try:
                create_short_url(
                    URLCreateRequest(original_url="https://example.com/fail-s5"),
                    db=db,
                )
                assert False, "Expected HTTPException 503"
            except HTTPException as exc:
                assert exc.status_code == 503 and "SECRET" not in exc.detail
        print(
            f"[PASS] 15b. Random Base62 collision retry, exhaustion ({MAX_SHORT_CODE_RETRIES} retries -> 500), "
            "and DB failure (503, no credentials leaked) preserved"
        )

        return 0
    finally:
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
