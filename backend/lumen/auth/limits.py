"""Brute-force protection for sign-in (DESIGN §19.1): after 5 failed tries within a
minute from one address, or for one account, sign-in is refused until a minute after the
first of those tries.

Kept in the API process's memory: `lumen serve` runs one API process. Behind Caddy the
address is the real client's (uvicorn trusts the proxy headers from 127.0.0.1).
"""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable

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
