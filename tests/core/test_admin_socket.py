"""Tests for the admin socket C5 (plan Step 11; S14).

The core runs with ``FakeTuyaTransport`` and fake secrets. The peer
credential check is tested with a replaced ``SO_PEERCRED`` reader.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import socket
import stat
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock, settle, tick, wait_for
from gateway.admin import AdminServer, PeerCredentials, error_code, read_peercred
from gateway.bridge import MAX_LINE_BYTES
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.state.model import DeviceBusyError, ResetRefusedError

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_YAML = """\
gateway:
  id: test-gateway
  name: Test gateway
  supla_server: ${SUPLA_SERVER}
  rate_limit:
    min_interval_ms: 0
devices:
  - id: living-room
    name: Living room
    profile: test-sim-ac
    connection:
      address: 192.0.2.10
      device_id_env: TEST_LIVING_DEVICE_ID
      local_key_env: TEST_LIVING_LOCAL_KEY
"""


@dataclass
class Client:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    received: list[bytes] = field(default_factory=list)

    async def send(self, message: dict[str, Any]) -> None:
        await self.send_raw((json.dumps(message) + "\n").encode())

    async def send_raw(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def receive(self, timeout: float = 3.0) -> dict[str, Any]:
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        assert line, "connection closed"
        self.received.append(line)
        message = json.loads(line)
        assert isinstance(message, dict)
        return message

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        await self.send({"v": 1, **message})
        return await self.receive()

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(ConnectionError):
            await self.writer.wait_closed()


@dataclass
class Setup:
    core: CoreRuntime
    server: AdminServer
    path: Path
    local_key: str
    device_id: str

    async def connect(self) -> Client:
        reader, writer = await asyncio.open_unix_connection(str(self.path))
        return Client(reader, writer)


@contextlib.asynccontextmanager
async def running(
    tmp_path: Path,
    clock: FakeClock,
    peercred: Callable[[socket.socket], PeerCredentials] = read_peercred,
) -> AsyncIterator[Setup]:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML, encoding="utf-8")
    (tmp_path / "data").mkdir()
    local_key = "test-local-key-" + secrets.token_hex(6)
    device_id = "test-device-id-" + secrets.token_hex(6)
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "TEST_LIVING_DEVICE_ID": device_id,
        "TEST_LIVING_LOCAL_KEY": local_key,
    }
    redaction = RedactionList()
    core = await CoreRuntime.open(
        CorePaths(config, tmp_path / "data", REPO_ROOT / "profiles", tmp_path / "no-secrets"),
        environ,
        redaction=redaction,
        error_log=ErrorLog(redaction),
        clock=clock,
    )
    core.start()
    path = tmp_path / "run" / "admin.sock"
    server = AdminServer(path, core, redaction, peercred=peercred)
    await server.start()
    await wait_for(lambda: core.connection_states()["living-room"] == "online")
    try:
        yield Setup(core, server, path, local_key, device_id)
    finally:
        await server.close()
        await core.close()


@pytest.fixture
async def setup(tmp_path: Path, clock: FakeClock) -> AsyncIterator[Setup]:
    async with running(tmp_path, clock) as item:
        yield item


async def test_socket_and_directory_modes(setup: Setup) -> None:
    assert stat.S_IMODE(setup.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(setup.path.parent.stat().st_mode) == 0o700
    assert stat.S_ISSOCK(setup.path.stat().st_mode)


async def test_s14_bad_lines_keep_the_connection(setup: Setup) -> None:
    client = await setup.connect()
    await client.send_raw(b'{"v":1,"pad":"' + b"x" * (MAX_LINE_BYTES + 10) + b'"}\n')
    assert (await client.receive())["code"] == "invalid"
    await client.send_raw(b"{not json\n")
    assert (await client.receive())["code"] == "invalid"
    await client.send({"v": 1, "type": "list_devices"})  # no request_id
    assert (await client.receive())["code"] == "invalid"
    unsupported = await client.request({"v": 2, "request_id": "r1", "type": "list_devices"})
    assert (unsupported["code"], unsupported["request_id"]) == ("unsupported_version", "r1")
    refused = await client.request(
        {"request_id": "r2", "type": "raw_write", "device_id": "living-room", "dp": "1", "value": 1}
    )
    assert (refused["code"], refused["request_id"]) == ("not_confirmed", "r2")
    unknown = await client.request({"request_id": "r3", "type": "teleport"})
    assert unknown["code"] == "invalid"
    listed = await client.request({"request_id": "r4", "type": "list_devices"})
    assert listed["type"] == "result"
    assert [item["device_id"] for item in listed["data"]["devices"]] == ["living-room"]
    missing = await client.request({"request_id": "r5", "type": "read_dps", "device_id": "attic"})
    assert missing["code"] == "unknown_device"
    await client.close()


async def test_read_dps_and_confirmed_raw_write(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    client = await setup.connect()
    read = await client.request(
        {"request_id": "r1", "type": "read_dps", "device_id": "living-room"}
    )
    assert read["type"] == "result"
    assert read["data"]["dps"] == {"1": False, "2": 24, "3": 25, "4": "cool"}
    written = await client.request(
        {
            "request_id": "r2",
            "type": "raw_write",
            "device_id": "living-room",
            "dp": "1",
            "value": True,
            "confirmed": True,
        }
    )
    assert written["data"] == {"device_id": "living-room", "dp": "1", "written": True}
    assert setup.core.transports is not None
    fake = setup.core.transports.fakes["living-room"]
    assert [record.values for record in fake.recorded_writes()] == [{"1": True}]
    assert "raw write done device=living-room dp=1" in caplog.text
    traffic = b"".join(client.received)
    assert setup.local_key.encode() not in traffic
    assert setup.device_id.encode() not in traffic
    await client.close()


async def test_confirmed_command_uses_the_command_path(
    setup: Setup, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    assert setup.core.transports is not None
    setup.core.transports.fakes["living-room"].device.confirm_delay = 0.0
    client = await setup.connect()
    await client.send(
        {
            "v": 1,
            "request_id": "c1",
            "type": "command",
            "device_id": "living-room",
            "changes": {"power": True},
            "confirmed": True,
        }
    )
    for _ in range(5):
        await tick(clock, 1.0)
    done = await client.receive()
    assert done["type"] == "result"
    assert done["data"]["status"] == "confirmed" and done["data"]["command_id"]
    assert setup.core.transports is not None
    fake = setup.core.transports.fakes["living-room"]
    assert [record.values for record in fake.recorded_writes()] == [{"1": True}]
    assert "diagnostic command done device=living-room functions=power" in caplog.text
    await client.close()


async def test_command_needs_confirmation_and_a_writable_function(setup: Setup) -> None:
    client = await setup.connect()
    base = {"type": "command", "device_id": "living-room"}
    refused = await client.request({**base, "request_id": "c1", "changes": {"power": True}})
    assert refused["code"] == "not_confirmed"
    empty = await client.request({**base, "request_id": "c2", "changes": {}, "confirmed": True})
    assert empty["code"] == "invalid"
    hidden = await client.request(
        {**base, "request_id": "c3", "changes": {"mode": "heat"}, "confirmed": True}
    )
    assert hidden["code"] == "unconfirmed_function"
    assert setup.core.transports is not None
    assert setup.core.transports.fakes["living-room"].recorded_writes() == []
    await client.close()


async def test_monitor_cancel_and_disconnect(setup: Setup) -> None:
    client = await setup.connect()
    await client.send({"v": 1, "request_id": "m1", "type": "monitor", "device_id": "living-room"})
    first = await client.receive()
    assert (first["type"], first["request_id"], first["data"]["kind"]) == (
        "event",
        "m1",
        "Snapshot",
    )
    assert setup.core.transports is not None
    setup.core.transports.fakes["living-room"].inject_external_change({"1": True})
    update = await client.receive()
    assert update["data"]["kind"] == "StateUpdate"
    assert update["data"]["state"]["power"] is True
    cancelled = await client.request(
        {"request_id": "c1", "type": "cancel", "target_request_id": "m1"}
    )
    assert cancelled["data"] == {"cancelled": True}
    setup.core.transports.fakes["living-room"].inject_external_change({"1": False})
    with pytest.raises(TimeoutError):
        await client.receive(timeout=0.3)
    other = await setup.connect()
    await other.send({"v": 1, "request_id": "m2", "type": "monitor", "device_id": "living-room"})
    assert (await other.receive())["data"]["kind"] == "Snapshot"
    await other.close()
    await wait_for(lambda: len(setup.server.sessions) == 1)
    listed = await client.request({"request_id": "r9", "type": "list_devices"})
    assert listed["type"] == "result"
    await client.close()
    await wait_for(lambda: not setup.server.sessions)


async def test_reset_device_over_the_socket(setup: Setup, caplog: pytest.LogCaptureFixture) -> None:
    client = await setup.connect()
    reset = await client.request(
        {"request_id": "x1", "type": "reset_device", "device_id": "living-room"}
    )
    assert reset["type"] == "result"
    assert reset["data"]["device_id"] == "living-room"
    assert reset["data"]["released_threads"] == 0
    assert reset["data"]["supervisor_generation"] == 2
    assert "reset_device requested device=living-room" in caplog.text
    assert setup.core.sync is not None
    for ident in range(16):
        setup.core.sync.abandoned.add("other", 50_000 + ident)
    refused = await client.request(
        {"request_id": "x2", "type": "reset_device", "device_id": "living-room"}
    )
    assert refused["code"] == "reset_refused"
    await settle()
    await client.close()


async def test_other_uid_and_other_pid_namespace_are_rejected(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    identities = iter([(4242, os.getuid() + 1, 0), (0, os.getuid(), 0), (4243, 0, 0)])

    def fake_peercred(_: socket.socket) -> PeerCredentials:
        return next(identities)

    async with running(tmp_path, clock, fake_peercred) as setup:
        for _ in range(2):
            client = await setup.connect()
            await client.send({"v": 1, "request_id": "r", "type": "list_devices"})
            try:
                answer = await asyncio.wait_for(client.reader.readline(), 3)
            except ConnectionResetError:  # unread data on close may reset the connection
                answer = b""
            assert answer == b""
        root = await setup.connect()
        listed = await root.request({"request_id": "r", "type": "list_devices"})
        assert listed["type"] == "result"
        await root.close()
    assert f"admin client rejected uid={os.getuid() + 1} pid=4242" in caplog.text
    assert "pid=0" in caplog.text


def test_error_codes_are_mapped_in_one_place() -> None:
    assert error_code(DeviceBusyError("busy")) == "device_busy"
    assert error_code(ResetRefusedError("full")) == "reset_refused"
    assert error_code(ValueError("other")) == "invalid"
