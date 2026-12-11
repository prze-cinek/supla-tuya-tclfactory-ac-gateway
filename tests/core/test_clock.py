"""Tests for the injectable clock (plan Step 2, NFR4.4)."""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime

import pytest

from core.conftest import FakeClock
from gateway.clock import Clock, SystemClock, isoformat, system_random


async def test_system_clock_moves_forward_and_sleeps() -> None:
    clock: Clock = SystemClock()
    before = clock.monotonic()
    await clock.sleep(0.01)
    assert clock.monotonic() > before
    assert clock.now().tzinfo is UTC


async def test_fake_clock_wakes_sleepers_in_deadline_order(clock: FakeClock) -> None:
    woken: list[str] = []

    async def sleeper(name: str, seconds: float) -> None:
        await clock.sleep(seconds)
        woken.append(name)

    tasks = [asyncio.create_task(sleeper("late", 2)), asyncio.create_task(sleeper("early", 1))]
    await asyncio.sleep(0)
    clock.advance(0.5)
    await asyncio.sleep(0)
    assert woken == []
    clock.advance(1.0)
    await asyncio.sleep(0)
    assert woken == ["early"]
    clock.advance(1.0)
    await asyncio.gather(*tasks)
    assert woken == ["early", "late"]
    assert clock.sleepers == 0


def test_fake_clock_rejects_going_back_and_keeps_wall_time_in_step(clock: FakeClock) -> None:
    start = clock.now()
    clock.advance(90)
    assert (clock.now() - start).total_seconds() == 90
    with pytest.raises(ValueError, match="cannot go back"):
        clock.advance(-1)


def test_isoformat_and_random_source() -> None:
    moment = datetime(2026, 12, 11, 9, 0, 0, 123000, tzinfo=UTC)
    assert isoformat(moment) == "2026-12-11T09:00:00.123Z"
    seeded = random.Random(7)  # noqa: S311 - test of jitter source only
    assert 0 <= seeded.uniform(0, 1) <= 1
    assert -1 <= system_random().uniform(-1, 1) <= 1
