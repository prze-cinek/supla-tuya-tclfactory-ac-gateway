"""Core extensions of U3 over the admin socket C5 (plan Step 3; BR8.2, BR8.4, BR8.5; T13).

The core runs with ``FakeTuyaTransport``, the test profile and the
built-in ``diagnostic-only`` profile. Secrets are random fake values; the
tests check that the full Tuya device_id never leaves the core.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock, wait_for
from gateway.admin import AdminServer
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.state.model import RawDpsEvent, SnapshotEvent
from gateway.transport.base import DiscoveredDevice, device_hash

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
      protocol_version: "3.3"
      device_id_env: TEST_LIVING_DEVICE_ID
      local_key_env: TEST_LIVING_LOCAL_KEY
  - id: lab
    name: Lab
    profile: diagnostic-only
    connection:
      address: 192.0.2.11
      device_id_env: TEST_LAB_DEVICE_ID
      local_key_env: TEST_LAB_LOCAL_KEY
"""


@dataclass
class Client:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    received: list[bytes] = field(default_factory=list)

    async def send(self, message: dict[str, Any]) -> None:
        self.writer.write((json.dumps({"v": 1, **message}) + "\n").encode())
        await self.writer.drain()

    async def receive(self, timeout: float = 3.0) -> dict[str, Any]:
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        assert line, "connection closed"
        self.received.append(line)
        message = json.loads(line)
        assert isinstance(message, dict)
        return message

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        await self.send(message)
        return await self.receive()


@dataclass
class Setup:
    core: CoreRuntime
    path: Path
    ids: dict[str, str]

    async def connect(self) -> Client:
        reader, writer = await asyncio.open_unix_connection(str(self.path))
        return Client(reader, writer)

    def fake(self, device: str) -> Any:
        assert self.core.transports is not None
        return self.core.transports.fakes[device]


@pytest.fixture
async def setup(tmp_path: Path, clock: FakeClock) -> AsyncIterator[Setup]:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML, encoding="utf-8")
    (tmp_path / "data").mkdir()
    ids = {
        "living-room": "test-tuya-" + secrets.token_hex(6),
        "lab": "test-tuya-" + secrets.token_hex(6),
    }
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "TEST_LIVING_DEVICE_ID": ids["living-room"],
        "TEST_LIVING_LOCAL_KEY": "test-key-" + secrets.token_hex(4),
        "TEST_LAB_DEVICE_ID": ids["lab"],
        "TEST_LAB_LOCAL_KEY": "test-key-" + secrets.token_hex(4),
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
    server = AdminServer(path, core, redaction)
    await server.start()
    await wait_for(lambda: set(core.connection_states().values()) == {"online"})
    try:
        yield Setup(core, path, ids)
    finally:
        await server.close()
        await core.close()


async def test_t13_raw_monitor_reports_a_dp_outside_the_profile(setup: Setup) -> None:
    client = await setup.connect()
    await client.send(
        {"request_id": "m1", "type": "monitor", "device_id": "living-room", "raw": True}
    )
    await asyncio.sleep(0.05)
    setup.fake("living-room").inject_external_change({"101": 7, "1": False})
    event = await client.receive()
    assert (event["type"], event["request_id"]) == ("event", "m1")
    assert event["data"]["kind"] == "raw_dps"
    assert event["data"]["device_id"] == "living-room"
    assert event["data"]["changed"] == {"101": 7}  # DP 1 did not change
    assert event["data"]["at"]
    bad = await client.request(
        {"request_id": "m2", "type": "monitor", "device_id": "living-room", "raw": "yes"}
    )
    assert bad["code"] == "invalid"


async def test_t13_diagnostic_only_device_is_connected_and_monitored(setup: Setup) -> None:
    views = {view.device_id: view for view in setup.core.snapshot()}
    lab = views["lab"]
    assert lab.diagnostic_only is True
    assert lab.capabilities == {}
    assert lab.to_dict()["channel_range"]["size"] > 0
    assert views["living-room"].diagnostic_only is False
    client = await setup.connect()
    read = await client.request({"request_id": "r1", "type": "read_dps", "device_id": "lab"})
    assert read["data"]["dps"] == {"1": False, "2": 24, "3": 25, "4": "cool"}
    await client.send({"request_id": "m1", "type": "monitor", "device_id": "lab", "raw": True})
    await asyncio.sleep(0.05)
    setup.fake("lab").inject_external_change({"2": 26})
    event = await client.receive()
    assert event["data"] == {**event["data"], "kind": "raw_dps", "changed": {"2": 26}}


async def test_raw_events_go_only_to_raw_subscribers(setup: Setup) -> None:
    plain = setup.core.subscribe()
    raw = setup.core.subscribe(raw=True)
    assert isinstance(await anext(plain), SnapshotEvent)
    assert isinstance(await anext(raw), SnapshotEvent)
    setup.fake("living-room").inject_external_change({"120": True})
    event = await asyncio.wait_for(anext(raw), 2)
    assert isinstance(event, RawDpsEvent)
    assert dict(event.changed) == {"120": True}
    assert dict(event.dps)["120"] is True
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(anext(plain), 0.2)  # DP 120 is not in the profile
    plain.close()
    raw.close()


async def test_device_hash_and_protocol_version_without_the_device_id(setup: Setup) -> None:
    client = await setup.connect()
    listed = await client.request({"request_id": "l1", "type": "list_devices"})
    devices = {item["device_id"]: item for item in listed["data"]["devices"]}
    assert devices["living-room"]["device_hash"] == device_hash(setup.ids["living-room"])
    assert devices["living-room"]["protocol_version"] == "3.3"
    assert devices["lab"]["device_hash"].startswith("dev-")
    read = await client.request({"request_id": "r1", "type": "read_dps", "device_id": "lab"})
    assert read["data"]["device_hash"] == device_hash(setup.ids["lab"])
    assert read["data"]["protocol_version"] == "3.3"
    traffic = b"".join(client.received)
    assert all(tuya_id.encode() not in traffic for tuya_id in setup.ids.values())


async def test_discover_runs_one_at_a_time(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    found = DiscoveredDevice("192.0.2.40", "3.3", None, device_hash("test-tuya-other"))

    def slow_discover(timeout_s: float) -> list[DiscoveredDevice]:
        release.wait(5)
        return [found]

    assert setup.core.transports is not None
    monkeypatch.setattr(setup.core.transports, "discover", slow_discover)
    client = await setup.connect()
    await client.send({"request_id": "d1", "type": "discover", "timeout_s": 2})
    await asyncio.sleep(0.05)
    busy = await client.request({"request_id": "d2", "type": "discover", "timeout_s": 2})
    assert (busy["request_id"], busy["code"]) == ("d2", "device_busy")
    release.set()
    done = await client.receive()
    assert done["request_id"] == "d1"
    assert done["data"]["devices"] == [found.to_dict()]


async def test_discover_validates_timeout_and_returns_an_empty_list(setup: Setup) -> None:
    client = await setup.connect()
    for value in (0, 61, "10", True):
        bad = await client.request({"request_id": "d0", "type": "discover", "timeout_s": value})
        assert bad["code"] == "invalid"
    empty = await client.request({"request_id": "d1", "type": "discover", "timeout_s": 1})
    assert empty["data"] == {"devices": []}
    with contextlib.suppress(ConnectionError):
        client.writer.close()
