"""Tests for the shared 40 RPM rate limiter and 429 backoff."""

from __future__ import annotations

import asyncio

from nemo.ratelimit import SharedRateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


def test_rate_limiter_never_exceeds_40_in_60s() -> None:
    async def _run() -> None:
        clock = FakeClock()
        limiter = SharedRateLimiter(
            max_rpm=40,
            min_gap=0.0,
            window_seconds=60.0,
            clock=clock,
            sleeper=clock.sleep,
        )

        call_times: list[float] = []

        async def worker() -> None:
            await limiter.acquire()
            call_times.append(clock())

        # Launch 85 concurrent requests sharing the single limiter.
        await asyncio.gather(*(worker() for _ in range(85)))

        assert len(call_times) == 85
        call_times.sort()
        for idx, t in enumerate(call_times):
            # Count calls in the half-open rolling 60s window (t - 60, t]
            in_window = [x for x in call_times if t - 60.0 < x <= t]
            assert len(in_window) <= 40, (
                f"Exceeded 40 calls in 60s window at idx={idx}, t={t}: {len(in_window)}"
            )

    asyncio.run(_run())


def test_rate_limiter_enforces_min_gap() -> None:
    async def _run() -> None:
        clock = FakeClock()
        limiter = SharedRateLimiter(
            max_rpm=40,
            min_gap=1.6,
            window_seconds=60.0,
            clock=clock,
            sleeper=clock.sleep,
        )
        times: list[float] = []
        for _ in range(4):
            await limiter.acquire()
            times.append(clock())
        for a, b in zip(times, times[1:]):
            assert b - a >= 1.6 - 1e-9

    asyncio.run(_run())


def test_429_exponential_backoff_and_countdown() -> None:
    async def _run() -> None:
        clock = FakeClock()
        limiter = SharedRateLimiter(clock=clock, sleeper=clock.sleep)
        assert limiter.backoff_delay(0) == 5.0
        assert limiter.backoff_delay(1) == 10.0
        assert limiter.backoff_delay(2) == 20.0
        assert limiter.backoff_delay(5) == 60.0
        assert limiter.backoff_delay(0, retry_after=12.0) == 12.0

        ticks: list[int] = []
        waited = await limiter.wait_for_429(attempt=0, on_tick=ticks.append)
        assert waited == 5.0
        assert ticks == [5, 4, 3, 2, 1]
        assert clock() == 5.0

    asyncio.run(_run())
