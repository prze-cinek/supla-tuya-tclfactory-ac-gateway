"""Tests for StateSync: commands, batches, confirmation and events (plan Step 8).

Scenarios S3, S3a, S4, S5, S6, S9, S17 and S18 of ``functional-spec.md``.
Time is a ``FakeClock``; transport calls run on the real supervisor threads
against a ``ManualTransport`` with fake DPS only.
"""

from __future__ import annotations

import asyncio
import random
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from core.conftest import FakeClock, ManualTransport, settle, tick, turn_on, wait_for
from gateway.profiles import ProfileLibrary
from gateway.registry import AllocationStatus, ChannelAllocation
from gateway.registry.config import DeviceConfig, SecretSource
from gateway.state.batches import BatchBook
from gateway.state.model import (
    BatchStatus,
    Command,
    CommandResultEvent,
    CommandSource,
    CommandStatus,
    ConnectionState,
    DeviceOfflineError,
    Event,
    JobKind,
    OutOfRangeError,
    ResultTimeoutError,
    SnapshotEvent,
    StateUpdateEvent,
    SubscriptionOverflowError,
    UnconfirmedFunctionError,
    UnknownCommandError,
    UnknownDeviceError,
    flatten_changes,
    nest_state,
)
from gateway.state.statesync import DeviceSpec, StateSync, SyncSettings

PROFILE = ProfileLibrary().get("test-sim-ac")
FAST = SyncSettings(command_confirm_s=10.0, poll_interval_s=3600.0, min_interval_ms=0)


def device_spec(
    device_id: str,
    transport: ManualTransport | None,
    index: int = 0,
    state: ConnectionState = ConnectionState.CONNECTING,
) -> DeviceSpec:
    config = DeviceConfig(
        device_id, device_id.title(), "test-sim-ac", f"192.0.2.{10 + index}", SecretSource("A", "B")
    )
    allocation = ChannelAllocation(
        device_id, index * 16, 16, AllocationStatus.ACTIVE, "t", subdevice_id=index + 1
    )
    factory = (lambda: transport) if transport is not None else None
    return DeviceSpec(config, allocation, PROFILE, factory, state)


@dataclass
class Harness:
    clock: FakeClock
    sync: StateSync
    transports: dict[str, ManualTransport]
    events: list[Event] = field(default_factory=list)
    collector: asyncio.Task[None] | None = None

    async def submit(self, device_id: str, changes: dict[str, Any], **kwargs: Any) -> str:
        command_id = await self.sync.submit_command(device_id, changes, **kwargs)
        await settle(1)
        return command_id

    def results(self) -> dict[str, CommandStatus]:
        return {
            event.result.command_id: event.result.status
            for event in self.events
            if isinstance(event, CommandResultEvent)
        }

    def updates(self, device_id: str) -> list[StateUpdateEvent]:
        return [
            event
            for event in self.events
            if isinstance(event, StateUpdateEvent) and event.device_id == device_id
        ]


async def start_harness(
    clock: FakeClock, names: list[str], settings: SyncSettings = FAST
) -> Harness:
    transports = {name: ManualTransport(clock, name=name) for name in names}
    specs = [device_spec(name, transports[name], index) for index, name in enumerate(names)]
    sync = StateSync(specs, settings, clock, random.Random(1))  # noqa: S311 - jitter only
    harness = Harness(clock, sync, transports)
    subscription = sync.subscribe()

    async def collect() -> None:
        async for event in subscription:
            harness.events.append(event)

    harness.collector = asyncio.create_task(collect())
    sync.start()
    await wait_for(lambda: all(state == "online" for state in sync.connection_states().values()))
    await settle()
    return harness


@pytest.fixture
async def one(clock: FakeClock) -> AsyncIterator[Harness]:
    harness = await start_harness(clock, ["salon"])
    yield harness
    await harness.sync.stop()
    if harness.collector is not None:
        await harness.collector


async def test_start_publishes_snapshot_then_full_sync(one: Harness) -> None:
    assert isinstance(one.events[0], SnapshotEvent)
    view = one.sync.snapshot()[0]
    assert (view.channel_first, view.subdevice_id) == (0, 1)
    assert view.state == {"power": False, "target_temperature": 24, "current_temperature": 25}
    assert one.updates("salon")[-1].state_revision == 1
    state = one.sync.device_state("salon")
    assert state.protocol_version == "3.3"
    assert state.last_read_at is not None


