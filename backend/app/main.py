from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_base_url
from app.crud import create_url, get_url_by_short_code
from app.database import get_db, verify_connection
from app.schemas import URLCreateRequest, URLCreateResponse
from app.utils.short_code import DEFAULT_SHORT_CODE_LENGTH, generate_short_code

MAX_SHORT_CODE_RETRIES = 5

app = FastAPI(
    title="Distributed URL Shortener API",
    description="FastAPI backend for the Distributed URL Shortener project (Stages 1-4).",
    version="0.4.0",
)


def _is_short_code_collision(exc: IntegrityError) -> bool:
    """Return True when an IntegrityError indicates a duplicate short_code."""
    orig = exc.orig
    orig_args = getattr(orig, "args", None)
    if orig_args and orig_args[0] == 1062:  # MySQL ER_DUP_ENTRY
        return True
    message = str(orig or exc).lower()
    return "duplicate entry" in message or "unique constraint" in message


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
        detail_message = str(exc.__cause__ or exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database connection failed: {detail_message}",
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


@app.post(
    "/api/urls",
    response_model=URLCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_short_url(
    payload: URLCreateRequest,
    db: Session = Depends(get_db),
) -> URLCreateResponse:
    """Validate a long URL, generate a unique Base62 short code, store it in MySQL, and return it."""
    original_url = str(payload.original_url)
    base_url = get_base_url()

    for _ in range(MAX_SHORT_CODE_RETRIES):
        short_code = generate_short_code(length=DEFAULT_SHORT_CODE_LENGTH)
        try:
            url_record = create_url(
                db=db,
                original_url=original_url,
                short_code=short_code,
            )
            return URLCreateResponse(
                original_url=url_record.original_url,
                short_code=url_record.short_code,
                short_url=f"{base_url}/{url_record.short_code}",
            )
        except IntegrityError as exc:
            if _is_short_code_collision(exc):
                # Short code already exists in MySQL; retry with a new random code.
                continue
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="A database integrity error occurred while saving the URL.",
            ) from exc
        except SQLAlchemyError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="A database error occurred while saving the URL.",
            ) from exc

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Could not generate a unique short code after multiple attempts. Please try again.",
    )


# Keep this dynamic single-segment route last so static routes take precedence.
@app.get(
    "/{short_code}",
    status_code=status.HTTP_302_FOUND,
    responses={
        302: {"description": "Redirect to the original URL."},
        404: {"description": "Short code not found."},
    },
)
def redirect_to_original_url(
    short_code: str,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Look up a short code in MySQL and redirect to its original URL (HTTP 302)."""
    if not short_code.isascii():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    try:
        url_record = get_url_by_short_code(db=db, short_code=short_code)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A database error occurred while retrieving the URL.",
        ) from exc

    if url_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Short code '{short_code}' not found.",
        )

    return RedirectResponse(
        url=url_record.original_url,
        status_code=status.HTTP_302_FOUND,
    )
