"""Safe, idempotent Stage 5 migration for the existing MySQL `urls` table.

Adds:
  - is_active BOOLEAN NOT NULL DEFAULT TRUE
  - expires_at DATETIME NULL

Never drops/recreates the database or deletes existing rows.
Preserves the existing unique, case-sensitive `short_code` column (ascii / ascii_bin).
"""

import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

# Ensure `backend/` is on sys.path when running as `python scripts/migrate_stage5.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import engine  # noqa: E402


def _get_existing_columns(conn) -> set[str]:
    rows = conn.execute(
        text(
            """
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'urls'
            """
        )
    ).fetchall()
    return {row[0] for row in rows}


def _get_short_code_info(conn):
    return conn.execute(
        text(
            """
            SELECT COLUMN_TYPE, IS_NULLABLE, CHARACTER_SET_NAME, COLLATION_NAME
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'urls'
              AND COLUMN_NAME = 'short_code'
            """
        )
    ).fetchone()


def main() -> int:
    try:
        with engine.begin() as conn:
            row_count_before = conn.execute(text("SELECT COUNT(*) FROM urls")).scalar_one()
            existing_columns = _get_existing_columns(conn)

            if not existing_columns:
                print("[ERROR] Table `urls` does not exist. Run scripts/init_db.py first.")
                return 1

            if "is_active" not in existing_columns:
                conn.execute(
                    text(
                        "ALTER TABLE urls "
                        "ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"
                    )
                )
                print("[OK] Added column `is_active BOOLEAN NOT NULL DEFAULT TRUE`.")
            else:
                print("[SKIP] Column `is_active` already exists.")

            if "expires_at" not in existing_columns:
                conn.execute(
                    text("ALTER TABLE urls ADD COLUMN expires_at DATETIME NULL")
                )
                print("[OK] Added column `expires_at DATETIME NULL`.")
            else:
                print("[SKIP] Column `expires_at` already exists.")

            row_count_after = conn.execute(text("SELECT COUNT(*) FROM urls")).scalar_one()
            short_code_info = _get_short_code_info(conn)

            print(f"[OK] Row count preserved: before={row_count_before}, after={row_count_after}")
            print(f"[OK] short_code column preserved: {short_code_info}")
        return 0
    except SQLAlchemyError as exc:
        orig_args = getattr(getattr(exc, "orig", None), "args", None)
        err_code = orig_args[0] if isinstance(orig_args, tuple) and orig_args and isinstance(orig_args[0], int) else "unknown"
        print(f"[ERROR] Stage 5 migration failed (exception={type(exc).__name__}, db_error_code={err_code}).")
        print("Check your backend/.env settings and confirm the MySQL server is running.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
