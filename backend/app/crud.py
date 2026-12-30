from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import URL


def create_url(db: Session, original_url: str, short_code: str) -> URL:
    """
    INSERT a new row into the `urls` table.

    Rolls back the session on database errors so callers (such as collision
    retry logic) can safely reuse the session.
    """
    url_record = URL(
        original_url=original_url,
        short_code=short_code,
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


def list_urls(db: Session, limit: int = 100) -> list[URL]:
    """SELECT up to `limit` URL records ordered by ascending `id`."""
    stmt = select(URL).order_by(URL.id.asc()).limit(limit)
    return list(db.execute(stmt).scalars().all())
