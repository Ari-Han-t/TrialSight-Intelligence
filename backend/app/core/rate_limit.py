"""In-process sliding-window rate limiter (per user or per IP).

State is per process: with several workers/instances the effective limit is multiplied. That is
acceptable for a single-instance free-tier deployment; swap the store for Redis if that changes."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from app.core.errors import RateLimitedError


class SlidingWindowLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, bucket: str, key: str, limit: int, window_seconds: int) -> None:
        now = self._clock()
        with self._lock:
            q = self._events[(bucket, key)]
            while q and q[0] <= now - window_seconds:
                q.popleft()
            if len(q) >= limit:
                retry = max(1, int(q[0] + window_seconds - now) + 1)
                raise RateLimitedError(f"Rate limit exceeded: {limit} requests per {window_seconds}s", retry)
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


limiter = SlidingWindowLimiter()
