"""Tests for FakeTuyaTransport, the factory and the fake control socket (plan Step 16)."""

from __future__ import annotations

import asyncio
import json
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

from gateway.registry.config import DeviceConfig, SecretSource, TransportKind
from gateway.secrets.env import DeviceSecrets
from gateway.transport.base import (
    DiscoveredDevice,
    TransportAuthError,
    TransportError,
    TransportTimeoutError,
)
from gateway.transport.factory import TransportFactory, TransportUnavailableError
from gateway.transport.fake import (
    INITIAL_DPS,
    FailureMode,
    FakeControlServer,
    FakeDevice,
    FakeTuyaTransport,
)
from gateway.transport.tinytuya import TinyTuyaTransport


class Changes:
    """Collects on_change calls from the timer thread."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.event = threading.Event()

    def __call__(self, dps: dict[str, Any]) -> None:
        self.calls.append(dps)
        self.event.set()


def connected(delay: float = 0.05, mode: FailureMode = FailureMode.NONE) -> FakeTuyaTransport:
    transport = FakeTuyaTransport(FakeDevice("test-sim", confirm_delay=delay))
    transport.connect()
    transport.set_failure_mode(mode)
    return transport


def test_write_changes_dps_after_delay_and_reports_it() -> None:
    transport = connected(delay=0.05)
    changes = Changes()
    transport.start_monitoring(changes)
    transport.write_dps({"1": True, "2": 20})
    assert transport.read_status()["1"] is False  # not yet confirmed
    assert changes.event.wait(2)
    assert changes.calls == [{"1": True, "2": 20}]
    assert transport.read_status() == {**INITIAL_DPS, "1": True, "2": 20}
    assert [write.values for write in transport.recorded_writes()] == [{"1": True, "2": 20}]


def test_write_dp_is_a_single_value_write() -> None:
    transport = connected(delay=0.0)
    changes = Changes()
    transport.start_monitoring(changes)
    transport.write_dp("2", 22)
    assert changes.event.wait(2)
    assert transport.read_status()["2"] == 22


def test_drop_writes_records_but_never_applies() -> None:
    transport = connected(delay=0.0, mode=FailureMode.DROP_WRITES)
    changes = Changes()
    transport.start_monitoring(changes)
    transport.write_dps({"1": True})
    assert not changes.event.wait(0.2)
    assert transport.read_status()["1"] is False
    assert len(transport.recorded_writes()) == 1


def test_no_response_and_auth_error() -> None:
    timeout = FakeTuyaTransport(FakeDevice("a", failure_mode=FailureMode.NO_RESPONSE))
    with pytest.raises(TransportTimeoutError):
        timeout.connect()
    assert timeout.health_check().error_kind == "timeout"
    auth = FakeTuyaTransport(FakeDevice("b", failure_mode=FailureMode.AUTH_ERROR))
    with pytest.raises(TransportAuthError):
        auth.connect()
    assert auth.health_check().error_kind == "auth"
    running = connected(mode=FailureMode.NO_RESPONSE)
    with pytest.raises(TransportTimeoutError):
        running.read_status()
    with pytest.raises(TransportTimeoutError):
        running.write_dps({"1": True})


def test_inject_external_change_reports_without_write() -> None:
    transport = connected()
    changes = Changes()
    transport.start_monitoring(changes)
    transport.inject_external_change({"2": 18})
    assert changes.calls == [{"2": 18}]
    assert transport.read_status()["2"] == 18
    assert transport.recorded_writes() == []


def test_methods_that_must_not_raise_and_lifecycle() -> None:
    transport = FakeTuyaTransport(FakeDevice("c"))
    transport.disconnect()
    transport.stop_monitoring()
    assert transport.health_check().ok is False
    with pytest.raises(TransportError, match="not connected"):
        transport.read_status()
    with pytest.raises(TransportError):
        transport.start_monitoring(Changes())
    transport.reconnect()
    assert transport.health_check().ok is True
    assert transport.discover(0.1) == []
    found = DiscoveredDevice("192.0.2.1", "3.3", None, "abc123")
    assert FakeTuyaTransport(FakeDevice("d"), [found]).discover(0.1) == [found]


def test_disconnect_cancels_pending_confirmation() -> None:
    transport = connected(delay=0.2)
    changes = Changes()
    transport.start_monitoring(changes)
    transport.write_dps({"1": True})
    transport.disconnect()
    assert not changes.event.wait(0.4)
    assert transport.device.dps["1"] is False


def test_failing_callback_does_not_break_the_transport(caplog: pytest.LogCaptureFixture) -> None:
    transport = connected()

    def broken(dps: dict[str, Any]) -> None:
        raise RuntimeError("boom")

    transport.start_monitoring(broken)
    transport.inject_external_change({"1": True})
    assert "on_change callback failed" in caplog.text
    assert transport.read_status()["1"] is True


def make_device() -> DeviceConfig:
    return DeviceConfig("test-sim", "Sim", "test-sim-ac", "192.0.2.10", SecretSource("A", "B"))


def test_factory_creates_fakes_and_needs_secrets_for_tinytuya() -> None:
    fake_factory = TransportFactory(TransportKind.FAKE)
    transport = fake_factory.create(make_device(), None)
    assert isinstance(transport, FakeTuyaTransport)
    assert fake_factory.fakes == {"test-sim": transport}
    with pytest.raises(TransportUnavailableError) as caught:
        TransportFactory(TransportKind.TINYTUYA).create(make_device(), None)
    assert "device_id and local_key for GATEWAY_TRANSPORT=tinytuya" in str(caught.value)
    real = TransportFactory(TransportKind.TINYTUYA).create(
        make_device(), DeviceSecrets("test-tuya-id", "test-local-key01")
    )
    assert isinstance(real, TinyTuyaTransport)
    assert "test-local-key01" not in repr(real)


async def test_control_socket_sets_mode_injects_and_lists_writes(tmp_path: Path) -> None:
    transport = connected(delay=0.0)
    server = FakeControlServer(tmp_path / "fake.sock", {"test-sim": transport})
    await server.start()
    assert stat.S_IMODE((tmp_path / "fake.sock").stat().st_mode) == 0o600
    reader, writer = await asyncio.open_unix_connection(str(tmp_path / "fake.sock"))

    async def ask(request: object) -> Any:
        writer.write((json.dumps(request) + "\n").encode())
        await writer.drain()
        return json.loads(await reader.readline())

    mode = {"action": "set_failure_mode", "device_id": "test-sim", "failure_mode": "drop_writes"}
    assert await ask(mode) == {"ok": True}
    assert transport.device.failure_mode is FailureMode.DROP_WRITES
    inject = {"action": "inject_external_change", "device_id": "test-sim", "dps": {"2": 19}}
    assert await ask(inject) == {"ok": True}
    transport.write_dps({"1": True})
    answer = await ask({"action": "writes", "device_id": "test-sim"})
    assert answer["writes"][0]["values"] == {"1": True}
    assert (await ask({"action": "nope", "device_id": "test-sim"}))["ok"] is False
    assert (await ask({"action": "writes", "device_id": "unknown"}))["error"] == "KeyError"
    writer.close()
    await writer.wait_closed()
    await server.close()
    assert not (tmp_path / "fake.sock").exists()
