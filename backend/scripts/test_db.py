"""Verify Stage 2 MySQL connectivity and basic INSERT / SELECT CRUD operations."""

import sys
import uuid
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

# Ensure `backend/` is on sys.path when running as `python scripts/test_db.py`.
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.crud import (  # noqa: E402
    create_url,
    get_url_by_id,
    get_url_by_short_code,
    list_urls,
)
from app.database import SessionLocal, create_tables, verify_connection  # noqa: E402


def main() -> int:
    db = SessionLocal()
    test_short_code = f"tst{uuid.uuid4().hex[:8]}"
    test_original_url = "https://example.com/stage2-mysql-test"
    inserted_record = None

    try:
        # 1. Verify database connection
        assert verify_connection(db) is True
        print("[PASS] Database connection check (SELECT 1) succeeded.")

        # 2. Ensure `urls` table exists
        create_tables()
        print("[PASS] Verified `urls` table exists.")

        # 3. Test INSERT
        inserted_record = create_url(
            db,
            original_url=test_original_url,
            short_code=test_short_code,
        )
        assert inserted_record.id is not None
        assert inserted_record.created_at is not None
        print(f"[PASS] INSERT succeeded: {inserted_record!r}")

        # 4. Test SELECT by id
        by_id = get_url_by_id(db, inserted_record.id)
        assert by_id is not None
        assert by_id.original_url == test_original_url
        assert by_id.short_code == test_short_code
        print(f"[PASS] SELECT by id succeeded: id={by_id.id}")

        # 5. Test SELECT by short_code
        by_code = get_url_by_short_code(db, test_short_code)
        assert by_code is not None
        assert by_code.id == inserted_record.id
        print(f"[PASS] SELECT by short_code succeeded: short_code={by_code.short_code}")

        # 6. Test SELECT list
        all_records = list_urls(db, limit=10)
        assert any(row.id == inserted_record.id for row in all_records)
        print(f"[PASS] SELECT list succeeded: fetched {len(all_records)} row(s).")

        # Clean up the temporary test row so repeated runs leave the table clean.
        db.delete(inserted_record)
        db.commit()
        print("[PASS] Cleaned up temporary test record.")
        return 0
    except SQLAlchemyError as exc:
        db.rollback()
        print(f"[FAIL] Database test failed: {exc.__cause__ or exc}")
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
