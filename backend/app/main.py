import logging
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.cache import (
    cache_metrics,
    get_cached_url,
    invalidate_cached_url,
    set_cached_url,
)
from app.config import get_base_url
from app.crud import (
    count_urls,
    create_url,
    get_url_by_short_code,
    list_urls,
    update_url_status,
)
from app.database import get_db, verify_connection
from app.redis_client import verify_redis_connection
from app.schemas import (
    MAX_ALIAS_LENGTH,
    CacheMetricsResponse,
    URLCreateRequest,
    URLCreateResponse,
    URLDetailResponse,
    URLListResponse,
    URLUpdateRequest,
)
from app.security.rate_limiter import enforce_create_url_rate_limit
from app.utils.short_code import DEFAULT_SHORT_CODE_LENGTH, generate_short_code

logger = logging.getLogger(__name__)

MAX_SHORT_CODE_RETRIES = 5
DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 100

app = FastAPI(
    title="Shortly — Distributed URL Shortener API",
    description="FastAPI backend for the Distributed URL Shortener project (Stages 1-7).",
    version="0.7.3",
)


def _extract_db_error_code(exc: SQLAlchemyError) -> str:
    """Return a safe numeric/short database error code when available."""
    orig = getattr(exc, "orig", None)
    orig_args = getattr(orig, "args", None)
    if isinstance(orig_args, tuple) and orig_args and isinstance(orig_args[0], int):
        return str(orig_args[0])
    code = getattr(exc, "code", None)
    if code:
        return str(code)
    return "unknown"


def _log_db_error(context: str, exc: SQLAlchemyError) -> None:
    """Log concise database failure metadata without raw messages, SQL, or credentials."""
    logger.error(
        "%s (exception=%s, db_error_code=%s)",
        context,
        type(exc).__name__,
        _extract_db_error_code(exc),
    )


def _log_redis_error(context: str, exc: RedisError) -> None:
    """Log concise Redis failure metadata without host, port, credentials, or raw messages."""
    logger.error("%s (exception=%s)", context, type(exc).__name__)


@app.exception_handler(SQLAlchemyError)
def sqlalchemy_exception_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    """Safety net ensuring unexpected SQLAlchemy errors return a safe JSON 503."""
    _log_db_error(f"Unhandled database error on {request.method} {request.url.path}", exc)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Database service is temporarily unavailable."},
    )


@app.exception_handler(Exception)
def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Safety net ensuring unexpected errors never leak stack traces or credentials."""
    logger.exception(
        "Unhandled server error (%s) on %s %s",
        type(exc).__name__,
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "An unexpected internal error occurred."},
    )


def _is_short_code_collision(exc: IntegrityError) -> bool:
    """Return True when an IntegrityError indicates a duplicate short_code."""
    orig = exc.orig
    orig_args = getattr(orig, "args", None)
    if orig_args and orig_args[0] == 1062:  # MySQL ER_DUP_ENTRY
        return True
    message = str(orig or exc).lower()
    return "duplicate entry" in message or "unique constraint" in message


def _is_valid_lookup_code(short_code: str) -> bool:
    """Reject non-ASCII or overlong short codes before querying the ascii_bin column."""
    return short_code.isascii() and 1 <= len(short_code) <= MAX_ALIAS_LENGTH


def _utc_now_naive() -> datetime:
    """Return current UTC time without tzinfo to match MySQL DATETIME columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@app.get("/")
