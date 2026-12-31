import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

import redis
from redis.exceptions import RedisError

from app.config import get_cache_ttl_seconds
from app.redis_client import get_redis_client

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachedURL:
    """Value stored in Redis for a shortened URL."""

    original_url: str
    expires_at: datetime | None


class CacheMetrics:
    """Thread-safe in-memory counters for cache observability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._redis_errors = 0
        self._mysql_fallbacks = 0

    def record_hit(self) -> None:
        with self._lock:
            self._hits += 1

    def record_miss(self) -> None:
        with self._lock:
            self._misses += 1

    def record_redis_error(self, mysql_fallback: bool = False) -> None:
        with self._lock:
            self._redis_errors += 1
            if mysql_fallback:
                self._mysql_fallbacks += 1

    def snapshot(self) -> dict[str, int | float]:
        with self._lock:
            total = self._hits + self._misses
            hit_rate = round((self._hits / total) * 100.0, 2) if total > 0 else 0.0
            return {
                "cache_hits": self._hits,
                "cache_misses": self._misses,
                "redis_errors": self._redis_errors,
                "mysql_fallbacks": self._mysql_fallbacks,
                "hit_rate_percent": hit_rate,
            }

    def reset(self) -> None:
        with self._lock:
            self._hits = 0
            self._misses = 0
            self._redis_errors = 0
            self._mysql_fallbacks = 0


cache_metrics = CacheMetrics()


def build_url_cache_key(short_code: str) -> str:
    """Build the case-sensitive Redis key for a short code."""
    return f"url:{short_code}"


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _log_cache_redis_error(action: str, exc: RedisError) -> None:
    """Log sanitized Redis cache failure metadata without host, port, or credentials."""
    logger.error("%s (exception=%s)", action, type(exc).__name__)


def compute_cache_ttl(expires_at: datetime | None) -> int | None:
    """
    Compute the Redis TTL in seconds for a URL.

    - Non-expiring URLs use REDIS_CACHE_TTL_SECONDS.
    - Expiring URLs use min(default_ttl, remaining_seconds) so the cache entry
      never outlives the URL's expiration timestamp.
    - Already-expired URLs return None (must not be cached).
    """
    default_ttl = get_cache_ttl_seconds()
    if expires_at is None:
        return default_ttl

    remaining_seconds = int((expires_at - _utc_now_naive()).total_seconds())
    if remaining_seconds <= 0:
        return None
    return min(default_ttl, remaining_seconds)


def get_cached_url(
    short_code: str,
    client: redis.Redis | None = None,
    record_metrics: bool = True,
) -> tuple[CachedURL | None, bool]:
    """
    Look up a short code in Redis.

    Returns (cached_url, is_expired):
    - (CachedURL, False) on a valid cache HIT.
    - (None, True) if a cached entry exists but is already past expires_at.
    - (None, False) on cache MISS or Redis error (graceful fallback to MySQL).
    """
    target_client = client if client is not None else get_redis_client()
    key = build_url_cache_key(short_code)

    try:
        raw_value = target_client.get(key)
    except RedisError as exc:
        _log_cache_redis_error("Redis cache read failed; falling back to MySQL", exc)
        if record_metrics:
            cache_metrics.record_redis_error(mysql_fallback=True)
        return None, False

    if raw_value is None:
        if record_metrics:
            cache_metrics.record_miss()
        return None, False

    try:
        data = json.loads(raw_value)
        original_url = data["original_url"]
        raw_expires_at = data.get("expires_at")
        expires_at = (
            datetime.fromisoformat(raw_expires_at)
            if raw_expires_at is not None
            else None
        )
    except (ValueError, KeyError, TypeError):
        logger.warning("Corrupted cache payload encountered; falling back to MySQL")
        if record_metrics:
            cache_metrics.record_miss()
        try:
            target_client.delete(key)
        except RedisError:
            pass
        return None, False

    if expires_at is not None and expires_at <= _utc_now_naive():
        if record_metrics:
            cache_metrics.record_miss()
        try:
            target_client.delete(key)
        except RedisError:
            pass
        return None, True

    if record_metrics:
        cache_metrics.record_hit()
    return CachedURL(original_url=original_url, expires_at=expires_at), False


def set_cached_url(
    short_code: str,
    original_url: str,
    expires_at: datetime | None,
    client: redis.Redis | None = None,
    record_metrics: bool = True,
) -> bool:
    """
    Store an active, non-expired URL in Redis with bounded TTL.

    Returns True if written to Redis, False if skipped (expired) or on Redis error.
    """
    ttl = compute_cache_ttl(expires_at)
    if ttl is None:
        return False

    target_client = client if client is not None else get_redis_client()
    key = build_url_cache_key(short_code)
    payload = json.dumps(
        {
            "original_url": original_url,
            "expires_at": expires_at.isoformat() if expires_at is not None else None,
        }
    )

    try:
        target_client.setex(key, ttl, payload)
        return True
    except RedisError as exc:
        _log_cache_redis_error("Redis cache write failed; continuing without caching", exc)
        if record_metrics:
            cache_metrics.record_redis_error(mysql_fallback=False)
        return False


def invalidate_cached_url(
    short_code: str,
    client: redis.Redis | None = None,
    record_metrics: bool = True,
) -> bool:
    """
    Delete a short code from Redis after deactivation or status updates.

    Redis failures are logged safely and never fail a committed MySQL update.
    """
    target_client = client if client is not None else get_redis_client()
    key = build_url_cache_key(short_code)

    try:
        target_client.delete(key)
        return True
    except RedisError as exc:
        _log_cache_redis_error("Redis cache invalidation failed after DB update", exc)
        if record_metrics:
            cache_metrics.record_redis_error(mysql_fallback=False)
        return False
