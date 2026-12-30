from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db, verify_connection

app = FastAPI(
    title="Distributed URL Shortener API",
    description="FastAPI backend for the Distributed URL Shortener project (Stage 1 + Stage 2).",
    version="0.2.0",
)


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
