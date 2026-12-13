"""Small in-memory sliding-window rate limiter (nothing is persisted)."""

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def exhausted(self, key: str) -> bool:
        """Returns whether key is at the limit, without recording a hit."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return False
            while hits and now - hits[0] > self.window:
                hits.popleft()
            return len(hits) >= self.limit

    def allow(self, key: str) -> bool:
        """Records a hit for key and returns whether it is within the limit."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            # Keep memory bounded: forget keys that went quiet
            if len(self._hits) > 50_000:
                for k in [k for k, v in self._hits.items() if not v]:
                    del self._hits[k]
            return True
