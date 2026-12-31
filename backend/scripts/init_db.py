"""Initialize the MySQL `url_shortener` database and create all SQLAlchemy tables."""

import re
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

# Ensure `backend/` is on sys.path when running as `python scripts/init_db.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_database_url, get_db_settings  # noqa: E402
from app.database import create_tables  # noqa: E402


def create_database_if_not_exists() -> str:
    """Connect to the MySQL server and create the configured database if missing."""
    settings = get_db_settings()
    db_name = settings["name"]

    if not re.fullmatch(r"[A-Za-z0-9_]+", db_name):
        raise ValueError(f"Invalid database name: {db_name!r}")

    server_engine = create_engine(
        get_database_url(include_db_name=False),
        pool_pre_ping=True,
    )
    try:
        with server_engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
            conn.commit()
    finally:
        server_engine.dispose()

    return db_name


def main() -> int:
    try:
        db_name = create_database_if_not_exists()
        print(f"[OK] Database `{db_name}` is ready.")

        create_tables()
        print("[OK] SQLAlchemy tables (`urls`) are ready.")
        return 0
    except SQLAlchemyError as exc:
        orig_args = getattr(getattr(exc, "orig", None), "args", None)
        err_code = orig_args[0] if isinstance(orig_args, tuple) and orig_args and isinstance(orig_args[0], int) else "unknown"
        print(f"[ERROR] MySQL initialization failed (exception={type(exc).__name__}, db_error_code={err_code}).")
        print(
            "Check your backend/.env settings (DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME) "
            "and confirm the MySQL server is running."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