async def test_s3_five_commands_in_the_quiet_window_give_one_write(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    ids = []
    for step, value in enumerate([22, 23, 24, 25, 26]):
        if step:
            await tick(one.clock, 0.15)
        ids.append(await one.submit("salon", {"target_temperature": value}))
    assert one.transports["salon"].writes == []
    await tick(one.clock, 0.3)
    await wait_for(lambda: ids[-1] in one.results())
    assert one.transports["salon"].writes == [{"2": 26}]
    statuses = one.results()
    assert [statuses[item] for item in ids] == [CommandStatus.SUPERSEDED] * 4 + [
        CommandStatus.CONFIRMED
    ]
    first = await one.sync.wait_result(ids[0])
    assert first.superseded_by == ids[1]
    last = await one.sync.wait_result(ids[-1])
    assert last.state is not None and last.state["target_temperature"] == 26


async def test_s3a_batch_closes_after_one_second_and_the_next_supersedes(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    ids = []
    for step, value in enumerate([17, 18, 19, 20, 21]):
        if step:
            await tick(one.clock, 0.24)
        ids.append(await one.submit("salon", {"target_temperature": value}))
    await tick(one.clock, 0.05)  # t = 1.01: the first batch closed at its 1 s limit
    await wait_for(lambda: transport.writes == [{"2": 21}])
    await tick(one.clock, 0.19)  # t = 1.20
    transport.echo = True
    ids.append(await one.submit("salon", {"target_temperature": 22}))
    await tick(one.clock, 0.3)
    await wait_for(lambda: ids[-1] in one.results())
    assert transport.writes == [{"2": 21}, {"2": 22}]
    statuses = one.results()
    assert [statuses[item] for item in ids] == [CommandStatus.SUPERSEDED] * 5 + [
        CommandStatus.CONFIRMED
    ]
    assert (await one.sync.wait_result(ids[4])).superseded_by == ids[5]


async def test_s4_external_value_during_confirmation_supersedes(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    command_id = await one.submit("salon", {"target_temperature": 22})
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"2": 22}])
    transport.push({"2": 27})
    await wait_for(lambda: command_id in one.results())
    result = await one.sync.wait_result(command_id)
    assert result.status is CommandStatus.SUPERSEDED
    assert result.superseded_by is None
    assert one.sync.device_state("salon").confirmed_state["target_temperature"] == 27
    assert one.sync.device_state("salon").pending_state == {}


async def test_s5_external_change_publishes_without_writing(one: Harness) -> None:
    transport = one.transports["salon"]
    before = len(one.updates("salon"))
    transport.push({"1": True})
    await wait_for(lambda: len(one.updates("salon")) == before + 1)
    update = one.updates("salon")[-1]
    assert update.state["power"] is True
    assert transport.writes == []
    assert one.sync.device_state("salon").desired_state == {}
    transport.push({"1": True})  # the same value again: nothing to publish (BR4.7)
    await settle()
    assert len(one.updates("salon")) == before + 1


async def test_s6_partial_read_keeps_the_other_fields(one: Harness) -> None:
    one.transports["salon"].push({"1": True})
    await wait_for(lambda: one.sync.device_state("salon").confirmed_state["power"] is True)
    state = one.sync.device_state("salon").confirmed_state
    assert state == {"power": True, "target_temperature": 24, "current_temperature": 25}
    raw = one.sync.raw_snapshot("salon")
    assert raw is not None and raw.dps["3"] == 25


async def test_s9_unconfirmed_function_is_rejected_and_confirmed_one_is_sent(
    one: Harness,
) -> None:
    with pytest.raises(UnconfirmedFunctionError) as error:
        await one.sync.submit_command("salon", {"mode": "heat"}, command_id="m1")
    assert error.value.command_id == "m1"
    rejected = await one.sync.wait_result("m1")
    assert rejected.status is CommandStatus.REJECTED_UNCONFIRMED_FUNCTION
    command_id = await one.submit("salon", {"power": True}, source="panel")
    await tick(one.clock, 0.3)
    await wait_for(lambda: command_id in one.results())
    assert one.transports["salon"].writes == [{"1": True}]
    assert (await one.sync.wait_result(command_id)).status is CommandStatus.CONFIRMED


async def test_validation_order_and_errors(one: Harness) -> None:
    with pytest.raises(UnknownDeviceError):
        await one.sync.submit_command("attic", {"power": True})
    with pytest.raises(OutOfRangeError, match="not a function"):
        await one.sync.submit_command("salon", {"swing": "on", "mode": "heat"})
    with pytest.raises(OutOfRangeError, match="minimum, maximum"):
        await one.sync.submit_command("salon", {"target_temperature": 40})
    with pytest.raises(OutOfRangeError, match="minimum, maximum"):
        await one.sync.submit_command("salon", {"target_temperature": 22.5})
    with pytest.raises(OutOfRangeError, match="no changes"):
        await one.sync.submit_command("salon", {})
    with pytest.raises(UnknownCommandError):
        await one.sync.wait_result("never-sent")
    assert one.transports["salon"].writes == []


