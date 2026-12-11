"""Tests for StateSync: confirmation, timeout, validation and loop latency (plan Step 18)."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace

import pytest

from gateway.profiles import ProfileLibrary
from gateway.registry import AllocationStatus, ChannelAllocation
from gateway.registry.config import DeviceConfig, SecretSource
from gateway.state import (
    CommandStatus,
    ConnectionState,
    ManagedDevice,
    StateSync,
    StateUpdate,
    UnknownDeviceError,
)
from gateway.transport.base import Dps, TransportError
from gateway.transport.fake import FailureMode, FakeDevice, FakeTuyaTransport

CONFIRM_S = 0.5


@dataclass
class Harness:
    sync: StateSync
    transport: FakeTuyaTransport
    updates: list[StateUpdate]

    async def wait_for(self, predicate: Callable[[], bool], timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                raise AssertionError("condition not reached")
            await asyncio.sleep(0.01)


def managed(
    device_id: str,
    transport: FakeTuyaTransport | None,
    first: int = 0,
    initial: ConnectionState = ConnectionState.CONNECTING,
) -> ManagedDevice:
    return ManagedDevice(
        config=DeviceConfig(
            device_id, device_id.title(), "test-sim-ac", "192.0.2.10", SecretSource("A", "B")
        ),
        allocation=ChannelAllocation(device_id, first, 16, AllocationStatus.ACTIVE, "t"),
        profile=ProfileLibrary().get("test-sim-ac"),
        transport=transport,
        initial_state=initial,
        subdevice_id=first // 16 + 1,
    )


@contextlib.asynccontextmanager
async def start(
    *extra: ManagedDevice, delay: float = 0.05, backoff: tuple[float, float] = (0.05, 0.1)
) -> AsyncIterator[Harness]:
    transport = FakeTuyaTransport(FakeDevice("test-sim", confirm_delay=delay))
    sync = StateSync([managed("test-sim", transport), *extra], CONFIRM_S, backoff=backoff)
    updates: list[StateUpdate] = []
    sync.subscribe(updates.append)
    sync.start()
    harness = Harness(sync, transport, updates)
    await harness.wait_for(lambda: sync.connection_states()["test-sim"] == "online")
    yield harness
    await sync.stop()


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    async with start() as item:
        yield item


async def test_first_read_gives_revision_1_and_snapshot(harness: Harness) -> None:
    entry = harness.sync.snapshot()[0]
    assert entry["device_id"] == "test-sim"
    assert entry["channel_range"] == {"first": 0, "size": 16}
    assert entry["subdevice_id"] == 1
    assert entry["state"] == {
        "power": False,
        "target_temperature": 24,
        "current_temperature": 25,
        "mode": "cool",
    }
    assert entry["state_revision"] == 1
    assert entry["connection_state"] == "online"
    assert entry["capabilities"]["mode"]["access"] == "read_only"


async def test_command_is_written_within_1s_and_confirmed(harness: Harness) -> None:
    started = time.monotonic()
    result = await harness.sync.submit_command(
        "c1", "test-sim", {"power": True, "target_temperature": 21}
    )
    write = harness.transport.recorded_writes()[0]
    assert write.monotonic - started < 1.0
    assert write.values == {"1": True, "2": 21}
    assert result.status is CommandStatus.CONFIRMED
    assert result.state == {
        "power": True,
        "target_temperature": 21,
        "current_temperature": 25,
        "mode": "cool",
    }
    last = harness.updates[-1]
    assert last.state_revision == 2
    assert last.state["target_temperature"] == 21


async def test_dropped_write_times_out_and_keeps_confirmed_state(harness: Harness) -> None:
    harness.transport.set_failure_mode(FailureMode.DROP_WRITES)
    started = time.monotonic()
    result = await harness.sync.submit_command("c2", "test-sim", {"target_temperature": 18})
    elapsed = time.monotonic() - started
    assert result.status is CommandStatus.TIMEOUT
    assert CONFIRM_S - 0.1 <= elapsed <= CONFIRM_S + 0.5
    assert result.state is not None
    assert result.state["target_temperature"] == 24


async def test_mode_without_evidence_is_rejected_and_not_written(harness: Harness) -> None:
    result = await harness.sync.submit_command("c3", "test-sim", {"mode": "heat"})
    assert result.status is CommandStatus.REJECTED_UNCONFIRMED_FUNCTION
    assert harness.transport.recorded_writes() == []


async def test_current_temperature_is_read_only_and_follows_the_device(harness: Harness) -> None:
    result = await harness.sync.submit_command("c3t", "test-sim", {"current_temperature": 20})
    assert result.status is CommandStatus.REJECTED_UNCONFIRMED_FUNCTION
    assert harness.transport.recorded_writes() == []
    harness.transport.inject_external_change({"3": 19})
    await harness.wait_for(lambda: harness.updates[-1].state.get("current_temperature") == 19)
    assert harness.sync.snapshot()[0]["state"]["current_temperature"] == 19


async def test_current_temperature_change_does_not_supersede_a_command() -> None:
    async with start(delay=0.3) as harness:
        pending = asyncio.ensure_future(
            harness.sync.submit_command("c3s", "test-sim", {"target_temperature": 20})
        )
        await harness.wait_for(lambda: bool(harness.transport.recorded_writes()))
        harness.transport.inject_external_change({"3": 27})
        assert (await pending).status is CommandStatus.CONFIRMED


async def test_snapshot_carries_the_given_subdevice_ids() -> None:
    # Devices that are disabled or have a configuration error keep their number.
    disabled = managed("off", None, first=16, initial=ConnectionState.DISABLED)
    broken = managed("broken", None, first=32, initial=ConnectionState.CONFIG_ERROR)
    async with start(disabled, broken) as harness:
        numbers = {item["device_id"]: item["subdevice_id"] for item in harness.sync.snapshot()}
        assert numbers == {"test-sim": 1, "off": 2, "broken": 3}


async def test_device_without_subdevice_id_is_left_out_of_the_snapshot(
    caplog: pytest.LogCaptureFixture,
) -> None:
    missing = replace(managed("odd", None, first=16), subdevice_id=None)
    async with start(missing) as harness:
        assert [item["device_id"] for item in harness.sync.snapshot()] == ["test-sim"]
    assert "no subdevice id device=odd" in caplog.text


@pytest.mark.parametrize(
    "changes",
    [
        {"target_temperature": 40},
        {"target_temperature": 10},
        {"target_temperature": True},
        {"power": "on"},
        {"fan_speed": "high"},
        {"mode": "turbo"},
        {},
    ],
)
async def test_invalid_changes_are_not_written(harness: Harness, changes: Dps) -> None:
    result = await harness.sync.submit_command("bad", "test-sim", changes)
    assert result.status is CommandStatus.INVALID
    assert harness.transport.recorded_writes() == []


async def test_repeated_command_id_is_not_executed_again(harness: Harness) -> None:
    first = harness.sync.submit_command("c4", "test-sim", {"power": True})
    pending = asyncio.ensure_future(first)
    await asyncio.sleep(0)
    while_pending = await harness.sync.submit_command("c4", "test-sim", {"power": True})
    assert while_pending.status is CommandStatus.DUPLICATE
    assert while_pending.state is None
    assert (await pending).status is CommandStatus.CONFIRMED
    after = await harness.sync.submit_command("c4", "test-sim", {"power": False})
    assert after.status is CommandStatus.DUPLICATE
    assert after.state is not None
    assert after.state["power"] is True
    assert len(harness.transport.recorded_writes()) == 1


async def test_unknown_and_offline_devices() -> None:
    disabled = managed("off", None, first=16, initial=ConnectionState.DISABLED)
    async with start(disabled) as harness:
        with pytest.raises(UnknownDeviceError):
            await harness.sync.submit_command("c5", "nope", {"power": True})
        result = await harness.sync.submit_command("c6", "off", {"power": True})
        assert result.status is CommandStatus.DEVICE_OFFLINE
        assert [entry["device_id"] for entry in harness.sync.snapshot()] == ["test-sim", "off"]
        assert harness.sync.connection_states()["off"] == "disabled"


async def test_external_change_during_command_supersedes_it() -> None:
    async with start(delay=0.3) as harness:
        pending = asyncio.ensure_future(
            harness.sync.submit_command("c7", "test-sim", {"target_temperature": 20})
        )
        await harness.wait_for(lambda: bool(harness.transport.recorded_writes()))
        harness.transport.inject_external_change({"2": 26})
        result = await pending
        assert result.status is CommandStatus.SUPERSEDED
        assert result.state is not None
        assert result.state["target_temperature"] == 26


async def test_external_change_is_published_without_a_write(harness: Harness) -> None:
    harness.transport.inject_external_change({"1": True})
    await harness.wait_for(lambda: harness.updates[-1].state.get("power") is True)
    assert harness.updates[-1].state_revision == 2
    assert harness.transport.recorded_writes() == []


async def test_loop_latency_stays_below_50ms_with_slow_device() -> None:
    async with start(delay=2.0) as harness:
        lags: list[float] = []

        async def probe() -> None:
            loop = asyncio.get_running_loop()
            while True:
                planned = loop.time() + 0.01
                await asyncio.sleep(0.01)
                lags.append(loop.time() - planned)

        task = asyncio.create_task(probe())
        result = await harness.sync.submit_command("c8", "test-sim", {"power": True})
        task.cancel()
        assert result.status is CommandStatus.TIMEOUT  # 2 s delay > 0.5 s confirm timeout
        assert len(lags) > 20
        assert max(lags) < 0.05


async def test_stop_ends_pending_commands_with_timeout() -> None:
    transport = FakeTuyaTransport(FakeDevice("test-sim", confirm_delay=5))
    sync = StateSync([managed("test-sim", transport)], 30)
    sync.start()
    for _ in range(200):
        if sync.connection_states()["test-sim"] == "online":
            break
        await asyncio.sleep(0.01)
    pending = asyncio.ensure_future(sync.submit_command("c9", "test-sim", {"power": True}))
    await asyncio.sleep(0.05)
    await sync.stop()
    assert (await pending).status is CommandStatus.TIMEOUT
    late = await sync.submit_command("c10", "test-sim", {"power": True})
    assert late.status is CommandStatus.DEVICE_OFFLINE


class FailingWrites(FakeTuyaTransport):
    def __init__(self) -> None:
        super().__init__(FakeDevice("test-sim"))
        self.fail = True

    def write_dps(self, values: Dps) -> None:
        if self.fail:
            self.fail = False
            raise TransportError("connection reset")
        super().write_dps(values)


async def test_write_failure_ends_command_offline_and_reconnects() -> None:
    transport = FailingWrites()
    sync = StateSync([managed("test-sim", transport)], CONFIRM_S, backoff=(0.05, 0.1))
    updates: list[StateUpdate] = []
    sync.subscribe(updates.append)
    sync.start()
    harness = Harness(sync, transport, updates)
    await harness.wait_for(lambda: sync.connection_states()["test-sim"] == "online")
    result = await sync.submit_command("c11", "test-sim", {"power": True})
    assert result.status is CommandStatus.DEVICE_OFFLINE
    assert any(update.connection_state is ConnectionState.OFFLINE for update in updates)
    await harness.wait_for(lambda: sync.connection_states()["test-sim"] == "online")
    assert (await sync.submit_command("c12", "test-sim", {"power": True})).status is (
        CommandStatus.CONFIRMED
    )
    await sync.stop()


async def test_auth_error_and_unreachable_device_states() -> None:
    auth = FakeTuyaTransport(FakeDevice("auth", failure_mode=FailureMode.AUTH_ERROR))
    silent = FakeTuyaTransport(FakeDevice("silent", failure_mode=FailureMode.NO_RESPONSE))
    sync = StateSync(
        [managed("auth", auth), managed("silent", silent, first=16)], CONFIRM_S, backoff=(0.05, 0.1)
    )
    broken_listener_calls: list[str] = []

    def broken(update: StateUpdate) -> None:
        broken_listener_calls.append(update.device_id)
        raise RuntimeError("listener bug")

    sync.subscribe(broken)
    sync.start()
    harness = Harness(sync, auth, [])
    await harness.wait_for(
        lambda: sync.connection_states() == {"auth": "auth_error", "silent": "offline"}
    )
    assert sorted(set(broken_listener_calls)) == ["auth", "silent"]
    await sync.stop()
