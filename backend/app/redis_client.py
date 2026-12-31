import redis

from app.config import get_redis_settings

_redis_settings = get_redis_settings()

# Reusable Redis client backed by redis-py's thread-safe lazy ConnectionPool.
# Creating the client does not open a network socket until a command (e.g. ping) runs,
# so FastAPI startup succeeds even if Redis is temporarily offline.
redis_client = redis.Redis(
    host=str(_redis_settings["host"]),
    port=int(_redis_settings["port"]),
    db=int(_redis_settings["db"]),
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
)


def get_redis_client() -> redis.Redis:
    """Return the shared Redis client instance."""
    return redis_client


def verify_redis_connection(client: redis.Redis | None = None) -> bool:
    """Send a lightweight PING command to verify Redis connectivity."""
    target_client = client if client is not None else redis_client
    return bool(target_client.ping())
