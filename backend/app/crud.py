from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import URL


def create_url(
    db: Session,
    original_url: str,
    short_code: str,
    is_active: bool = True,
    expires_at: datetime | None = None,
) -> URL:
    """
    INSERT a new row into the `urls` table.

    Rolls back the session on database errors so callers (such as collision
    retry logic) can safely reuse the session.
    """
    url_record = URL(
        original_url=original_url,
        short_code=short_code,
        is_active=is_active,
        expires_at=expires_at,
    )
    try:
        db.add(url_record)
        db.commit()
        db.refresh(url_record)
        return url_record
    except SQLAlchemyError:
        db.rollback()
        raise


def get_url_by_id(db: Session, url_id: int) -> URL | None:
    """SELECT a single URL record by its primary key `id`."""
    stmt = select(URL).where(URL.id == url_id)
    return db.execute(stmt).scalar_one_or_none()


def get_url_by_short_code(db: Session, short_code: str) -> URL | None:
    """SELECT a single URL record by its unique `short_code`."""
    stmt = select(URL).where(URL.short_code == short_code)
    return db.execute(stmt).scalar_one_or_none()


def list_urls(db: Session, limit: int = 20, offset: int = 0) -> list[URL]:
    """SELECT paginated URL records ordered by ascending `id`."""
    stmt = select(URL).order_by(URL.id.asc()).offset(offset).limit(limit)
    return list(db.execute(stmt).scalars().all())


def count_urls(db: Session) -> int:
    """Return the total number of rows in the `urls` table."""
    stmt = select(func.count()).select_from(URL)
    return int(db.execute(stmt).scalar_one())


def update_url_status(db: Session, url_record: URL, is_active: bool) -> URL:
    """Update the `is_active` flag of an existing URL record without deleting it."""
    try:
        url_record.is_active = is_active
        db.commit()
        db.refresh(url_record)
        return url_record
    except SQLAlchemyError:
        db.rollback()
        raise
