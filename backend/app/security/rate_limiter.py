import math
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, Request, status

from app.config import get_rate_limit_settings


class SlidingWindowRateLimiter:
    """
    Thread-safe, in-memory IP rate limiter using the Sliding Window Log algorithm.

    Stores a deque of monotonic timestamps per client IP. Timestamps older than
    `window_seconds` are evicted before checking whether a new request fits within
    `max_requests`. Inactive client entries are pruned periodically to prevent
    unbounded memory growth.
    """

    def __init__(
        self,
        max_requests: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be greater than 0")

        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._requests: dict[str, deque[float]] = {}
        self._last_cleanup = clock()

    def _cleanup_inactive_clients(self, cutoff: float) -> None:
        """Remove clients whose most recent timestamp is outside the active window."""
        stale_clients = [
            client_id
            for client_id, timestamps in self._requests.items()
            if not timestamps or timestamps[-1] <= cutoff
        ]
        for client_id in stale_clients:
            del self._requests[client_id]

    def allow_request(self, client_id: str) -> tuple[bool, int]:
        """
        Check and record a request for `client_id`.

        Returns (allowed, retry_after_seconds). Rejected requests are NOT recorded
        in the log so retrying does not keep extending a client's lockout.
        """
        with self._lock:
            now = self._clock()
            cutoff = now - self.window_seconds

            # Periodically remove clients that have stopped sending requests.
            if now - self._last_cleanup >= self.window_seconds:
                self._cleanup_inactive_clients(cutoff)
                self._last_cleanup = now

            timestamps = self._requests.get(client_id)
            if timestamps is not None:
                while timestamps and timestamps[0] <= cutoff:
                    timestamps.popleft()
                if not timestamps:
                    del self._requests[client_id]
                    timestamps = None

            if timestamps is not None and len(timestamps) >= self.max_requests:
                remaining = (timestamps[0] + self.window_seconds) - now
                retry_after = max(1, math.ceil(remaining))
                return False, retry_after

            if timestamps is None:
                timestamps = deque()
                self._requests[client_id] = timestamps

            timestamps.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all tracked client histories (useful for isolated tests)."""
        with self._lock:
            self._requests.clear()
            self._last_cleanup = self._clock()


def get_client_ip(request: Request) -> str:
    """
    Return the actual ASGI client IP address.

    Does not trust X-Forwarded-For or similar proxy headers because no trusted
    reverse proxy is configured in this stage.
    """
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


# Module-level limiter shared across requests inside a single app worker process.
_rate_limit_requests, _rate_limit_window_seconds = get_rate_limit_settings()
create_url_rate_limiter = SlidingWindowRateLimiter(
    max_requests=_rate_limit_requests,
    window_seconds=_rate_limit_window_seconds,
)


def enforce_create_url_rate_limit(request: Request) -> None:
    """FastAPI dependency enforcing the sliding-window rate limit on POST /api/urls."""
    client_ip = get_client_ip(request)
    allowed, retry_after = create_url_rate_limiter.allow_request(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Rate limit exceeded. Maximum {create_url_rate_limiter.max_requests} "
                f"requests per {int(create_url_rate_limiter.window_seconds)} seconds allowed. "
                f"Please retry after {retry_after} second(s)."
            ),
            headers={"Retry-After": str(retry_after)},
        )
