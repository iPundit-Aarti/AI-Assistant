"""A simple per-provider circuit breaker, in memory per process.

After `threshold` failures in a row a provider is skipped for `cooldown` seconds. Then one
trial call is allowed: success closes the breaker, failure opens it again at once.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class _State:
    failures: int = 0
    opened_at: float | None = None


class Breaker:
    def __init__(
        self,
        threshold: int = 3,
        cooldown: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self._clock = clock
        self._states: dict[str, _State] = {}

    def is_open(self, key: str) -> bool:
        """True while the provider should be skipped."""
        state = self._states.get(key)
        if state is None or state.opened_at is None:
            return False
        return self._clock() - state.opened_at < self.cooldown

    def state(self, key: str) -> str:
        """'closed', 'open' or 'trial' (cooldown over, next call decides)."""
        state = self._states.get(key)
        if state is None or state.opened_at is None:
            return "closed"
        return "open" if self.is_open(key) else "trial"

    def failed(self, key: str) -> None:
        """Count a failure; open the breaker at the threshold or after a failed trial."""
        state = self._states.setdefault(key, _State())
        state.failures += 1
        if state.opened_at is not None or state.failures >= self.threshold:
            state.opened_at = self._clock()

    def succeeded(self, key: str) -> None:
        """Close the breaker."""
        self._states.pop(key, None)

    def reset(self) -> None:
        """Forget every provider (tests, provider changes)."""
        self._states.clear()
