"""API access controls and lightweight HTTP rate limiting."""

import time
from collections import defaultdict, deque
from typing import Deque, Dict

from fastapi import Header, HTTPException, Request, status

from app.config import get_settings


class SlidingWindowRateLimiter:
    """Thread-safe-enough in-process HTTP rate limiter per client key."""

    def __init__(self, max_requests: int = 120, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please slow down and retry shortly.",
            )
        bucket.append(now)


_http_limiter = SlidingWindowRateLimiter(
    max_requests=get_settings().rate_limit_per_minute_http,
    window_seconds=60,
)


def verify_api_key(x_api_key: str | None = Header(default=None)) -> str | None:
    """If API_KEYS env var is configured, require matching X-API-Key header."""
    settings = get_settings()
    allowed = settings.configured_api_keys
    if not allowed:
        return None
    if not x_api_key or x_api_key not in allowed:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key.",
        )
    return x_api_key


def enforce_http_rate_limit(request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    _http_limiter.check(client)
