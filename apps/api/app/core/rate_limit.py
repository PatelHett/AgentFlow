"""In-process sliding-window rate limiter (ADR-018).

State lives in this process: it is lost on restart and is not shared between API replicas, so with
N replicas the effective limit is up to N times the configured one. That is the accepted trade-off
for the single-host Docker deployment (no extra moving part on the request path); the interface
is small (``hit``) so a Redis-backed limiter can replace it when the API is scaled out.
"""

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000) -> None:
        self._clock = clock
        self._max_keys = max_keys
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: str, *, limit: int, window: float) -> int | None:
        """Record a request. None if allowed, else the whole seconds until it would be.

        Rejected requests are not recorded, so an attacker cannot extend their own block.
        """
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            self._hits.move_to_end(key)
            while hits and hits[0] <= now - window:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, math.ceil(hits[0] + window - now))
            hits.append(now)
            self._evict(now - window)
            return None

    def tracked_keys(self) -> int:
        with self._lock:
            return len(self._hits)

    def _evict(self, cutoff: float) -> None:
        """Drop idle keys (oldest first) so a flood of distinct addresses cannot grow memory."""
        while len(self._hits) > self._max_keys:
            key, hits = next(iter(self._hits.items()))
            if hits and hits[-1] > cutoff:
                # Everything left is recent: drop the least recently used key regardless.
                self._hits.popitem(last=False)
            else:
                del self._hits[key]
