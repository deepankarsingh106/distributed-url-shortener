import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv

# Resolve backend/.env regardless of the current working directory.
BACKEND_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BACKEND_DIR / ".env"

# Load variables from backend/.env into the process environment if the file exists.
# Existing shell environment variables take precedence over .env values.
load_dotenv(dotenv_path=ENV_FILE)


def get_db_settings() -> dict[str, str]:
    """Read MySQL connection settings from environment variables."""
    return {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": os.getenv("DB_PORT", "3306"),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "name": os.getenv("DB_NAME", "url_shortener"),
    }


def get_database_url(include_db_name: bool = True) -> str:
    """
    Build a SQLAlchemy MySQL connection URL using PyMySQL.

    If DATABASE_URL is explicitly set in the environment and `include_db_name` is True,
    that URL is returned directly. Otherwise, the URL is assembled from DB_* variables
    with password URL-encoding so special characters never break parsing.
    """
    explicit_url = os.getenv("DATABASE_URL")
    if explicit_url and include_db_name:
        return explicit_url

    settings = get_db_settings()
    encoded_user = quote_plus(settings["user"])
    encoded_password = quote_plus(settings["password"])
    base_url = (
        f"mysql+pymysql://{encoded_user}:{encoded_password}"
        f"@{settings['host']}:{settings['port']}"
    )

    if include_db_name:
        return f"{base_url}/{settings['name']}?charset=utf8mb4"
    return f"{base_url}/?charset=utf8mb4"


def get_base_url() -> str:
    """Return the public base URL used when building full shortened URLs."""
    return os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")


def get_rate_limit_settings() -> tuple[int, int]:
    """Read and validate (max_requests, window_seconds) from environment variables."""
    raw_requests = os.getenv("RATE_LIMIT_REQUESTS", "10")
    raw_window = os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60")

    try:
        max_requests = int(raw_requests)
        window_seconds = int(raw_window)
    except ValueError as exc:
        raise ValueError(
            "RATE_LIMIT_REQUESTS and RATE_LIMIT_WINDOW_SECONDS must be positive integers."
        ) from exc

    if max_requests < 1 or window_seconds < 1:
        raise ValueError(
            "RATE_LIMIT_REQUESTS and RATE_LIMIT_WINDOW_SECONDS must be at least 1."
        )

    return max_requests, window_seconds


def get_block_private_urls() -> bool:
    """
    Read BLOCK_PRIVATE_URLS policy from environment variables.

    Defaults to False for local development because redirects are client-side
    (HTTP 302). Set to True in production or if server-side fetching is added.
    """
    raw_value = os.getenv("BLOCK_PRIVATE_URLS", "false").strip().lower()
    if raw_value in {"true", "1", "yes"}:
        return True
    if raw_value in {"false", "0", "no"}:
        return False
    raise ValueError(
        "BLOCK_PRIVATE_URLS must be a boolean value (true/false, 1/0, yes/no)."
    )


def get_redis_settings() -> dict[str, str | int]:
    """Read and validate Redis connection settings from environment variables."""
    host = os.getenv("REDIS_HOST", "127.0.0.1").strip() or "127.0.0.1"
    raw_port = os.getenv("REDIS_PORT", "6379")
    raw_db = os.getenv("REDIS_DB", "0")

    try:
        port = int(raw_port)
        db = int(raw_db)
    except ValueError as exc:
        raise ValueError("REDIS_PORT and REDIS_DB must be integers.") from exc

    if not (1 <= port <= 65535):
        raise ValueError("REDIS_PORT must be between 1 and 65535.")
    if db < 0:
        raise ValueError("REDIS_DB must be 0 or greater.")

    return {
        "host": host,
        "port": port,
        "db": db,
    }


def get_cache_ttl_seconds() -> int:
    """Read and validate the default Redis cache TTL (in seconds) for non-expiring URLs."""
    raw_ttl = os.getenv("REDIS_CACHE_TTL_SECONDS", "3600")
    try:
        ttl_seconds = int(raw_ttl)
    except ValueError as exc:
        raise ValueError("REDIS_CACHE_TTL_SECONDS must be a positive integer.") from exc

    if ttl_seconds < 1:
        raise ValueError("REDIS_CACHE_TTL_SECONDS must be at least 1.")

    return ttl_seconds
