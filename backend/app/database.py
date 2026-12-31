from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_database_url


class Base(DeclarativeBase):
    """Base class that all SQLAlchemy ORM models inherit from."""


# The Engine manages the connection pool to MySQL.
# - pool_pre_ping=True verifies connections before checkout so stale connections are recycled.
# - pool_recycle=1800 refreshes idle connections before MySQL wait_timeout closes them.
# - pool_size / max_overflow cap simultaneous DB connections safely under concurrency.
engine = create_engine(
    get_database_url(include_db_name=True),
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
    pool_recycle=1800,
    hide_parameters=True,
    echo=False,
)

# SessionLocal is a factory that creates independent Session objects per request/task.
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides an independent database session per request,
    rolls back any uncommitted transaction on error, and always closes the session.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_tables() -> None:
    """Create all tables registered on Base.metadata if they do not exist yet."""
    # Import models here so SQLAlchemy registers them on Base.metadata before create_all().
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def verify_connection(db: Session) -> bool:
    """Execute a lightweight query (SELECT 1) to verify MySQL connectivity."""
    result = db.execute(text("SELECT 1")).scalar_one()
    return result == 1
