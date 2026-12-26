from fastapi import FastAPI

app = FastAPI(
    title="Distributed URL Shortener API",
    description="Minimal FastAPI backend for Stage 1 of the Distributed URL Shortener project.",
    version="0.1.0",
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