async def test_s17_return_to_the_confirmed_value_is_sent(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    transport.dps["2"] = 22
    transport.push({"2": 22})
    await settle()
    first = await one.submit("salon", {"target_temperature": 23})
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"2": 23}])
    assert one.sync.device_state("salon").pending_state == {"target_temperature": 23}
    started = one.clock.monotonic()
    second = await one.submit("salon", {"target_temperature": 22})
    await tick(one.clock, 0.3)
    await wait_for(lambda: len(transport.writes) == 2)
    write_time = [moment for name, moment in transport.calls if name == "write_dps"][-1]
    assert write_time - started <= 1.0
    assert transport.writes[-1] == {"2": 22}
    assert one.results()[first] is CommandStatus.SUPERSEDED
    transport.dps["2"] = 22
    await tick(one.clock, 1.0)  # confirming read
    await wait_for(lambda: second in one.results())
    assert one.results()[second] is CommandStatus.CONFIRMED


async def test_s18_old_value_on_first_read_then_new_value_confirms(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    command_id = await one.submit("salon", {"target_temperature": 20})
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"2": 20}])
    await tick(one.clock, 1.0)  # first confirming read: still 24 (value before the write)
    await wait_for(lambda: transport.call_names().count("read_status") == 2)
    await settle()
    assert command_id not in one.results()
    transport.dps["2"] = 20
    await tick(one.clock, 2.0)  # second confirming read
    await wait_for(lambda: command_id in one.results())
    assert one.results()[command_id] is CommandStatus.CONFIRMED


async def test_duplicate_command_id_returns_the_original_result(one: Harness) -> None:
    command_id = await one.submit("salon", {"power": True}, command_id="c-1")
    again = await one.submit("salon", {"power": False}, command_id="c-1")
    assert again == command_id
    await tick(one.clock, 0.3)
    await wait_for(lambda: command_id in one.results())
    assert (await one.sync.wait_result("c-1")).status is CommandStatus.DUPLICATE
    assert (await one.sync.wait_result("c-1")).status is CommandStatus.CONFIRMED
    assert one.transports["salon"].writes == [{"1": True}]


async def test_timeout_without_confirmation_and_wait_result_timeout(one: Harness) -> None:
    transport = one.transports["salon"]
    transport.echo = False
    command_id = await one.submit("salon", {"power": True})
    waiter = asyncio.create_task(one.sync.wait_result(command_id, timeout_s=0.5))
    await tick(one.clock, 0.6)
    with pytest.raises(ResultTimeoutError):
        await waiter
    for _ in range(10):
        await tick(one.clock, 1.0)
    await wait_for(lambda: command_id in one.results())
    result = await one.sync.wait_result(command_id)
    assert result.status is CommandStatus.TIMEOUT
    assert one.sync.device_state("salon").pending_state == {}
    assert result.state is not None and result.state["power"] is False


async def test_subscriber_overflow_disconnects_only_that_subscriber(clock: FakeClock) -> None:
    settings = SyncSettings(poll_interval_s=3600.0, min_interval_ms=0, subscriber_capacity=3)
    harness = await start_harness(clock, ["salon"], settings)
    slow = harness.sync.subscribe()
    for value in range(5):
        harness.transports["salon"].push({"2": 16 + value})
        await settle(2)  # the collecting subscriber keeps up, the slow one does not
    await wait_for(
        lambda: harness.sync.device_state("salon").confirmed_state["target_temperature"] == 20
    )
    with pytest.raises(SubscriptionOverflowError):
        async for _ in slow:
            pass
    fresh = harness.sync.subscribe()
    assert isinstance(await fresh.__anext__(), SnapshotEvent)
    assert len(harness.updates("salon")) >= 5  # the fast subscriber still gets everything
    await harness.sync.stop()
    with pytest.raises(StopAsyncIteration):
        await fresh.__anext__()


async def test_two_devices_with_one_profile_have_separate_state(clock: FakeClock) -> None:
    harness = await start_harness(clock, ["salon", "bedroom"])
    await turn_on(harness.sync, harness.transports["salon"])
    command_id = await harness.submit("salon", {"target_temperature": 18})
    await tick(clock, 0.3)
    await wait_for(lambda: command_id in harness.results())
    assert harness.sync.device_state("salon").confirmed_state["target_temperature"] == 18
    assert harness.sync.device_state("bedroom").confirmed_state["target_temperature"] == 24
    assert harness.transports["bedroom"].writes == []
    assert [view.subdevice_id for view in harness.sync.snapshot()] == [1, 2]
    await harness.sync.stop()


