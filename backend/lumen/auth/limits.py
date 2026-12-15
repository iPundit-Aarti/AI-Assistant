"""Brute-force protection for sign-in (DESIGN §19.1): after 5 failed tries within a
minute from one address, or for one account, sign-in is refused until a minute after the
first of those tries.

`RateLimit` (task 11.2): at most so many uses per time window for each key, for chat
questions and live-update requests (`security.*` settings).

Kept in the API process's memory: `lumen serve` runs one API process. Behind Caddy the
address is the real client's (uvicorn trusts the proxy headers from 127.0.0.1).
"""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable, Sequence

MAX_FAILURES = 5
WINDOW_SECONDS = 60.0


class LoginLimiter:
    """Counts failed sign-ins per address and per account."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failures: defaultdict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        times = self._failures[key]
        while times and self._clock() - times[0] >= WINDOW_SECONDS:
            times.popleft()
        return times

    def _seconds_left(self, key: str) -> int:
        times = self._recent(key)
        if len(times) < MAX_FAILURES:
            return 0
        return max(1, math.ceil(times[-MAX_FAILURES] + WINDOW_SECONDS - self._clock()))

    def blocked_for(self, address: str, email: str) -> int:
        """Seconds until this address and account may try again (0 = now)."""
        return max(self._seconds_left(f"ip:{address}"), self._seconds_left(_account(email)))

    def failed(self, address: str, email: str) -> None:
        """Record a failed sign-in."""
        now = self._clock()
        for key in (f"ip:{address}", _account(email)):
            self._recent(key).append(now)

    def succeeded(self, email: str) -> None:
        """A correct password clears the account's failures (the address keeps its own)."""
        self._failures.pop(_account(email), None)


def _account(email: str) -> str:
    return f"account:{email.strip().lower()}"


class RateLimit:
    """At most `limit` uses per `window_seconds` for each key (`limit` 0: no limit)."""

    def __init__(
        self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._uses: defaultdict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        times = self._uses.get(key)
        if times is None:
            return deque()
        while times and self._clock() - times[0] >= self.window_seconds:
            times.popleft()
        if not times:  # forget people who stopped, so memory doesn't grow
            del self._uses[key]
        return times

    def wait_seconds(self, key: str) -> int:
        """Seconds until `key` may be used again (0 = now)."""
        if self.limit <= 0:
            return 0
        times = self._recent(key)
        if len(times) < self.limit:
            return 0
        return max(1, math.ceil(times[-self.limit] + self.window_seconds - self._clock()))

    def use(self, key: str) -> None:
        """Count one use of `key` now."""
        if self.limit > 0:
            self._recent(key)
            self._uses[key].append(self._clock())


def take(limits: Sequence[RateLimit], key: str) -> int:
    """Count one use of `key` in every limit if all of them allow it, and return 0; else
    return the seconds to wait, and nothing is counted (a refused try uses up nothing)."""
    wait = max((limit.wait_seconds(key) for limit in limits), default=0)
    if wait == 0:
        for limit in limits:
            limit.use(key)
    return wait
