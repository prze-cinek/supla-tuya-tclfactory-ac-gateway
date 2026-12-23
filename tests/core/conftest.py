"""Fixtures of the U4 tests: a manual clock and simulated devices (NFR4.4).

``FakeClock`` implements the ``gateway.clock.Clock`` protocol. Time moves
only when a test calls ``advance``; sleepers whose deadline has passed wake
up in deadline order. No test here needs a device, the network or a real
secret: every key and device id is a fake test value.
"""

from __future__ import annotations

import asyncio
import gc
import heapq
import itertools
import logging
import os
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from gateway.transport.base import DiscoveredDevice, HealthResult
from gateway.transport.fake import FakeDevice, FakeTuyaTransport

FAKE_EPOCH = datetime(2026, 12, 11, 9, 0, 0, tzinfo=UTC)


# Longest single step of the event loop in the "never blocks" tests. A shared
# GitHub runner can pause the whole process or start a child process slowly
# (56 and 168 ms were seen): there the limit is higher and a scenario fails
# only when every attempt has a slow step, as code that really blocks does.
_ON_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"
SLOW_CALLBACK_S = 0.15 if _ON_GITHUB else 0.05
LOOP_ATTEMPTS = 3 if _ON_GITHUB else 1


async def slow_steps(
    scenario: Callable[[int], Awaitable[None]],
    caplog: pytest.LogCaptureFixture,
    attempts: int = LOOP_ATTEMPTS,
) -> list[str]:
    """Run ``scenario(attempt)`` until one attempt has no slow step; the last slow steps."""
    loop = asyncio.get_running_loop()

    def seen() -> list[str]:
        messages = [r.getMessage() for r in caplog.records if r.name == "asyncio"]
        return [message for message in messages if "took" in message]

    caplog.set_level(logging.WARNING, logger="asyncio")
    slow: list[str] = []
    for attempt in range(attempts):
        # Garbage left by the earlier tests of a full run is collected first, so a
        # collection pause of that garbage is not counted against the gateway; the
        # new step keeps it out of the last measured step of the attempt before.
        await asyncio.sleep(0)
        gc.collect()
        caplog.clear()
        loop.set_debug(True)
        loop.slow_callback_duration = SLOW_CALLBACK_S
        try:
            # A step is measured and logged only as a whole: start and end with a new one.
            await asyncio.sleep(0)
            await scenario(attempt)
            await asyncio.sleep(0)
            slow = seen()
            # the probe proves that the check sees a slow callback
            loop.call_soon(time.sleep, SLOW_CALLBACK_S + 0.01)
            await asyncio.sleep(SLOW_CALLBACK_S + 0.05)
            assert len(seen()) > len(slow)
        finally:
            loop.set_debug(False)
        if not slow:
            break
    return slow


@dataclass(order=True)
class _Sleeper:
    deadline: float
    sequence: int
    future: asyncio.Future[None] = field(compare=False)


class FakeClock:
    """Monotonic and wall time that move only through ``advance``."""

    def __init__(self, start: float = 1000.0, wall: datetime = FAKE_EPOCH) -> None:
        self._monotonic = start
        self._start = start
        self._wall = wall
        self._sleepers: list[_Sleeper] = []
        self._sequence = itertools.count()

    def monotonic(self) -> float:
        return self._monotonic

    def now(self) -> datetime:
        return self._wall + timedelta(seconds=self._monotonic - self._start)

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(
            self._sleepers, _Sleeper(self._monotonic + seconds, next(self._sequence), future)
        )
        await future

    def advance(self, seconds: float) -> None:
        """Move time forward and wake every sleeper whose deadline has passed."""
        if seconds < 0:
            raise ValueError("time cannot go back")
        self._monotonic += seconds
        while self._sleepers and self._sleepers[0].deadline <= self._monotonic:
            sleeper = heapq.heappop(self._sleepers)
            if not sleeper.future.done():
                sleeper.future.set_result(None)

    @property
    def sleepers(self) -> int:
        return sum(1 for sleeper in self._sleepers if not sleeper.future.done())


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


FakeDeviceFactory = Callable[..., FakeTuyaTransport]


@pytest.fixture
def fake_transport() -> FakeDeviceFactory:
    """Create a ``FakeTuyaTransport`` for a test device id (no real device data)."""

    def create(device_id: str = "test-device", confirm_delay: float = 0.01) -> FakeTuyaTransport:
        return FakeTuyaTransport(FakeDevice(device_id=device_id, confirm_delay=confirm_delay))

    return create


