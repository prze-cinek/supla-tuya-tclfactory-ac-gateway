"""Tests for supervisors, connection tracking and hang isolation (plan Step 9).

Scenarios S1, S7, S8, S15, S19 and S22 of ``functional-spec.md``, the limits
of abandoned threads with ``reset_device``, and an exception inside a
supervisor. Time is a ``FakeClock``; every transport is a ``ManualTransport``
with fake DPS.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

from core.conftest import FakeClock, ManualTransport, settle, tick, turn_on, wait_for
from gateway.profiles import ProfileLibrary
from gateway.registry import AllocationStatus, ChannelAllocation
from gateway.registry.config import DeviceConfig, SecretSource
from gateway.state.model import (
    CommandResultEvent,
    CommandStatus,
    ConnectionEvent,
    ConnectionState,
    ErrorKind,
    Event,
    JobKind,
    ResetRefusedError,
    StateUpdateEvent,
    UnknownDeviceError,
)
from gateway.state.statesync import DeviceSpec, StateSync, SyncSettings
from gateway.state.tracker import AUTH_HINT, HUNG_HINT, Backoff, ConnectionTracker
from gateway.state.watchdog import AbandonedThreads
from gateway.transport.base import (
    TransportAuthError,
    TransportError,
    TransportNotSentError,
    TransportTimeoutError,
)

PROFILE = ProfileLibrary().get("test-sim-ac")
NO_JITTER = Backoff(initial_s=1.0, max_s=300.0, jitter=0.0)


class FixedRandom:
    """A random source that always returns the middle of the range (no jitter)."""

    def __init__(self, fraction: float = 0.5) -> None:
        self.fraction = fraction

    def uniform(self, a: float, b: float) -> float:
        return a + (b - a) * self.fraction


@dataclass
class Gateway:
    clock: FakeClock
    sync: StateSync
    transports: dict[str, list[ManualTransport]]
    events: list[Event] = field(default_factory=list)
    collector: asyncio.Task[None] | None = None

    def transport(self, device_id: str) -> ManualTransport:
        return self.transports[device_id][-1]

    def connection_events(self, device_id: str) -> list[ConnectionState]:
        return [
            event.connection_state
            for event in self.events
            if isinstance(event, ConnectionEvent) and event.device_id == device_id
        ]

    async def stop(self) -> None:
        for transports in self.transports.values():
            for transport in transports:
                if transport.hold is not None:
                    transport.hold.set()
        await self.sync.stop()
        if self.collector is not None:
            await self.collector


def factory_for(
    clock: FakeClock,
    device_id: str,
    created: list[ManualTransport],
    prepare: Callable[[ManualTransport], None] | None,
) -> Callable[[], ManualTransport]:
    def create() -> ManualTransport:
        transport = ManualTransport(clock, name=device_id)
        if prepare is not None and not created:
            prepare(transport)
        created.append(transport)
        return transport

    return create


async def start_gateway(
    clock: FakeClock,
    names: list[str],
    settings: SyncSettings,
    prepare: dict[str, Callable[[ManualTransport], None]] | None = None,
    random_source: object | None = None,
) -> Gateway:
    transports: dict[str, list[ManualTransport]] = {name: [] for name in names}
    specs = []
    for index, name in enumerate(names):
        config = DeviceConfig(
            name, name, "test-sim-ac", f"192.0.2.{20 + index}", SecretSource("A", "B")
        )
        allocation = ChannelAllocation(
            name, index * 16, 16, AllocationStatus.ACTIVE, "t", subdevice_id=index + 1
        )
        hook = (prepare or {}).get(name)
        specs.append(
            DeviceSpec(
                config,
                allocation,
                PROFILE,
                factory_for(clock, name, transports[name], hook),
                ConnectionState.CONNECTING,
            )
        )
    source = random_source if random_source is not None else FixedRandom()
    sync = StateSync(specs, settings, clock, source)  # type: ignore[arg-type]
    gateway = Gateway(clock, sync, transports)
    subscription = sync.subscribe()

    async def collect() -> None:
        async for event in subscription:
            gateway.events.append(event)

    gateway.collector = asyncio.create_task(collect())
    sync.start()
    await settle()
    return gateway


def settings(**overrides: object) -> SyncSettings:
    values: dict[str, object] = {
        "poll_interval_s": 3600.0,
        "min_interval_ms": 0,
        "backoff": NO_JITTER,
    }
    values.update(overrides)
    return SyncSettings(**values)  # type: ignore[arg-type]


def fail_with(error: Exception) -> Callable[[ManualTransport], None]:
    def prepare(transport: ManualTransport) -> None:
        transport.failure = error

    return prepare


# --- ConnectionTracker (pure) ----------------------------------------------------------


def test_backoff_grows_with_jitter_up_to_the_maximum() -> None:
    tracker = ConnectionTracker("d", Backoff(1.0, 8.0, 0.2), random.Random(7), 0.0)  # noqa: S311
    delays = [tracker.failed(float(n), ErrorKind.NETWORK) for n in range(6)]
    bases = [1, 2, 4, 8, 8, 8]
    for delay, base in zip(delays, bases, strict=True):
        assert base * 0.8 <= delay <= base * 1.2
    assert len({round(delay, 6) for delay in delays}) == len(delays)  # jitter differs
    assert tracker.succeeded() is True
    assert (tracker.state, tracker.reconnect_attempt, tracker.next_retry_at) == (
        ConnectionState.ONLINE,
        0,
        None,
    )


def test_backoff_survives_weeks_without_the_device() -> None:
    # 2.0 ** 1024 raises OverflowError: at 300 s an attempt that is about 3.5 days.
    tracker = ConnectionTracker("d", NO_JITTER, FixedRandom(), 0.0)
    delays = [tracker.failed(float(n), ErrorKind.NETWORK) for n in range(5000)]
    assert set(delays[-4900:]) == {300.0}
    assert tracker.reconnect_attempt == 5000


def test_offline_after_30_s_without_three_failures() -> None:
    tracker = ConnectionTracker("d", NO_JITTER, FixedRandom(), 100.0)
    tracker.succeeded()
    tracker.failed(200.0, ErrorKind.TIMEOUT)
    assert (tracker.state,) == (ConnectionState.ONLINE,)  # after a drop it looks online
    assert tracker.offline_deadline() == 230.0
    assert tracker.check_time(229.0) is False
    assert tracker.check_time(230.0) is True
    assert tracker.state is ConnectionState.OFFLINE
    tracker.failed(240.0, ErrorKind.NETWORK)
    assert tracker.state is ConnectionState.OFFLINE  # stays offline, never connecting


def test_auth_error_has_a_hint_and_the_maximum_delay() -> None:
    tracker = ConnectionTracker("d", NO_JITTER, FixedRandom(), 0.0)
    assert tracker.failed(0.0, ErrorKind.AUTH) == 300.0
    assert (tracker.state, tracker.hint) == (ConnectionState.AUTH_ERROR, AUTH_HINT)
    assert tracker.failed(300.0, ErrorKind.NETWORK) == 300.0
    assert tracker.state is ConnectionState.AUTH_ERROR


def test_abandoned_thread_sets_never_go_below_zero() -> None:
    threads = AbandonedThreads()
    threads.add("a", 1)
    threads.add("a", 2)
    threads.add("b", 3)
    threads.add("b", None)
    assert (threads.device_count("a"), threads.gateway_count) == (2, 3)
    assert threads.release_device("a") == 2
    assert (threads.device_count("a"), threads.gateway_count) == (0, 3)
    threads.ended(1)
    threads.ended(1)
    threads.ended(3)
    assert (threads.device_count("b"), threads.gateway_count) == (0, 1)


# --- supervisors -------------------------------------------------------------------


async def test_s1_unresponsive_device_does_not_delay_the_others(clock: FakeClock) -> None:
    names = ["salon", "bedroom", "office"]
    gateway = await start_gateway(
        clock, names, settings(), {"salon": fail_with(TransportTimeoutError("no answer"))}
    )
    await wait_for(lambda: gateway.sync.connection_states()["bedroom"] == "online")
    await wait_for(lambda: gateway.sync.connection_states()["office"] == "online")
    for name in names[1:]:
        await turn_on(gateway.sync, gateway.transport(name), name)
    started = clock.monotonic()
    ids = [
        await gateway.sync.submit_command(name, {"target_temperature": 19})
        for name in ("bedroom", "office")
    ]
    await tick(clock, 0.3)
    await wait_for(lambda: all(gateway.sync.device_state(n).pending_state == {} for n in names[1:]))
    for name in ("bedroom", "office"):
        write = [moment for call, moment in gateway.transport(name).calls if call == "write_dps"]
        assert write and write[0] - started <= 1.0
    for command_id in ids:
        assert (await gateway.sync.wait_result(command_id)).status is CommandStatus.CONFIRMED
    await tick(clock, 1.0)
    await tick(clock, 2.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "offline")
    assert gateway.transport("salon").call_names().count("connect") == 3
    await gateway.stop()


async def test_s7_dropped_connection_backs_off_and_resyncs(clock: FakeClock) -> None:
    gateway = await start_gateway(clock, ["salon"], settings())
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    transport = gateway.transport("salon")
    transport.failure = TransportError("dropped")
    transport.echo = False
    command_id = await gateway.sync.submit_command("salon", {"power": True})
    await tick(clock, 0.3)  # the write fails: the device looks online while retrying
    await wait_for(lambda: transport.call_names().count("write_dps") == 1)
    await settle()
    assert gateway.sync.connection_states()["salon"] == "online"
    tracker = gateway.sync._devices["salon"].tracker
    assert tracker is not None
    retries: list[float] = []

    def connects_are(expected: int) -> Callable[[], bool]:
        return lambda: transport.call_names().count("connect") == expected

    for attempt, delay in enumerate((1.0, 2.0), start=2):
        retries.append(tracker.next_retry_at or 0.0)
        await tick(clock, delay)
        await wait_for(connects_are(attempt))
        await settle()
    assert gateway.sync.connection_states()["salon"] == "offline"
    assert (await gateway.sync.wait_result(command_id)).status is CommandStatus.DEVICE_OFFLINE
    revision = gateway.sync.device_state("salon").state_revision
    updates_before = sum(isinstance(event, StateUpdateEvent) for event in gateway.events)
    transport.failure = None
    await tick(clock, 4.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    await settle()
    assert gateway.sync.device_state("salon").state_revision == revision + 1
    assert (
        sum(isinstance(event, StateUpdateEvent) for event in gateway.events) == updates_before + 1
    )
    assert gateway.connection_events("salon") == [
        ConnectionState.ONLINE,
        ConnectionState.OFFLINE,
        ConnectionState.ONLINE,
    ]
    assert retries[1] > retries[0]
    await gateway.stop()


async def test_device_back_after_weeks_is_connected_again(clock: FakeClock) -> None:
    gateway = await start_gateway(
        clock, ["salon"], settings(), {"salon": fail_with(TransportTimeoutError("no answer"))}
    )
    transport = gateway.transport("salon")
    tracker = gateway.sync._devices["salon"].tracker
    assert tracker is not None
    tracker.reconnect_attempt = 1023  # what 3.5 days of attempts leave behind
    for _ in range(4):
        await tick(clock, 300.0)
    assert tracker.reconnect_attempt > 1024
    transport.failure = None
    await tick(clock, 300.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    await gateway.stop()


async def test_lost_connection_is_renewed_without_a_command(clock: FakeClock) -> None:
    gateway = await start_gateway(clock, ["salon"], settings())
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    transport = gateway.transport("salon")
    transport.drop()
    await tick(clock, 1.0)  # the first backoff, not the next periodic read
    await wait_for(lambda: transport.call_names().count("connect") == 2)
    await settle()
    assert transport.connected
    assert set(gateway.connection_events("salon")) == {ConnectionState.ONLINE}
    await gateway.stop()


async def test_connection_that_keeps_dropping_is_not_renewed_every_second(
    clock: FakeClock,
) -> None:
    gateway = await start_gateway(clock, ["salon"], settings(poll_interval_s=60.0))
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    transport = gateway.transport("salon")
    for _ in range(300):
        if transport.connected:
            transport.drop()
        await tick(clock, 1.0)
    assert 5 <= transport.call_names().count("connect") <= 15  # not 150
    if transport.connected:
        transport.drop()
    await settle()
    before = transport.call_names().count("connect")
    command_id = await gateway.sync.submit_command("salon", {"power": True})
    for _ in range(3):
        await tick(clock, 0.6)  # a command does not wait for the pause to end
    await wait_for(lambda: transport.call_names().count("connect") == before + 1)
    await settle()
    assert (await gateway.sync.wait_result(command_id)).status is CommandStatus.CONFIRMED
    await gateway.stop()


async def test_write_that_found_no_connection_is_sent_after_the_reconnect(
    clock: FakeClock,
) -> None:
    gateway = await start_gateway(clock, ["salon"], settings())
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    transport = gateway.transport("salon")
    transport.failure = TransportNotSentError("connection lost: disconnected")
    command_id = await gateway.sync.submit_command("salon", {"power": True})
    await tick(clock, 0.3)
    await wait_for(lambda: transport.call_names().count("write_dps") == 1)
    transport.failure = None
    await tick(clock, 1.0)
    await wait_for(lambda: transport.writes == [{"1": True}])
    await settle()
    assert (await gateway.sync.wait_result(command_id)).status is CommandStatus.CONFIRMED
    assert transport.dps["1"] is True
    await gateway.stop()


@pytest.mark.parametrize("error", [TransportTimeoutError("no answer"), TransportError("reset")])
async def test_write_that_may_have_arrived_is_never_repeated(
    clock: FakeClock, error: TransportError
) -> None:
    gateway = await start_gateway(clock, ["salon"], settings())
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    transport = gateway.transport("salon")
    transport.failure = error
    await gateway.sync.submit_command("salon", {"power": True})
    await tick(clock, 0.3)
    await wait_for(lambda: transport.call_names().count("write_dps") == 1)
    transport.failure = None
    for _ in range(12):
        await tick(clock, 1.0)
    assert transport.call_names().count("write_dps") == 1
    await gateway.stop()


async def test_unsent_write_is_not_sent_after_its_deadline(clock: FakeClock) -> None:
    gateway = await start_gateway(clock, ["salon"], settings(command_confirm_s=2.0))
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    transport = gateway.transport("salon")
    transport.failure = TransportNotSentError("connection lost: disconnected")
    command_id = await gateway.sync.submit_command("salon", {"power": True})
    await tick(clock, 0.3)
    await wait_for(lambda: transport.call_names().count("write_dps") == 1)
    await tick(clock, 1.0)
    await wait_for(lambda: transport.call_names().count("connect") == 2)
    await tick(clock, 1.5)  # past the deadline, before the third attempt
    transport.failure = None
    for _ in range(5):
        await tick(clock, 1.0)
    assert gateway.sync.connection_states()["salon"] == "online"
    assert (await gateway.sync.wait_result(command_id)).status is CommandStatus.TIMEOUT
    assert transport.writes == []
    await gateway.stop()


async def test_s8_auth_error_retries_every_max_s_with_a_hint(clock: FakeClock) -> None:
    gateway = await start_gateway(
        clock, ["salon"], settings(), {"salon": fail_with(TransportAuthError("refused"))}
    )
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "auth_error")
    state = gateway.sync.device_state("salon")
    assert state.hint == AUTH_HINT
    assert state.error_kind is ErrorKind.AUTH
    assert state.next_retry_at is not None
    transport = gateway.transport("salon")
    await tick(clock, 299.0)
    assert transport.call_names().count("connect") == 1
    await tick(clock, 1.0)
    await wait_for(lambda: transport.call_names().count("connect") == 2)
    times = [moment for call, moment in transport.calls if call == "connect"]
    assert times[1] - times[0] == pytest.approx(300.0)
    transport.failure = None
    await tick(clock, 300.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    assert gateway.sync.device_state("salon").hint is None
    await gateway.stop()


async def test_s15_rate_limit_and_periodic_read(clock: FakeClock) -> None:
    gateway = await start_gateway(
        clock, ["salon"], settings(min_interval_ms=500, poll_interval_s=60.0)
    )
    transport = gateway.transport("salon")
    for _ in range(4):
        await tick(clock, 0.5)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    for _ in range(3):
        await gateway.sync.submit_command("salon", {"target_temperature": 20})
        await tick(clock, 0.3)
        for _ in range(4):
            await tick(clock, 0.25)
        await gateway.sync.submit_command("salon", {"target_temperature": 21})
        await tick(clock, 0.3)
        for _ in range(4):
            await tick(clock, 0.25)
    for _ in range(130):
        await tick(clock, 1.0)
    network = [moment for call, moment in transport.calls]
    gaps = [later - earlier for earlier, later in itertools.pairwise(network)]
    assert min(gaps) >= 0.5 - 1e-9
    polls = [moment for call, moment in transport.calls if call == "read_status"][1:]
    assert len(polls) >= 2
    assert polls[-1] - polls[-2] == pytest.approx(60.0, abs=1.0)
    await gateway.stop()


async def test_s19_unreachable_from_start_goes_offline_and_stays(clock: FakeClock) -> None:
    gateway = await start_gateway(
        clock, ["salon"], settings(), {"salon": fail_with(TransportTimeoutError("no answer"))}
    )
    assert gateway.sync.connection_states()["salon"] == "connecting"
    await tick(clock, 1.0)
    assert gateway.sync.connection_states()["salon"] == "connecting"
    await tick(clock, 2.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "offline")
    state = gateway.sync.device_state("salon")
    assert state.next_retry_at is not None
    assert state.error_kind is ErrorKind.TIMEOUT
    for _ in range(3):
        await tick(clock, 8.0)
    assert gateway.transport("salon").call_names().count("connect") >= 4
    assert gateway.connection_events("salon") == [ConnectionState.OFFLINE]
    await gateway.stop()


async def test_s22_hung_call_gets_a_new_supervisor_and_others_go_on(clock: FakeClock) -> None:
    gateway = await start_gateway(clock, ["salon", "bedroom"], settings())
    await wait_for(lambda: set(gateway.sync.connection_states().values()) == {"online"})
    hung = gateway.transport("salon")
    hung.hold = threading.Event()
    await gateway.sync.submit_command("salon", {"power": True})
    await tick(clock, 0.3)
    await wait_for(lambda: hung.call_names().count("write_dps") == 1)
    for _ in range(10):
        await tick(clock, 1.0)
    await wait_for(lambda: gateway.sync.generation("salon") == 2)
    assert gateway.connection_events("salon")[:2] == [
        ConnectionState.ONLINE,
        ConnectionState.OFFLINE,
    ]
    assert gateway.sync.abandoned.device_count("salon") == 1
    assert hung.abandoned  # the watchdog path closes the hung instance (transport.abandon)
    assert not gateway.transport("bedroom").abandoned
    await tick(clock, 1.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    assert len(gateway.transports["salon"]) == 2
    assert not gateway.transports["salon"][1].abandoned
    started = clock.monotonic()
    command_id = await gateway.sync.submit_command("bedroom", {"power": True})
    await tick(clock, 0.3)
    await wait_for(
        lambda: (
            command_id
            in {e.result.command_id for e in gateway.events if isinstance(e, CommandResultEvent)}
        )
    )
    write = [moment for call, moment in gateway.transport("bedroom").calls if call == "write_dps"]
    assert write[0] - started <= 1.0
    assert hung.hold is not None
    hung.hold.set()
    await wait_for(lambda: gateway.sync.abandoned.gateway_count == 0)
    await gateway.stop()


async def test_three_abandoned_threads_block_until_reset_device(clock: FakeClock) -> None:
    gateway = await start_gateway(clock, ["salon"], settings())
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    holds = []

    def generation_is(expected: int) -> Callable[[], bool]:
        return lambda: gateway.sync.generation("salon") == expected

    for generation in (1, 2, 3):
        await wait_for(generation_is(generation))
        await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online", 5)
        hold = threading.Event()
        holds.append(hold)
        gateway.transport("salon").hold = hold
        supervisor = gateway.sync.supervisor("salon")
        assert supervisor is not None
        supervisor.read(JobKind.POLL)
        for _ in range(11):
            await tick(clock, 1.0)
        await tick(clock, 4.0)
    await wait_for(lambda: gateway.sync.abandoned.device_count("salon") == 3)
    assert gateway.sync.supervisor("salon") is None
    assert gateway.sync.device_state("salon").hint == HUNG_HINT
    result = await gateway.sync.reset_device("salon")
    assert (result.released_threads, result.gateway_abandoned_threads) == (3, 3)
    assert result.supervisor_generation == 4
    assert gateway.sync.connection_states()["salon"] in {"connecting", "online"}
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    for hold in holds:
        hold.set()
    await wait_for(lambda: gateway.sync.abandoned.gateway_count == 0)
    with pytest.raises(UnknownDeviceError):
        await gateway.sync.reset_device("attic")
    for ident in range(16):
        gateway.sync.abandoned.add("other", 10_000 + ident)
    with pytest.raises(ResetRefusedError):
        await gateway.sync.reset_device("salon")
    await gateway.stop()


async def test_exception_in_a_supervisor_is_logged_and_retried(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="gateway")
    gateway = await start_gateway(
        clock, ["salon", "bedroom"], settings(), {"salon": fail_with(RuntimeError("bug"))}
    )
    await wait_for(lambda: gateway.sync.connection_states()["bedroom"] == "online")
    await wait_for(lambda: gateway.transport("salon").call_names().count("connect") == 1)
    await settle()
    assert gateway.sync.device_state("salon").error_kind is ErrorKind.INTERNAL
    gateway.transport("salon").failure = None
    await tick(clock, 1.0)
    await wait_for(lambda: gateway.sync.connection_states()["salon"] == "online")
    assert "supervisor call failed unexpectedly device=salon error=RuntimeError" in caplog.text
    assert any(record.levelno == logging.ERROR for record in caplog.records)
    await gateway.stop()