async def test_offline_device_refuses_commands(clock: FakeClock) -> None:
    sync = StateSync(
        [device_spec("attic", None, state=ConnectionState.DISABLED)],
        FAST,
        clock,
        random.Random(1),  # noqa: S311 - jitter only
    )
    sync.start()
    with pytest.raises(DeviceOfflineError):
        await sync.submit_command("attic", {"power": True}, command_id="x")
    assert (await sync.wait_result("x")).status is CommandStatus.DEVICE_OFFLINE
    assert sync.snapshot()[0].connection_state is ConnectionState.DISABLED
    await sync.stop()


def test_batch_book_joins_a_confirming_field_with_the_same_value() -> None:
    book = BatchBook("salon")

    def command(command_id: str, changes: dict[str, Any]) -> Command:
        return Command(command_id, "salon", CommandSource.SUPLA, changes, "t", 0.0)

    first = command("a", {"target_temperature": 23})
    book.add(first, 0.0)
    plan = book.close({"target_temperature": 22})
    assert plan is not None and plan.to_write == {"target_temperature": 23}
    assert plan.batch.status is BatchStatus.WRITING
    second = command("b", {"target_temperature": 23})
    book.add(second, 1.0)
    joined = book.close({"target_temperature": 22})
    assert joined is not None and joined.to_write == {}
    outcomes = book.on_reading({"target_temperature": 23})
    assert {item.command.command_id for item in outcomes} == {"a", "b"}
    assert first.status is second.status is CommandStatus.CONFIRMED
    assert not book.busy()


def test_flat_and_nested_state() -> None:
    flat = flatten_changes({"power": True, "features": {"turbo": True}})
    assert flat == {"power": True, "features.turbo": True}
    assert nest_state(flat) == {"power": True, "features": {"turbo": True}}


# --- audit B2: a queued write never goes out after its commands ended ------------------


async def _slow_poll_then_failed_reconnect(harness: Harness, command_id: str) -> None:
    """A poll hangs 5 s and fails, the first reconnect hangs 5 s: the command times out
    while its write still waits in the queue and the device stays ``online`` (grace)."""
    clock = harness.clock
    transport = harness.transports["salon"]
    gate1, gate2 = threading.Event(), threading.Event()
    transport.hold = gate1
    supervisor = harness.sync.supervisor("salon")
    assert supervisor is not None
    supervisor.read(JobKind.POLL)
    await settle()
    await harness.submit("salon", {"target_temperature": 22}, command_id=command_id)
    await tick(clock, 0.3)  # the batch closes, its WRITE waits behind the poll
    await tick(clock, 4.7)
    transport.failure = TimeoutError("poll timed out")
    transport.hold = gate2
    gate1.set()
    await settle(10)
    await tick(clock, 1.5)
    await wait_for(lambda: transport.call_names().count("connect") >= 2)
    await tick(clock, 5.0)  # past the 10 s deadline of the command
    await wait_for(lambda: command_id in harness.results())
    gate2.set()
    await settle(10)
    transport.hold = None
    transport.failure = None


async def test_stale_write_is_dropped_after_its_command_timed_out(one: Harness) -> None:
    await turn_on(one.sync, one.transports["salon"])
    transport = one.transports["salon"]
    transport.echo = False
    await _slow_poll_then_failed_reconnect(one, "late-1")
    assert one.results()["late-1"] is CommandStatus.TIMEOUT
    assert one.sync.device_state("salon").connection_state is ConnectionState.ONLINE
    for _ in range(6):
        await tick(one.clock, 1.0)
    await wait_for(lambda: transport.call_names().count("connect") >= 3)
    await settle(10)
    assert transport.writes == []  # the change reported as timeout never reaches the device


async def test_write_of_a_batch_with_a_live_command_is_kept(clock: FakeClock) -> None:
    """The first command of a batch times out first; the later one still wants the write."""
    settings = SyncSettings(poll_interval_s=3600.0, min_interval_ms=0, transport_call_s=30.0)
    one = await start_harness(clock, ["salon"], settings)
    transport = one.transports["salon"]
    transport.echo = False
    await turn_on(one.sync, transport)
    gate = threading.Event()
    transport.hold = gate
    supervisor = one.sync.supervisor("salon")
    assert supervisor is not None
    supervisor.read(JobKind.POLL)
    await settle()
    first = await one.submit("salon", {"target_temperature": 21})
    await tick(one.clock, 0.25)
    second = await one.submit("salon", {"power": False})
    await tick(one.clock, 0.3)  # one batch with both commands, its WRITE queued
    await tick(one.clock, 9.6)  # first command: 10.15 s old, second: 9.9 s old
    await wait_for(lambda: first in one.results())
    assert one.results()[first] is CommandStatus.TIMEOUT
    assert second not in one.results()
    transport.hold = None
    gate.set()
    await wait_for(lambda: transport.writes == [{"2": 21, "1": False}])
    await one.sync.stop()
    if one.collector is not None:
        await one.collector
