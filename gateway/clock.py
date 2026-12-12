"""Injectable time and randomness (NFR4.4, tech-stack-decisions.md).

StateSync, the supervisors, ``ConnectionTracker`` and the debounce timers get
a ``Clock`` and a ``RandomSource`` through their constructors. Production
code uses ``SystemClock`` and ``SystemRandom``; tests use a manual clock and
a seeded ``random.Random``, so debounce, timeouts and backoff are
deterministic.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Monotonic time for intervals, wall time for timestamps, and an async sleep."""

    def monotonic(self) -> float: ...

    def now(self) -> datetime: ...

    async def sleep(self, seconds: float) -> None: ...


class RandomSource(Protocol):
    """The part of ``random.Random`` the core uses (jitter, poll offsets)."""

    def uniform(self, a: float, b: float) -> float: ...


class SystemClock:
    """The real clock: ``time.monotonic``, UTC wall time and ``asyncio.sleep``."""

    def monotonic(self) -> float:
        return time.monotonic()

    def now(self) -> datetime:
        return datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


async def finishes_within(work: Awaitable[object], clock: Clock, seconds: float) -> bool:
    """Wait for ``work`` at most ``seconds`` on ``clock``; ``True`` when it finished in time.

    Unlike ``asyncio.wait_for`` the limit follows the injected clock, so tests
    with a manual clock decide when it passes. Work that did not finish is
    cancelled.
    """
    task = asyncio.ensure_future(work)
    timer = asyncio.ensure_future(clock.sleep(seconds))
    try:
        done, _ = await asyncio.wait({task, timer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for pending in (task, timer):
            if not pending.done():
                pending.cancel()
    if task in done:
        task.result()  # re-raise an exception of the work
        return True
    return False


def system_random() -> RandomSource:
    """A non-cryptographic random source for jitter; never used for keys or nonces."""
    return random.Random()  # noqa: S311 - jitter and poll offsets only


def isoformat(moment: datetime) -> str:
    """UTC time as ISO 8601 with milliseconds and a ``Z`` suffix."""
    text = moment.astimezone(UTC).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")
