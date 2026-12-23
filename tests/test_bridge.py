"""Tests for the bridge (plan Step 20 of U1; on top of the C7 StateSync since U4 Step 12)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import stat
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from gateway.bridge import MAX_LINE_BYTES, BridgeServer, message_validator
from gateway.clock import SystemClock, system_random
from gateway.profiles import ProfileLibrary
from gateway.registry import AllocationStatus, ChannelAllocation
from gateway.registry.config import DeviceConfig, SecretSource
from gateway.state.model import ConnectionState
from gateway.state.statesync import DeviceSpec, StateSync, SyncSettings
from gateway.transport.fake import FakeDevice, FakeTuyaTransport
from gateway.validation import validate

HELLO = {"v": 2, "type": "hello", "client": "test", "supported_versions": [2]}


@dataclass
class Client:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    received: list[bytes] = field(default_factory=list)
    sent: list[bytes] = field(default_factory=list)

    async def send(self, message: object) -> None:
        await self.send_raw((json.dumps(message) + "\n").encode())

    async def send_raw(self, data: bytes) -> None:
        self.sent.append(data)
        self.writer.write(data)
        await self.writer.drain()

    async def receive(self, timeout: float = 2.0) -> dict[str, Any]:
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        assert line, "connection closed"
        self.received.append(line)
        message = json.loads(line)
        assert isinstance(message, dict)
        return message

    async def receive_type(self, message_type: str, timeout: float = 2.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            message = await self.receive(max(deadline - time.monotonic(), 0.01))
            if message["type"] == message_type:
                return message

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(ConnectionError):
            await self.writer.wait_closed()


@dataclass
class Setup:
    server: BridgeServer
    sync: StateSync
    transport: FakeTuyaTransport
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


@contextlib.asynccontextmanager
async def bridge(
    tmp_path: Path, heartbeat: tuple[float, float] = (5.0, 15.0)
) -> AsyncIterator[Setup]:
    transport = FakeTuyaTransport(FakeDevice("test-sim", confirm_delay=0.05))
    spec = DeviceSpec(
        DeviceConfig("test-sim", "Sim", "test-sim-ac", "192.0.2.10", SecretSource("A", "B")),
        ChannelAllocation("test-sim", 16, 16, AllocationStatus.ACTIVE, "t", subdevice_id=2),
        ProfileLibrary().get("test-sim-ac"),
        lambda: transport,
        ConnectionState.CONNECTING,
    )
    settings = SyncSettings(command_confirm_s=0.5, min_interval_ms=0, poll_interval_s=3600.0)
    sync = StateSync([spec], settings, SystemClock(), system_random())
    statuses: list[dict[str, Any]] = []
    server = BridgeServer(tmp_path / "b.sock", sync, 0.5, statuses.append, heartbeat)
    sync.start()
    await server.start()
    for _ in range(200):
        if sync.connection_states()["test-sim"] == "online":
            break
        await asyncio.sleep(0.01)
    yield Setup(server, sync, transport, tmp_path / "b.sock", statuses)
    await sync.stop()
    await server.close()


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    async with bridge(tmp_path) as item:
        yield item


async def test_socket_mode_is_0600(setup: Setup) -> None:
    assert stat.S_IMODE(setup.socket_path.stat().st_mode) == 0o600


async def test_hello_gives_welcome_then_snapshot_with_capabilities(setup: Setup) -> None:
    client = await setup.connect(hello=False)
    await client.send(HELLO)
    welcome = await client.receive()
    assert welcome["type"] == "welcome"
    assert welcome["version"] == 2
    assert welcome["timeouts"] == {
        "command_confirm_s": 0.5,
        "heartbeat_interval_s": 5.0,
        "heartbeat_timeout_s": 15.0,
    }
    snapshot = await client.receive()
    assert snapshot["type"] == "snapshot"
    entry = snapshot["devices"][0]
    assert entry["channel_range"] == {"first": 16, "size": 16}
    assert entry["subdevice_id"] == 2
    assert entry["capabilities"]["power"] == {"access": "writable", "type": "boolean"}
    assert entry["extra_channels"] == []
    assert entry["capabilities"]["current_temperature"]["access"] == "read_only"
    assert entry["state"]["current_temperature"] == 25
    for message in (welcome, snapshot):
        assert validate(message_validator(message["type"]), message) == []
    assert setup.server.connected
    await client.close()


async def test_unsupported_version_gets_error_and_disconnect(setup: Setup) -> None:
    client = await setup.connect(hello=False)
    await client.send({**HELLO, "supported_versions": [1]})
    error = await client.receive()
    assert (error["type"], error["code"]) == ("error", "unsupported_version")
    assert await client.reader.readline() == b""


async def test_messages_before_hello_are_refused(setup: Setup) -> None:
    client = await setup.connect(hello=False)
    await client.send({"v": 2, "type": "heartbeat", "ts": "x"})
    assert (await client.receive())["code"] == "unknown_type"  # C3 v2: only hello first
    await client.close()


async def test_too_long_line_broken_json_and_unknown_type_keep_the_connection(setup: Setup) -> None:
    client = await setup.connect()
    await client.send_raw(b'{"type":"heartbeat","pad":"' + b"x" * (MAX_LINE_BYTES + 10) + b'"}\n')
    assert (await client.receive())["code"] == "message_too_large"
    await client.send_raw(b"{not json\n")
    assert (await client.receive())["code"] == "malformed_json"
    await client.send_raw(b"[1, 2]\n")
    assert (await client.receive())["code"] == "malformed_json"
    await client.send({"v": 2, "type": "teleport"})
    assert (await client.receive())["code"] == "unknown_type"
    await client.send({"v": 2, "type": "command", "command_id": "c1"})
    error = await client.receive()
    assert error["code"] == "malformed_json"
    assert "changes: expected a required key" in error["message"]
    await client.send({"v": 2, "type": "heartbeat", "ts": "2026-12-10T00:00:00Z"})
    await client.send(
        {"v": 2, "type": "command", "command_id": "c2", "device_id": "x", "changes": {}}
    )
    assert (await client.receive())["code"] == "unknown_device"
    await client.close()


async def test_very_long_line_in_many_chunks_is_reported_once(setup: Setup) -> None:
    client = await setup.connect()
    await client.send_raw(b"y" * (3 * MAX_LINE_BYTES))
    await client.send_raw(b"\n")
    assert (await client.receive())["code"] == "message_too_large"
    await client.send({"v": 2, "type": "teleport"})
    assert (await client.receive())["code"] == "unknown_type"
    await client.close()


async def test_a_setting_of_a_unit_that_is_off_stays_on_its_channel(setup: Setup) -> None:
    client = await setup.connect()
    await client.send(
        {
            "v": 2,
            "type": "command",
            "command_id": "h1",
            "device_id": "test-sim",
            "changes": {"target_temperature": 22},
        }
    )
    result = await client.receive_type("command_result")
    assert (result["command_id"], result["status"]) == ("h1", "confirmed")
    assert result["state"]["target_temperature"] == 22
    assert validate(message_validator("command_result"), result) == []
    update = await client.receive_type("state_update")
    assert update["state"]["target_temperature"] == 22
    assert update["state"]["power"] is False
    assert setup.transport.recorded_writes() == []
    await client.close()


async def test_command_gives_state_update_then_confirmed_result(setup: Setup) -> None:
    setup.transport.inject_external_change({"1": True})
    while not setup.sync.device_state("test-sim").confirmed_state["power"]:
        await asyncio.sleep(0.01)
    client = await setup.connect()
    other = await setup.connect()
    command = {
        "v": 2,
        "type": "command",
        "command_id": "c3",
        "device_id": "test-sim",
        "changes": {"target_temperature": 22},
    }
    await client.send(command)
    update = await client.receive_type("state_update")
    assert update["state"]["target_temperature"] == 22
    result = await client.receive_type("command_result")
    assert (result["command_id"], result["status"]) == ("c3", "confirmed")
    assert validate(message_validator("command_result"), result) == []
    assert (await other.receive_type("state_update"))["state_revision"] == update["state_revision"]
    await client.close()
    await other.close()


async def test_supla_status_is_passed_on(setup: Setup) -> None:
    client = await setup.connect()
    status = {
        "v": 2,
        "type": "supla_status",
        "cloud_connection": "disconnected",
        "registration": "error",
        "last_error": "not_configured: SUPLA_EMAIL",
    }
    await client.send(status)
    for _ in range(100):
        if setup.statuses:
            break
        await asyncio.sleep(0.01)
    assert setup.statuses == [
        {
            "cloud_connection": "disconnected",
            "registration": "error",
            "last_error": "not_configured: SUPLA_EMAIL",
        }
    ]
    await client.close()


async def test_no_test_secret_crosses_the_bridge(
    setup: Setup, test_local_key: str, test_device_id: str
) -> None:
    client = await setup.connect()
    await client.send(
        {
            "v": 2,
            "type": "command",
            "command_id": "c4",
            "device_id": "test-sim",
            "changes": {"power": True},
        }
    )
    await client.receive_type("command_result")
    traffic = b"".join(client.received + client.sent)
    assert test_local_key.encode() not in traffic
    assert test_device_id.encode() not in traffic
    assert b"local_key" not in traffic
    await client.close()


async def test_heartbeats_are_sent_and_a_silent_client_is_dropped(tmp_path: Path) -> None:
    async with bridge(tmp_path, heartbeat=(0.05, 0.3)) as setup:
        client = await setup.connect()
        beat = await client.receive_type("heartbeat")
        assert validate(message_validator("heartbeat"), beat) == []
        started = time.monotonic()
        while await client.reader.readline():
            pass
        assert time.monotonic() - started < 2
        assert not setup.server.connected
    assert not (tmp_path / "b.sock").exists()