# --- a transport the test drives call by call ------------------------------------------


class ManualTransport:
    """C1 transport whose answers the test sets; it records every call with the fake time.

    - ``echo``: a write changes the DPS and reports them through ``on_change``
      at once (a device that confirms quickly);
    - ``apply_silently``: a write changes the DPS without a report, so only a
      read shows it;
    - ``failure``: an exception every network call raises;
    - ``hold``: a call blocks until the event is set (a hung transport).
    """

    def __init__(
        self, clock: FakeClock, dps: Mapping[str, Any] | None = None, name: str = "test-device"
    ) -> None:
        self.clock = clock
        self.name = name
        self.dps: dict[str, Any] = dict(dps if dps is not None else {"1": False, "2": 24, "3": 25})
        self.echo = True
        self.apply_silently = False
        self.failure: Exception | None = None
        self.hold: threading.Event | None = None
        self.calls: list[tuple[str, float]] = []
        self.writes: list[dict[str, Any]] = []
        self.on_change: Callable[[dict[str, Any]], None] | None = None
        self.on_lost: Callable[[], None] | None = None
        self.connected = False
        self.abandoned = False
        self._lock = threading.Lock()

    def _enter(self, name: str) -> None:
        with self._lock:
            self.calls.append((name, self.clock.monotonic()))
        hold = self.hold
        if hold is not None:
            hold.wait(10)
        if self.failure is not None:
            raise self.failure

    def call_names(self) -> list[str]:
        with self._lock:
            return [name for name, _ in self.calls]

    def connect(self) -> None:
        self._enter("connect")
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False
        self.on_change = None

    def read_status(self) -> dict[str, Any]:
        self._enter("read_status")
        return dict(self.dps)

    def write_dp(self, dp_id: str, value: Any) -> None:
        self.write_dps({dp_id: value})

    def write_dps(self, values: dict[str, Any]) -> None:
        self._enter("write_dps")
        self.writes.append(dict(values))
        if self.echo or self.apply_silently:
            self.dps.update(values)
        if self.echo:
            self.push(values)

    def push(self, values: Mapping[str, Any], *, update: bool = True) -> None:
        """Report DPS as the device's monitoring thread would."""
        if update:
            self.dps.update(values)
        callback = self.on_change
        if callback is not None:
            callback(dict(values))

    def discover(self, timeout_s: float) -> list[DiscoveredDevice]:
        return []

    def reconnect(self) -> None:
        self.disconnect()
        self.connect()

    def health_check(self) -> HealthResult:
        return HealthResult(self.connected, 1.0, "3.3", None)

    def start_monitoring(
        self,
        on_change: Callable[[dict[str, Any]], None],
        on_lost: Callable[[], None] | None = None,
    ) -> None:
        self.on_change = on_change
        self.on_lost = on_lost

    def drop(self) -> None:
        """The connection goes away by itself, as the monitoring thread reports it."""
        self.connected = False
        if self.on_lost is not None:
            self.on_lost()

    def stop_monitoring(self) -> None:
        self.on_change = None

    def abandon(self) -> None:
        self.abandoned = True
        self.on_change = None
        self.connected = False


async def settle(rounds: int = 4) -> None:
    """Let the loop run tasks and the results posted by supervisor threads."""
    for _ in range(rounds):
        await asyncio.sleep(0.005)


async def tick(clock: FakeClock, seconds: float) -> None:
    """Settle, move the fake time, settle again."""
    await settle()
    clock.advance(seconds)
    await settle()


async def wait_for(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    """Wait in real time until ``predicate`` holds (thread work is real time)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.005)


async def quiet(core: Any) -> None:
    """Every device is online and the files saved after that are written.

    The save of the DP baseline ends with a ``DeviceUpdated`` event; on a slow
    disk it came in the middle of a test that counted the events.
    """
    await wait_for(lambda: set(core.connection_states().values()) == {"online"})
    await wait_for(lambda: not core._background)


async def turn_on(sync: Any, transport: ManualTransport, device_id: str = "salon") -> None:
    """The unit reports that it is on (from the remote): its settings are written, not held."""
    transport.dps["1"] = True
    transport.push({"1": True})
    await wait_for(lambda: sync.device_state(device_id).confirmed_state.get("power") is True)
