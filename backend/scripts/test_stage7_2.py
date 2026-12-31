"""Stage 7.2 verification suite: Redis connection integration and /health/redis.

Uses only the Python standard library and installed redis package.
Expects the FastAPI server to be running at http://127.0.0.1:8000 (configurable via CLI arg).
"""

import json
import logging
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import redis
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError

# Ensure `backend/` is on sys.path when running as `python scripts/test_stage7_2.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_redis_settings  # noqa: E402
from app.crud import get_url_by_short_code  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import logger as main_logger, redis_health_check  # noqa: E402
from app.redis_client import get_redis_client, verify_redis_connection  # noqa: E402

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


def main() -> int:
    # 1. Configuration loading & validation
    assert get_redis_settings() == {"host": "127.0.0.1", "port": 6379, "db": 0}
    with patch.dict(os.environ, {"REDIS_HOST": "localhost", "REDIS_PORT": "6380", "REDIS_DB": "2"}):
        assert get_redis_settings() == {"host": "localhost", "port": 6380, "db": 2}
    for bad_env in [
        {"REDIS_PORT": "0"},
        {"REDIS_PORT": "70000"},
        {"REDIS_PORT": "abc"},
        {"REDIS_DB": "-1"},
    ]:
        with patch.dict(os.environ, bad_env):
            try:
                get_redis_settings()
                assert False, f"Expected ValueError for {bad_env}"
            except ValueError:
                pass
    print("[PASS] 1. Redis env-var configuration and validation verified")

    # 2. Reusable client with decode_responses=True
    client = get_redis_client()
    assert client is get_redis_client()
    assert client.connection_pool.connection_kwargs.get("decode_responses") is True
    print("[PASS] 2. Reusable Redis client configured with decode_responses=True")

    # 3. Direct Redis verification against live WSL2 Redis
    assert verify_redis_connection() is True
    print("[PASS] 3. verify_redis_connection() succeeded against live Redis")

    # 4. Live HTTP GET /health/redis -> 200 OK
    st, _, txt = _request("GET", "/health/redis")
    assert st == 200 and json.loads(txt) == {"status": "ok", "redis": "connected"}, (st, txt)
    print("[PASS] 4. GET /health/redis -> 200 {'status': 'ok', 'redis': 'connected'}")

    # 5. Unavailable Redis returns safe 503 JSON and sanitized server log (no host/port/secrets)
    log_lines: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record):
            log_lines.append(self.format(record))

    handler = _ListHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    main_logger.addHandler(handler)
    old_propagate = main_logger.propagate
    main_logger.propagate = False

    try:
        # 5a. Real unreachable Redis client (unused local port)
        down_client = redis.Redis(
            host="127.0.0.1",
            port=6399,
            db=0,
            decode_responses=True,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
        with patch("app.redis_client.redis_client", down_client):
            try:
                redis_health_check()
                assert False, "Expected HTTPException 503 when Redis is unreachable"
            except HTTPException as exc:
                assert exc.status_code == 503
                assert exc.detail == "Redis connection failed."

        # 5b. Simulated error containing fake credentials/host/port
        fake_err = RedisConnectionError("Error connecting to 127.0.0.1:6379 password=SuperSecret")
        with patch("app.main.verify_redis_connection", side_effect=fake_err):
            try:
                redis_health_check()
                assert False, "Expected HTTPException 503"
            except HTTPException as exc:
                assert exc.status_code == 503
                assert exc.detail == "Redis connection failed."

        assert len(log_lines) == 2
        for line in log_lines:
            assert (
                "exception=ConnectionError" in line or "exception=TimeoutError" in line
            ), f"Unexpected log line: {line!r}"
            for forbidden in ("127.0.0.1", "6379", "6399", "SuperSecret", "Error connecting"):
                assert forbidden not in line, f"Leaked {forbidden!r} in log: {line!r}"
        print("[PASS] 5. Unavailable Redis returns safe 503 and logs sanitized metadata only")
    finally:
        main_logger.removeHandler(handler)
        main_logger.propagate = old_propagate

    # 6. Existing endpoints unaffected (including /health/redis not shadowed by /{short_code})
    db = SessionLocal()
    created_codes: list[str] = []
    try:
        assert _request("GET", "/")[0] == 200
        assert _request("GET", "/health")[0] == 200
        assert _request("GET", "/health/db")[0] == 200
        assert _request("GET", "/api/urls")[0] == 200

        st, _, txt = _request("POST", "/api/urls", {"original_url": "https://example.com/stage72"})
        assert st == 201, (st, txt)
        code = json.loads(txt)["short_code"]
        created_codes.append(code)
        assert _request("GET", f"/{code}")[0] == 302
        print("[PASS] 6. Existing Stages 1-6.1.2 routes remain unaffected")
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
