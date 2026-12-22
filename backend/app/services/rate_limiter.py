"""Token- and request-rate limiter designed for free-tier LLM API limits."""

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Tuple

from app.config import get_settings


@dataclass
class RateLimitSnapshot:
    current_rpm: int
    current_tpm: int
    rpm_limit: int
    tpm_limit: int


class APIRateLimiter:
    """Sliding 60-second window limiter tracking requests/min and tokens/min."""

    def __init__(self, max_rpm: int | None = None, max_tpm: int | None = None):
        settings = get_settings()
        self.max_rpm = max_rpm or settings.api_max_rpm
        self.max_tpm = max_tpm or settings.api_max_tpm
        self._lock = threading.Lock()
        self._requests: Deque[float] = deque()
        self._tokens: Deque[Tuple[float, int]] = deque()

    def _prune(self, now: float) -> None:
        cutoff = now - 60.0
        while self._requests and self._requests[0] < cutoff:
            self._requests.popleft()
        while self._tokens and self._tokens[0][0] < cutoff:
            self._tokens.popleft()

    def can_proceed(self, estimated_tokens: int = 0) -> bool:
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if len(self._requests) >= self.max_rpm:
                return False
            if sum(t for _, t in self._tokens) + estimated_tokens > self.max_tpm:
                return False
            return True

    def record(self, tokens: int = 0) -> None:
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            self._requests.append(now)
            if tokens > 0:
                self._tokens.append((now, tokens))

    def snapshot(self) -> RateLimitSnapshot:
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            return RateLimitSnapshot(
                current_rpm=len(self._requests),
                current_tpm=sum(t for _, t in self._tokens),
                rpm_limit=self.max_rpm,
                tpm_limit=self.max_tpm,
            )


api_rate_limiter = APIRateLimiter()
