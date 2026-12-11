"""Bridge C3 version 2 (U5 Step 6; BR1.1-BR1.3, BR3.1, BR4.4; SD-U5-1, SD-U5-5, SD-U5-6).

T1-T3, T13, T14, NFR1.10, NFR2.15, NFR2.17, NFR3.23, NFR3.24 and NFR8.18 against the
real ``BridgeServer`` on a ``StateSync`` with two simulated devices. Every
outgoing message is checked against the v2 schema. Ids are ``test-ac-*``;
the secret in the SUPLA status test is generated per run.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import statistics
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from gateway.bridge import MAX_LINE_BYTES, BridgeServer, message_validator
from gateway.clock import SystemClock, system_random
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.profiles import ProfileLibrary
from gateway.registry import AllocationStatus, ChannelAllocation, ExtraChannelKind, ExtraChannelSlot
from gateway.registry.config import DeviceConfig, SecretSource
from gateway.state.model import (
    ConnectionState,
    DeviceAddedEvent,
    DeviceRemovedEvent,
    DeviceView,
    Event,
    StateUpdateEvent,
)
from gateway.state.statesync import DeviceSpec, StateSync, SyncSettings
from gateway.transport.fake import FakeDevice, FakeTuyaTransport
from gateway.validation import validate

HELLO = {"v": 2, "type": "hello", "client": "test", "supported_versions": [2]}
DEVICES = ("test-ac-1", "test-ac-2")


@dataclass
class Client:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    received: list[dict[str, Any]] = field(default_factory=list)

    async def send(self, message: object) -> None:
        await self.send_raw((json.dumps(message) + "\n").encode())

    async def send_raw(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def receive(self, timeout: float = 2.0) -> dict[str, Any]:
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        assert line, "connection closed"
        message = json.loads(line)
        assert validate(message_validator(message["type"]), message) == [], message
        self.received.append(message)
        return dict(message)

    async def receive_type(self, message_type: str, timeout: float = 2.0, **match: Any) -> Any:
        deadline = time.monotonic() + timeout
        while True:
            message = await self.receive(max(deadline - time.monotonic(), 0.01))
            if message["type"] == message_type and all(
                message.get(key) == value for key, value in match.items()
            ):
                return message

    async def closed(self, timeout: float = 2.0) -> bool:
        while True:
            line = await asyncio.wait_for(self.reader.readline(), timeout)
            if not line:
                return True

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(ConnectionError):
            await self.writer.wait_closed()


@dataclass
class Setup:
    server: BridgeServer
    sync: StateSync
    transports: dict[str, FakeTuyaTransport]
    socket_path: Path
    statuses: list[dict[str, Any]]

    async def connect(self, hello: bool = True) -> Client:
        reader, writer = await asyncio.open_unix_connection(str(self.socket_path))
        client = Client(reader, writer)
        if hello:
            await client.send(HELLO)
            assert (await client.receive())["type"] == "welcome"
            assert (await client.receive())["type"] == "snapshot"
        return client


def _spec(device_id: str, index: int, transport: FakeTuyaTransport) -> DeviceSpec:
    slots = (ExtraChannelSlot("features.fresh", 4, ExtraChannelKind.SWITCH),) if index == 0 else ()
    allocation = ChannelAllocation(
        device_id,
        16 * index,
        16,
        AllocationStatus.ACTIVE,
        "2026-12-11T09:00:00+00:00",
        subdevice_id=index + 1,
        extra_channels=slots,
    )
    return DeviceSpec(
        DeviceConfig(
            device_id,
            f"Room {index}",
            "test-sim-ac",
            f"192.0.2.{10 + index}",
            SecretSource("A", "B"),
        ),
        allocation,
        ProfileLibrary().get("test-sim-ac"),
        lambda: transport,
        ConnectionState.CONNECTING,
    )


@contextlib.asynccontextmanager
async def bridge(
    tmp_path: Path, heartbeat: tuple[float, float] = (5.0, 15.0), on_status: Any = None
) -> AsyncIterator[Setup]:
    transports = {name: FakeTuyaTransport(FakeDevice(name, confirm_delay=0.05)) for name in DEVICES}
    specs = [_spec(name, index, transports[name]) for index, name in enumerate(DEVICES)]
    settings = SyncSettings(command_confirm_s=0.5, min_interval_ms=0, poll_interval_s=3600.0)
    sync = StateSync(specs, settings, SystemClock(), system_random())
    statuses: list[dict[str, Any]] = []
    path = tmp_path / "b.sock"
    server = BridgeServer(path, sync, 0.5, on_status or statuses.append, heartbeat)
    sync.start()
    await server.start()
    for _ in range(300):
        if set(sync.connection_states().values()) == {"online"}:
            break
        await asyncio.sleep(0.01)
    try:
        yield Setup(server, sync, transports, path, statuses)
    finally:
        await sync.stop()
        await server.close()


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with bridge(tmp_path) as item:
        yield item


async def test_t1_nfr8_18_hello_v2_gives_welcome_v2_and_snapshot_with_extra_channels(
    setup: Setup,
) -> None:
    client = await setup.connect(hello=False)
    started = time.monotonic()
    await client.send(HELLO)
    welcome = await client.receive()
    snapshot = await client.receive()
    assert time.monotonic() - started < 1.0
    assert (welcome["type"], welcome["v"], welcome["version"]) == ("welcome", 2, 2)
    assert snapshot["type"] == "snapshot"
    first, second = snapshot["devices"]
    assert first["extra_channels"] == [
        {
            "function": "features.fresh",
            "kind": "switch",
            "offset": 4,
            "active": False,
            "access": "read_only",
        }
    ]
    assert second["extra_channels"] == []
    assert "diagnostic_only" not in first and "bridge_excluded" not in first
    await client.close()


async def test_t2_hello_without_version_2_is_refused_and_closed(setup: Setup) -> None:
    client = await setup.connect(hello=False)
    await client.send({"v": 2, "type": "hello", "client": "test"})  # off the schema
    assert (await client.receive())["code"] == "malformed_json"
    await client.send({"v": 2, "type": "heartbeat", "ts": "x"})
    assert (await client.receive())["code"] == "unknown_type"
    await client.send({**HELLO, "v": 1, "supported_versions": [1]})
    error = await client.receive()
    assert (error["type"], error["code"]) == ("error", "unsupported_version")
    assert await client.closed()
    assert not setup.server.connected


async def test_t3_message_with_v1_after_handshake_keeps_the_connection(setup: Setup) -> None:
    client = await setup.connect()
    await client.send({"v": 1, "type": "heartbeat", "ts": "2026-12-11T09:00:00Z"})
    assert (await client.receive())["code"] == "unsupported_version"
    await client.send({"type": "heartbeat", "ts": "2026-12-11T09:00:00Z"})
    assert (await client.receive())["code"] == "unsupported_version"
    await client.send({"v": 2, "type": "heartbeat", "ts": "2026-12-11T09:00:00Z"})
    await client.send(
        {"v": 2, "type": "command", "command_id": "c1", "device_id": "x", "changes": {}}
    )
    assert (await client.receive())["code"] == "unknown_device"
    await client.close()


async def test_t13_frame_errors_keep_the_connection(setup: Setup) -> None:
    client = await setup.connect()
    await client.send_raw(b'{"v":2,"type":"heartbeat","pad":"' + b"x" * 70_000 + b'"}\n')
    assert MAX_LINE_BYTES < 70_000
    assert (await client.receive())["code"] == "message_too_large"
    await client.send_raw(b"{broken\n")
    assert (await client.receive())["code"] == "malformed_json"
    await client.send({"v": 2, "type": "teleport"})
    assert (await client.receive())["code"] == "unknown_type"
    await client.send({"v": 2, "type": "snapshot", "devices": []})  # gateway-only type
    assert (await client.receive())["code"] == "unknown_type"
    await client.send(
        {
            "v": 2,
            "type": "command",
            "command_id": "c2",
            "device_id": "test-ac-9",
            "changes": {"power": True},
        }
    )
    assert (await client.receive())["code"] == "unknown_device"
    await client.send(
        {
            "v": 2,
            "type": "command",
            "command_id": "c3",
            "device_id": "test-ac-1",
            "changes": {"target_temperature": 22},
        }
    )
    result = await client.receive_type("command_result", command_id="c3")
    assert result["status"] == "confirmed"
    await client.close()


async def test_t14_no_hello_and_no_heartbeat_close_the_session_and_reconnect_resends(
    tmp_path: Path,
) -> None:
    async with bridge(tmp_path, heartbeat=(0.05, 0.3)) as setup:
        silent = await setup.connect(hello=False)
        started = time.monotonic()
        assert await silent.closed()
        assert 0.25 < time.monotonic() - started < 2
        client = await setup.connect()
        assert await client.closed()
        assert not setup.server.connected
        again = await setup.connect(hello=False)
        started = time.monotonic()
        await again.send(HELLO)
        assert (await again.receive())["type"] == "welcome"
        assert len((await again.receive())["devices"]) == 2
        assert time.monotonic() - started < 1.0
        await again.close()


async def test_nfr3_23_invalid_messages_do_not_reach_the_core(setup: Setup) -> None:
    client = await setup.connect()
    before = {name: setup.sync.device_state(name).state_revision for name in DEVICES}
    bad = [
        {
            "v": 1,
            "type": "command",
            "command_id": "c4",
            "device_id": "test-ac-1",
            "changes": {"power": True},
        },
        {
            "v": 2,
            "type": "command",
            "command_id": "c5",
            "device_id": "test-ac-1",
            "changes": {"target_temperature": "hot"},
        },
        {
            "v": 2,
            "type": "command",
            "command_id": "",
            "device_id": "test-ac-1",
            "changes": {"power": True},
        },
    ]
    for message in bad:
        await client.send(message)
        assert (await client.receive())["type"] == "error"
    await asyncio.sleep(0.2)
    assert setup.transports["test-ac-1"].recorded_writes() == []
    assert setup.sync.device_state("test-ac-1").desired_state == {}
    assert {name: setup.sync.device_state(name).state_revision for name in DEVICES} == before
    await client.close()


async def test_nfr1_10_errors_for_one_device_do_not_delay_another(setup: Setup) -> None:
    client = await setup.connect()
    delays = []
    for round_number in range(5):
        for index in range(5):
            await client.send(
                {
                    "v": 2,
                    "type": "command",
                    "command_id": f"bad-{round_number}-{index}",
                    "device_id": "test-ac-1",
                    "changes": {"mode": "heat"},
                }
            )
            await client.send(
                {"v": 2, "type": "command", "command_id": "x", "device_id": "nope", "changes": {}}
            )
        started = time.monotonic()
        setup.transports["test-ac-2"].inject_external_change({"2": 18 + round_number})
        await client.receive_type("state_update", device_id="test-ac-2")
        delays.append(time.monotonic() - started)
    median = statistics.median(delays)
    print(f"NFR1.10 median state_update delay {median * 1000:.1f} ms")
    assert median <= 2 * 0.100
    await client.close()


def test_nfr2_15_v2_validation_of_a_command_takes_at_most_2_ms() -> None:
    changes = {
        "power": True,
        "mode": "cool",
        "target_temperature": 22.5,
        "fan_speed": "high",
        "swing": "auto",
        "features": {f"option_{index:02d}": "value-abcd" for index in range(12)},
    }
    message = {
        "v": 2,
        "type": "command",
        "command_id": "c6",
        "device_id": "test-ac-1",
        "changes": changes,
    }
    validator = message_validator("command")
    durations = []
    for _ in range(1000):
        started = time.perf_counter()
        assert validate(validator, message) == []
        durations.append(time.perf_counter() - started)
    median = statistics.median(durations)
    print(f"NFR2.15 median validation {median * 1000:.3f} ms")
    assert median <= 2 * 0.002


async def test_nfr3_24_supla_status_last_error_is_redacted_on_the_board_and_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    redaction = RedactionList()
    secret = "test-authkey-" + secrets.token_hex(8)
    redaction.add(secret)
    core = CoreRuntime(
        CorePaths(data_dir=tmp_path), {}, redaction=redaction, error_log=ErrorLog(redaction)
    )
    async with bridge(tmp_path, on_status=core.report_supla_status) as setup:
        client = await setup.connect()
        with caplog.at_level(logging.INFO, logger="gateway.core"):
            await client.send(
                {
                    "v": 2,
                    "type": "supla_status",
                    "cloud_connection": "connected",
                    "registration": "error",
                    "last_error": f"rejected key {secret}",
                }
            )
            for _ in range(100):
                if core.board.supla.get("registration") == "error":
                    break
                await asyncio.sleep(0.01)
        assert core.board.supla["last_error"] == "rejected key [REDACTED]"
        assert all(secret not in record.getMessage() for record in caplog.records)
        assert any("registration=error" in record.getMessage() for record in caplog.records)
        await client.close()


def _device_events(view: DeviceView) -> list[Event]:
    return [
        DeviceAddedEvent(view),
        StateUpdateEvent(view.device_id, dict(view.state), ConnectionState.ONLINE, 7),
        DeviceRemovedEvent(view.device_id, reserved=True),
    ]


async def test_nfr2_17_hidden_devices_get_no_added_state_or_removed_messages(
    setup: Setup,
) -> None:
    """NFR2.17, SD-U5-3, BR8.3: the bridge filters all event paths of hidden devices."""
    client = await setup.connect()
    template = setup.sync.snapshot()[1]
    excluded = replace(
        template,
        device_id="test-ac-excluded",
        channel_first=32,
        subdevice_id=3,
        bridge_excluded=True,
    )
    diagnostic = replace(
        template,
        device_id="test-ac-diagnostic",
        channel_first=48,
        subdevice_id=4,
        diagnostic_only=True,
    )
    normal = replace(template, device_id="test-ac-3", channel_first=64, subdevice_id=5)
    assert not excluded.on_bridge and not diagnostic.on_bridge and normal.on_bridge
    for event in _device_events(excluded) + _device_events(diagnostic) + _device_events(normal):
        setup.sync._publish(event)
    # One socket keeps the order: a message for a hidden device would come before these.
    added = await client.receive_type("device_added")
    assert added["device"]["device_id"] == "test-ac-3"
    await client.receive_type("state_update", device_id="test-ac-3")
    await client.receive_type("device_removed", device_id="test-ac-3")
    hidden = {"test-ac-excluded", "test-ac-diagnostic"}
    assert all(
        message.get("device_id") not in hidden
        and message.get("device", {}).get("device_id") not in hidden
        for message in client.received
    )
    await client.close()
