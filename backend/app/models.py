from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Text, func
from sqlalchemy.dialects.mysql import VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class URL(Base):
    """SQLAlchemy ORM model representing a row in the `urls` table."""

    __tablename__ = "urls"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    original_url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    short_code: Mapped[str] = mapped_column(
        # Case-sensitive Base62 storage: "aB12xY9" != "ab12xy9"
        VARCHAR(32, charset="ascii", collation="ascii_bin"),
        unique=True,
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.current_timestamp(),
        nullable=False,
    )

    def __repr__(self) -> str:
        return (
            f"URL(id={self.id!r}, short_code={self.short_code!r}, "
            f"original_url={self.original_url!r})"
        )
