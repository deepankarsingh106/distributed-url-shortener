import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.security.url_validator import MAX_URL_LENGTH, validate_raw_url

CUSTOM_ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9-]+$")
MIN_ALIAS_LENGTH = 3
MAX_ALIAS_LENGTH = 32
MAX_EXPIRES_IN_HOURS = 8760  # 1 year
RESERVED_ALIASES = {"api", "docs", "health", "metrics", "openapi.json", "redoc"}


class URLCreateRequest(BaseModel):
    """Request body schema for creating a shortened URL."""

    original_url: HttpUrl
    custom_alias: str | None = Field(
        default=None,
        description="Optional custom alias (3-32 chars: letters, numbers, hyphens).",
    )
    expires_in_hours: int | None = Field(
        default=None,
        gt=0,
        le=MAX_EXPIRES_IN_HOURS,
        description=(
            f"Optional expiration duration in hours (integer between 1 and {MAX_EXPIRES_IN_HOURS})."
        ),
    )

    @field_validator("original_url", mode="before")
    @classmethod
    def validate_raw_original_url(cls, value):
        if not isinstance(value, str):
            raise ValueError("original_url must be a string.")
        return validate_raw_url(value)

    @field_validator("original_url")
    @classmethod
    def validate_original_url_length(cls, value: HttpUrl) -> HttpUrl:
        if len(str(value)) > MAX_URL_LENGTH:
            raise ValueError(
                f"original_url must not exceed {MAX_URL_LENGTH} characters."
            )
        return value

    @field_validator("expires_in_hours", mode="before")
    @classmethod
    def require_plain_int_expiration(cls, value):
        # Reject booleans (bool subclasses int in Python) and coerced strings/floats like "24" or 1.5.
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("expires_in_hours must be a positive integer.")
        return value

    @field_validator("custom_alias")
    @classmethod
    def validate_custom_alias(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not (MIN_ALIAS_LENGTH <= len(value) <= MAX_ALIAS_LENGTH):
            raise ValueError(
                f"custom_alias must be between {MIN_ALIAS_LENGTH} and {MAX_ALIAS_LENGTH} characters long."
            )
        if not CUSTOM_ALIAS_PATTERN.fullmatch(value):
            raise ValueError(
                "custom_alias may only contain letters, numbers, and hyphens."
            )
        if value.lower() in RESERVED_ALIASES:
            raise ValueError(f"custom_alias '{value}' is reserved and cannot be used.")
        return value

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "original_url": "https://www.example.com/very/long/url",
                "custom_alias": "my-portfolio",
                "expires_in_hours": 24,
            }
        },
    )


class URLCreateResponse(BaseModel):
    """Response body schema returned after creating a shortened URL."""

    original_url: str
    short_code: str
    short_url: str
    is_active: bool = True
    expires_at: datetime | None = None

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "original_url": "https://www.example.com/very/long/url",
                "short_code": "my-portfolio",
                "short_url": "http://localhost:8000/my-portfolio",
                "is_active": True,
                "expires_at": "2026-12-31T16:00:00",
            }
        }
    )


class URLDetailResponse(BaseModel):
    """Complete URL metadata returned by management endpoints."""

    original_url: str
    short_code: str
    created_at: datetime
    is_active: bool
    expires_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class URLListResponse(BaseModel):
    """Paginated response returned by GET /api/urls."""

    items: list[URLDetailResponse]
    total: int
    limit: int
    offset: int


class URLUpdateRequest(BaseModel):
    """Request body schema for updating a URL's active status."""

    is_active: bool

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "is_active": False,
            }
        },
    )


class CacheMetricsResponse(BaseModel):
    """Observability metrics returned by GET /metrics/cache."""

    cache_hits: int
    cache_misses: int
    redis_errors: int
    mysql_fallbacks: int
    hit_rate_percent: float
