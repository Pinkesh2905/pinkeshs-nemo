"""Shared async rate limiter (40 RPM cap + 429 exponential backoff)."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
import time
from typing import Optional


class SharedRateLimiter:
    """Async rate limiter enforcing both a 60s sliding-window cap and min request gap."""

    def __init__(
        self,
        max_rpm: int = 40,
        min_gap: float = 1.6,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if max_rpm <= 0:
            raise ValueError("max_rpm must be > 0")
        self.max_rpm = max_rpm
        self.min_gap = max(0.0, min_gap)
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleeper or asyncio.sleep
        self._timestamps: deque[float] = deque()
        self._last_call: float | None = None
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()

    def requests_in_window(self) -> int:
        """Return number of requests made in the current rolling window."""
        now = self._clock()
        self._prune(now)
        return len(self._timestamps)

    async def acquire(self) -> int:
        """Wait until a request slot is available and record it. Returns window count."""
        async with self._lock:
            while True:
                now = self._clock()
                self._prune(now)

                wait_gap = 0.0
                if self._last_call is not None and self.min_gap > 0:
                    elapsed = now - self._last_call
                    if elapsed < self.min_gap:
                        wait_gap = self.min_gap - elapsed

                wait_window = 0.0
                if len(self._timestamps) >= self.max_rpm:
                    oldest = self._timestamps[0]
                    wait_window = max(0.0, (oldest + self.window_seconds) - now)

                wait_for = max(wait_gap, wait_window)
                if wait_for <= 0:
                    recorded = self._clock()
                    self._prune(recorded)
                    self._timestamps.append(recorded)
                    self._last_call = recorded
                    return len(self._timestamps)

                await self._sleep(wait_for)

    @staticmethod
    def backoff_delay(
        attempt: int,
        base_delay: float = 5.0,
        max_delay: float = 60.0,
        retry_after: float | None = None,
    ) -> float:
        """Compute exponential backoff seconds for HTTP 429 retries."""
        if retry_after is not None and retry_after > 0:
            return min(retry_after, max_delay)
        return min(base_delay * (2**attempt), max_delay)

    async def wait_for_429(
        self,
        attempt: int,
        retry_after: float | None = None,
        on_tick: Callable[[int], Awaitable[None] | None] | None = None,
    ) -> float:
        """Sleep for exponential 429 backoff with optional per-second countdown callbacks."""
        delay = self.backoff_delay(attempt, retry_after=retry_after)
        remaining = int(round(delay))
        if remaining <= 0:
            await self._sleep(delay)
            return delay

        for sec in range(remaining, 0, -1):
            if on_tick is not None:
                res = on_tick(sec)
                if asyncio.iscoroutine(res):
                    await res
            await self._sleep(1.0)
        return delay


_shared_limiter: Optional[SharedRateLimiter] = None


def get_shared_limiter(max_rpm: int = 40, min_gap: float = 1.6) -> SharedRateLimiter:
    """Return the process-wide shared rate limiter instance."""
    global _shared_limiter
    if _shared_limiter is None:
        _shared_limiter = SharedRateLimiter(max_rpm=max_rpm, min_gap=min_gap)
    return _shared_limiter


def reset_shared_limiter(
    max_rpm: int = 40, min_gap: float = 1.6
) -> SharedRateLimiter:
    """Reset the shared limiter (used in tests or config reloads)."""
    global _shared_limiter
    _shared_limiter = SharedRateLimiter(max_rpm=max_rpm, min_gap=min_gap)
    return _shared_limiter