def read_root() -> dict[str, str]:
    """Return basic service metadata confirming the API is running."""
    return {
        "message": "Distributed URL Shortener API",
        "status": "running",
    }


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return a simple health status for liveness checks."""
    return {
        "status": "ok",
    }


@app.get("/health/db")
def db_health_check(db: Session = Depends(get_db)) -> dict[str, str]:
    """Verify MySQL database connectivity by executing a lightweight SELECT 1 query."""
    try:
        is_connected = verify_connection(db)
    except SQLAlchemyError as exc:
        _log_db_error("Database health check failed", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection failed.",
        ) from exc

    if not is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database health query returned an unexpected result.",
        )

    return {
        "status": "ok",
        "database": "connected",
    }


@app.get("/health/redis")
def redis_health_check() -> dict[str, str]:
    """Verify Redis connectivity by executing a lightweight PING command."""
    try:
        is_connected = verify_redis_connection()
    except RedisError as exc:
        _log_redis_error("Redis health check failed", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis connection failed.",
        ) from exc

    if not is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Redis health check returned an unexpected result.",
        )

    return {
        "status": "ok",
        "redis": "connected",
    }


@app.get("/metrics/cache", response_model=CacheMetricsResponse)
def get_cache_metrics() -> CacheMetricsResponse:
    """Return safe, in-memory Redis cache observability counters."""
    return CacheMetricsResponse(**cache_metrics.snapshot())


@app.get("/api/urls", response_model=URLListResponse)
def get_all_urls(
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> URLListResponse:
    """Return a paginated list of stored URLs and total record count."""
    try:
        items = list_urls(db=db, limit=limit, offset=offset)
        total = count_urls(db=db)
    except SQLAlchemyError as exc:
        _log_db_error("Database error while listing URLs", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A database error occurred while listing URLs.",
        ) from exc

    return URLListResponse(
        items=[URLDetailResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@app.post(
    "/api/urls",
    response_model=URLCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_create_url_rate_limit)],
    responses={429: {"description": "Rate limit exceeded."}},
)
def create_short_url(
    payload: URLCreateRequest,
    db: Session = Depends(get_db),
) -> URLCreateResponse:
    """Create a shortened URL using an optional custom alias or a random Base62 short code."""
    original_url = str(payload.original_url)
    base_url = get_base_url()
    expires_at = (
        _utc_now_naive() + timedelta(hours=payload.expires_in_hours)
        if payload.expires_in_hours is not None
        else None
    )

    if payload.custom_alias is not None:
        try:
            url_record = create_url(
                db=db,
                original_url=original_url,
                short_code=payload.custom_alias,
                is_active=True,
                expires_at=expires_at,
            )
            return URLCreateResponse(
                original_url=url_record.original_url,
                short_code=url_record.short_code,
                short_url=f"{base_url}/{url_record.short_code}",
                is_active=url_record.is_active,
                expires_at=url_record.expires_at,
            )
        except IntegrityError as exc:
            if _is_short_code_collision(exc):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Custom alias '{payload.custom_alias}' is already in use.",
                ) from exc
            _log_db_error("Non-collision integrity error while creating custom alias", exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="A database integrity error occurred while saving the URL.",
            ) from exc
        except SQLAlchemyError as exc:
            _log_db_error("Database error while creating custom alias", exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="A database error occurred while saving the URL.",
            ) from exc

    for _ in range(MAX_SHORT_CODE_RETRIES):
        short_code = generate_short_code(length=DEFAULT_SHORT_CODE_LENGTH)
        try:
            url_record = create_url(
                db=db,
                original_url=original_url,
                short_code=short_code,
                is_active=True,
                expires_at=expires_at,
            )
            return URLCreateResponse(
                original_url=url_record.original_url,
                short_code=url_record.short_code,
                short_url=f"{base_url}/{url_record.short_code}",
                is_active=url_record.is_active,
                expires_at=url_record.expires_at,
            )
        except IntegrityError as exc:
            if _is_short_code_collision(exc):
                # Short code already exists in MySQL; retry with a new random code.
                continue
            _log_db_error("Non-collision integrity error while creating short URL", exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="A database integrity error occurred while saving the URL.",
            ) from exc
        except SQLAlchemyError as exc:
            _log_db_error("Database error while creating short URL", exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="A database error occurred while saving the URL.",
            ) from exc

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Could not generate a unique short code after multiple attempts. Please try again.",
    )


@app.get("/api/urls/{short_code}", response_model=URLDetailResponse)
def get_url_details(
    short_code: str,
    db: Session = Depends(get_db),
) -> URLDetailResponse:
    """Return full metadata for a specific shortened URL."""
    if not _is_valid_lookup_code(short_code):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    try:
        url_record = get_url_by_short_code(db=db, short_code=short_code)
    except SQLAlchemyError as exc:
        _log_db_error("Database error while retrieving URL details", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A database error occurred while retrieving the URL.",
        ) from exc

    if url_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    return URLDetailResponse.model_validate(url_record)


@app.patch("/api/urls/{short_code}", response_model=URLDetailResponse)
def update_url(
    short_code: str,
    payload: URLUpdateRequest,
    db: Session = Depends(get_db),
) -> URLDetailResponse:
    """Activate or deactivate a shortened URL without deleting its database record."""
    if not _is_valid_lookup_code(short_code):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    try:
        url_record = get_url_by_short_code(db=db, short_code=short_code)
    except SQLAlchemyError as exc:
        _log_db_error("Database error while retrieving URL for update", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A database error occurred while retrieving the URL.",
        ) from exc

    if url_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    try:
        updated_record = update_url_status(
            db=db,
            url_record=url_record,
            is_active=payload.is_active,
        )
    except SQLAlchemyError as exc:
        _log_db_error("Database error while updating URL status", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A database error occurred while updating the URL.",
        ) from exc

    # Invalidate cache on any status change (deactivation or reactivation).
    # Redis errors are logged safely and never fail the already-committed MySQL update.
    invalidate_cached_url(updated_record.short_code)

    return URLDetailResponse.model_validate(updated_record)


# Keep this dynamic single-segment route last so static routes take precedence.
@app.get(
    "/{short_code}",
    status_code=status.HTTP_302_FOUND,
    responses={
        302: {"description": "Redirect to the original URL."},
        404: {"description": "Short code not found."},
        410: {"description": "Short code has been deactivated or has expired."},
    },
)
def redirect_to_original_url(
    short_code: str,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Redirect using Redis cache-aside with MySQL as source of truth and safe fallback."""
    if not _is_valid_lookup_code(short_code):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    cached_url, cache_expired = get_cached_url(short_code)
    if cache_expired:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=f"Short code '{short_code}' has expired.",
        )
    if cached_url is not None:
        return RedirectResponse(
            url=cached_url.original_url,
            status_code=status.HTTP_302_FOUND,
        )

    try:
        url_record = get_url_by_short_code(db=db, short_code=short_code)
    except SQLAlchemyError as exc:
        _log_db_error("Database error while redirecting URL", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A database error occurred while retrieving the URL.",
        ) from exc

    if url_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    if not url_record.is_active:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=f"Short code '{short_code}' has been deactivated.",
        )

    if url_record.expires_at is not None and url_record.expires_at <= _utc_now_naive():
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=f"Short code '{short_code}' has expired.",
        )

    # Cache only active, non-expired URLs; write errors are logged safely without failing redirect.
    set_cached_url(
        short_code=url_record.short_code,
        original_url=url_record.original_url,
        expires_at=url_record.expires_at,
    )

    return RedirectResponse(
        url=url_record.original_url,
        status_code=status.HTTP_302_FOUND,
    )
