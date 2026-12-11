"""``gateway run`` with the real TinyTuya transport and the simulator (plan Step 12; US3.4, US7.1).

The whole core process starts with ``GATEWAY_TRANSPORT=tinytuya`` and one
device on the built-in profile ``diagnostic-only``: the transport connects
to the local simulator (protocol 3.3, fake key), ``gateway inspect`` reads
the raw DPS through the admin socket (C5), and a change the simulator
pushes, as a remote control would, shows up in a raw ``monitor`` stream.
The only test seam is the TCP port of the simulator, which the factory
passes to ``TinyTuyaTransport``. Every key and device id is a fake value.
"""

from __future__ import annotations

import asyncio
import functools
import io
import json
import os
import stat
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from gateway.diagnostics import commands
from gateway.diagnostics.client import ReadOnlyAdminClient
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.messages import Messages
from gateway.observability.redaction import RedactionList
from gateway.runtime import Gateway, RuntimePaths
from gateway.transport import factory as factory_module
from gateway.transport.base import device_hash
from gateway.transport.tinytuya import TinyTuyaTransport
from transport.fake_tuya_server import TEST_DEVICE_ID, TEST_LOCAL_KEY, FakeTuyaServer

REPO_ROOT = Path(__file__).resolve().parents[2]
STAND_IN = str(REPO_ROOT / "tests" / "fixtures" / "fake_supla_process.py")
DEVICE = "fresh"
INITIAL_DPS = {"1": True, "2": 230, "3": 24, "4": "hot", "5": "low", "105": "off"}

CONFIG = """\
gateway:
  id: test-gateway
  name: Test gateway
  supla_server: ${SUPLA_SERVER}
  channels:
    range_size: 16
  shutdown_grace_s: 5
  timeouts:
    command_confirm_s: 1
    transport_call_s: 2
devices:
  - id: fresh
    name: Diagnostic device
    profile: diagnostic-only
    connection:
      address: 127.0.0.1
      protocol_version: auto
      device_id_env: FRESH_DEVICE_ID
      local_key_env: FRESH_LOCAL_KEY
"""


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeTuyaServer]:
    simulator = FakeTuyaServer(dps=dict(INITIAL_DPS)).start()
    monkeypatch.setattr(
        factory_module,
        "TinyTuyaTransport",
        functools.partial(TinyTuyaTransport, port=simulator.port),
    )
    yield simulator
    simulator.stop()


def make_paths(tmp_path: Path) -> RuntimePaths:
    config = tmp_path / "gateway.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    return RuntimePaths(
        config=config,
        data_dir=data,
        run_dir=tmp_path / "run",
        profiles_dir=REPO_ROOT / "profiles",
        supla_command=(sys.executable, STAND_IN, "bridge"),
        secrets_dir=tmp_path / "run-secrets",
    )


async def wait_until(predicate: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.05)


def cli_context(paths: RuntimePaths, out: io.StringIO) -> CliContext:
    return CliContext(
        t=Messages("en"),
        environ={"GATEWAY_DATA_DIR": str(paths.data_dir)},
        redaction=RedactionList(),
        socket_path=paths.admin_socket,
        out=out,
        err=io.StringIO(),
    )


def first_json(text: str) -> dict[str, Any]:
    """The JSON document ``inspect`` prints before its ``saved`` line."""
    document, _ = json.JSONDecoder().raw_decode(text)
    assert isinstance(document, dict)
    return document


def watch_raw_change(paths: RuntimePaths, server: FakeTuyaServer) -> dict[str, Any]:
    """Open a raw monitor stream and push changes until one arrives (at most 10 s)."""
    client = ReadOnlyAdminClient(paths.admin_socket, timeout_s=5)
    deadline = time.monotonic() + 10
    with client.monitor(DEVICE) as stream:
        attempt = 0
        while time.monotonic() < deadline:
            attempt += 1
            server.push({"105": f"on-{attempt}"})
            event = stream.next_event(1.0)
            if event is not None and event.get("kind") == "raw_dps":
                return event
    raise AssertionError("no raw_dps event")


async def test_gateway_run_with_tinytuya_inspect_and_raw_monitor(
    tmp_path: Path, server: FakeTuyaServer
) -> None:
    paths = make_paths(tmp_path)
    environ = {
        "GATEWAY_TRANSPORT": "tinytuya",
        "FRESH_DEVICE_ID": TEST_DEVICE_ID,
        "FRESH_LOCAL_KEY": TEST_LOCAL_KEY,
        "PATH": os.environ.get("PATH", ""),
    }
    output = io.StringIO()
    out = io.StringIO()
    saved: list[Path] = []
    gateway = Gateway(paths, environ, output)
    task = asyncio.create_task(gateway.run())
    try:
        await wait_until(lambda: gateway.health_document()["devices"].get(DEVICE) == "online")
        assert gateway.core is not None
        (view,) = gateway.core.snapshot()
        assert view.diagnostic_only

        code = await asyncio.to_thread(commands.inspect, cli_context(paths, out), DEVICE)
        assert code == 0
        shown = first_json(out.getvalue())
        snapshot = shown["snapshot"]
        assert snapshot["device"] == device_hash(TEST_DEVICE_ID)
        assert snapshot["protocol_version"] == "3.3"
        assert snapshot["dps"] == INITIAL_DPS
        assert shown["device"]["profile_id"] == "diagnostic-only"
        saved = list((paths.data_dir / "diagnostics").glob("snapshot-*.json"))
        assert len(saved) == 1
        assert stat.S_IMODE(saved[0].stat().st_mode) == 0o600
        assert stat.S_IMODE((paths.data_dir / "diagnostics").stat().st_mode) == 0o700

        event = await asyncio.to_thread(watch_raw_change, paths, server)
        assert set(event["changed"]) == {"105"}
        assert str(event["changed"]["105"]).startswith("on-")
    finally:
        gateway.request_stop()
        assert await asyncio.wait_for(task, 15) == 0
    log = output.getvalue()
    for text in (log, out.getvalue(), *(path.read_text(encoding="utf-8") for path in saved)):
        assert TEST_DEVICE_ID not in text
        assert TEST_LOCAL_KEY not in text
    assert "transport=tinytuya" in log
