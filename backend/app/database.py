from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_database_url


class Base(DeclarativeBase):
    """Base class that all SQLAlchemy ORM models inherit from."""


# The Engine manages the connection pool to MySQL.
# pool_pre_ping=True tests connections before checkout so stale connections are recycled.
engine = create_engine(
    get_database_url(include_db_name=True),
    pool_pre_ping=True,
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
    FastAPI dependency that provides a database session for a single request
    and guarantees it is closed when the request finishes.
    """
    db = SessionLocal()
    try:
        yield db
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
