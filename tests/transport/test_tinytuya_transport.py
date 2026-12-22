"""TinyTuyaTransport (C1) with the real ``tinytuya.Device`` and the local simulator (plan Step 2).

Scenarios T1, T1a, T2, T3, T4 and T15 of the Functional Design, NFR2.11
(the supervisor waits for the lock at most 1.2 s) and ``abandon``. Timing
tests measure real time with a tolerance of 0.5 s. A scripted device
covers the result combinations the simulator cannot produce (914 on every
version, 901). Every key and device id is a fake test value.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from gateway.observability.redaction import RedactionList
from gateway.transport import tinytuya as transport_module
from gateway.transport.base import (
    TransportAuthError,
    TransportError,
    TransportNotSentError,
    TransportTimeoutError,
)
from gateway.transport.tinytuya import TinyTuyaTransport
from gateway.transport.tinytuya_adapter import (
    SUSPECTED_HINT,
    ResultKind,
    TinyTuyaDevice,
    classify,
    classify_write,
)
from transport.fake_tuya_server import (
    TEST_DEVICE_ID,
    TEST_LOCAL_KEY,
    WRONG_LOCAL_KEY,
    FakeTuyaServer,
    Mode,
)

CALL_S = 2.0


class RecordingDevice(TinyTuyaDevice):
    """The real TinyTuya device that also records the versions it was switched to."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.versions: list[str] = []

    def use_version(self, version: str) -> None:
        self.versions.append(version)
        super().use_version(version)


def make_transport(
    server: FakeTuyaServer,
    *,
    version: str = "auto",
    key: str = TEST_LOCAL_KEY,
    call_s: float = CALL_S,
    redaction: RedactionList | None = None,
) -> tuple[TinyTuyaTransport, list[RecordingDevice]]:
    devices: list[RecordingDevice] = []

    def build(timeout: float) -> RecordingDevice:
        device = RecordingDevice(
            TEST_DEVICE_ID, "127.0.0.1", key, timeout=timeout, port=server.port
        )
        devices.append(device)
        return device

    transport = TinyTuyaTransport(
        "salon",
        "127.0.0.1",
        TEST_DEVICE_ID,
        key,
        protocol_version=version,
        transport_call_s=call_s,
        redaction=redaction,
        device_builder=build,
    )
    return transport, devices


@pytest.fixture
def server33() -> Iterator[FakeTuyaServer]:
    with FakeTuyaServer(version="3.3") as server:
        yield server


def wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        time.sleep(0.01)


# --- classification (RD-U3-1) --------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "kind"),
    [
        ({"dps": {"1": True}}, ResultKind.OK),
        ({"Err": "914", "Error": "Check device key or version"}, ResultKind.AUTH),
        ({"Err": "902", "Error": "Timeout"}, ResultKind.AUTH_SUSPECTED),
        ({"Err": "904", "Error": "Unexpected Payload"}, ResultKind.AUTH_SUSPECTED),
        (None, ResultKind.AUTH_SUSPECTED),
        ({"Err": "901", "Error": "Unable to Connect"}, ResultKind.NETWORK),
        ({"Err": "905", "Error": "Unreachable"}, ResultKind.NETWORK),
        ({"Err": "906", "Error": "Unknown State"}, ResultKind.NETWORK),
        ("garbage", ResultKind.NETWORK),
    ],
)
def test_classify_maps_every_tinytuya_result(result: object, kind: ResultKind) -> None:
    classified = classify(result)
    assert classified.kind is kind
    if isinstance(result, dict) and "Err" in result:
        assert result["Err"] in classified.message()
    assert classify_write(None).kind is ResultKind.OK
    assert classify({"Err": "902"}, tcp_connected=False).kind is ResultKind.TIMEOUT


# --- connection and versions (BR1.2, BR1.3) ---------------------------------------------


def test_t1_auto_falls_back_to_the_next_version_and_remembers_it() -> None:
    with FakeTuyaServer(version="3.4", foreign="close") as server:
        transport, devices = make_transport(server)
        transport.connect()
        assert transport.health_check().protocol_version == "3.4"
        assert devices[0].versions == ["3.3", "3.4"]
        assert transport.read_status() == {"1": True, "2": 230}
        transport.disconnect()
        transport.connect()
        assert devices[0].versions[2:] == ["3.4"]  # the detected version is tried first
        transport.disconnect()


def test_t1a_a_timeout_on_one_version_is_a_timeout_not_an_auth_error() -> None:
    with FakeTuyaServer(version="3.3", mode=Mode.SILENT) as server:
        transport, devices = make_transport(server)
        with pytest.raises(TransportTimeoutError) as caught:
            transport.connect()
        assert not isinstance(caught.value, TransportAuthError)
        assert devices[0].versions == ["3.3", "3.4", "3.5", "3.1"]
        assert transport.health_check().error_kind == "timeout"


def test_t2_wrong_key_on_34_is_an_auth_error_without_the_key() -> None:
    redaction = RedactionList()
    with FakeTuyaServer(version="3.4") as server:
        transport, _ = make_transport(
            server, version="3.4", key=WRONG_LOCAL_KEY, redaction=redaction
        )
        with pytest.raises(TransportAuthError) as caught:
            transport.connect()
    message = str(caught.value)
    assert "914" in message
    assert WRONG_LOCAL_KEY not in message
    assert TEST_DEVICE_ID not in message
    assert WRONG_LOCAL_KEY in redaction
    assert TEST_DEVICE_ID in redaction
    assert transport.health_check().error_kind == "auth"


def test_t2_wrong_key_on_33_is_an_auth_error_at_the_third_silence(
    server33: FakeTuyaServer,
) -> None:
    transport, _ = make_transport(server33, version="3.3", key=WRONG_LOCAL_KEY)
    for _ in range(2):
        with pytest.raises(TransportTimeoutError) as first:
            transport.connect()
        assert not isinstance(first.value, TransportAuthError)
    with pytest.raises(TransportAuthError) as third:
        transport.connect()
    assert SUSPECTED_HINT in str(third.value)


class ScriptedDevice:
    """A ``DeviceConnection`` whose status result depends on the protocol version."""

    def __init__(self, by_version: dict[str, object]) -> None:
        self.by_version = by_version
        self.version = "3.3"
        self.versions: list[str] = []
        self.is_open = True

    def query_status(self) -> object:
        return self.by_version.get(self.version)

    def receive(self) -> object:
        return None

    def heartbeat(self) -> object:
        return None

    def write(self, values: Any) -> object:
        return None

    def use_version(self, version: str) -> None:
        self.version = version
        self.versions.append(version)

    def set_timeout(self, seconds: float) -> None:
        pass

    def set_reconnect(self, allowed: bool) -> None:
        pass

    def frames_received(self) -> int:
        return 0

    def close(self) -> None:
        pass

    def shutdown(self) -> None:
        pass


def scripted(by_version: dict[str, object]) -> tuple[TinyTuyaTransport, ScriptedDevice]:
    device = ScriptedDevice(by_version)
    transport = TinyTuyaTransport(
        "salon", "192.0.2.10", "test-id", "test-key", device_builder=lambda _: device
    )
    return transport, device


def test_t2_914_on_every_version_and_901_stops_at_once() -> None:
    auth = {"Err": "914", "Error": "Check device key or version"}
    transport, _ = scripted(dict.fromkeys(("3.3", "3.4", "3.5", "3.1"), auth))
    with pytest.raises(TransportAuthError, match=r"914.*every protocol version"):
        transport.connect()
    transport, device = scripted({"3.3": {"Err": "901", "Error": "Unable to Connect"}})
    with pytest.raises(TransportError, match="901") as caught:
        transport.connect()
    assert not isinstance(caught.value, TransportTimeoutError)
    assert device.versions == ["3.3"]


@pytest.mark.parametrize("version", ["3.3", "auto"])
def test_a_network_result_breaks_the_series_of_silences(version: str) -> None:
    """Silence, silence, 905, silence: a timeout, never ``TransportAuthError`` (RD-U3-1)."""
    silent: dict[str, object] = {}
    unreachable: dict[str, object] = {"3.3": {"Err": "905", "Error": "Network Error"}}
    device = ScriptedDevice(silent)
    transport = TinyTuyaTransport(
        "salon",
        "192.0.2.10",
        "test-id",
        "test-key",
        protocol_version=version,
        device_builder=lambda _: device,
    )
    for _ in range(2):
        with pytest.raises(TransportTimeoutError):
            transport.connect()
    assert transport.suspicion.count == 2
    device.by_version = unreachable
    with pytest.raises(TransportError, match="905") as network:
        transport.connect()
    assert not isinstance(network.value, TransportTimeoutError | TransportAuthError)
    assert transport.suspicion.count == 0
    device.by_version = silent
    with pytest.raises(TransportTimeoutError) as after:
        transport.connect()
    assert not isinstance(after.value, TransportAuthError)
    assert transport.suspicion.count == 1


def test_t3_timeout_of_a_silent_device_within_transport_call_s(
    server33: FakeTuyaServer,
) -> None:
    transport, _ = make_transport(server33, version="3.3")
    transport.connect()
    server33.mode = Mode.SILENT
    started = time.monotonic()
    with pytest.raises(TransportTimeoutError):
        transport.read_status()
    assert time.monotonic() - started <= CALL_S
    server33.mode = Mode.ANSWER
    assert transport.read_status() == {"1": True, "2": 230}  # a good read resets the count
    assert transport.suspicion.count == 0
    transport.disconnect()


def test_t15_version_detection_time_with_a_timeout_on_33() -> None:
    with FakeTuyaServer(version="3.4") as server:  # 3.3 frames are ignored: a timeout
        transport, _ = make_transport(server)
        started = time.monotonic()
        transport.connect()
        elapsed = time.monotonic() - started
        assert transport.health_check().protocol_version == "3.4"
        assert elapsed <= 1.5 * CALL_S + 0.5
        transport.disconnect()


# --- reads, writes and monitoring (BR1.4, BR1.6) -----------------------------------------


def test_write_and_read_raw_dps(server33: FakeTuyaServer) -> None:
    transport, _ = make_transport(server33, version="3.3")
    transport.connect()
    transport.write_dps({"1": False, "2": 240})
    assert server33.writes == [{"1": False, "2": 240}]
    assert transport.read_status() == {"1": False, "2": 240}
    with pytest.raises(TransportError, match="not connected"):
        transport.disconnect()
        transport.read_status()


def test_t4_monitoring_delivers_frames_and_skips_a_damaged_one(
    server33: FakeTuyaServer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="gateway.transport.tinytuya")
    transport, _ = make_transport(server33, version="3.3")
    transport.connect()
    received: list[dict[str, Any]] = []
    transport.start_monitoring(received.append)
    wait_until(lambda: server33.open_connections() == 1)
    server33.push({"3": 25})
    wait_until(lambda: {"3": 25} in received)
    server33.push_damaged()
    wait_until(lambda: "monitor frame skipped device=salon code=900" in caplog.text)
    server33.push({"4": "cold"})
    wait_until(lambda: {"4": "cold"} in received)
    started = time.monotonic()
    transport.stop_monitoring()
    assert time.monotonic() - started <= 2.0
    transport.disconnect()


def test_dropped_connection_and_silence_end_monitoring(
    server33: FakeTuyaServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_module, "HEARTBEAT_S", 0.2)
    monkeypatch.setattr(transport_module, "SILENCE_S", 1.0)
    transport, _ = make_transport(server33, version="3.3")
    transport.connect()
    transport.start_monitoring(lambda _: None)
    wait_until(lambda: 9 in server33.commands)  # heartbeat sent
    server33.mode = Mode.SILENT
    wait_until(lambda: transport.health_check().error_kind == "network", timeout=4)
    with pytest.raises(TransportError, match="connection lost"):
        transport.read_status()
    server33.mode = Mode.ANSWER
    transport.reconnect()
    transport.start_monitoring(lambda _: None)
    server33.drop_connections()
    wait_until(lambda: transport.health_check().error_kind == "network")
    with pytest.raises(TransportError, match="connection lost"):
        transport.read_status()
    transport.disconnect()


def test_lost_connection_is_reported_once_and_the_write_was_not_sent(
    server33: FakeTuyaServer,
) -> None:
    transport, _ = make_transport(server33, version="3.3")
    transport.connect()
    lost: list[str] = []
    transport.start_monitoring(lambda _: None, lambda: lost.append("lost"))
    before = dict(server33.dps)
    server33.drop_connections()
    wait_until(lambda: bool(lost))
    with pytest.raises(TransportNotSentError, match="connection lost"):
        transport.write_dps({"1": True})
    with pytest.raises(TransportNotSentError, match="not connected"):
        transport.write_dps({"1": True})
    assert server33.dps == before
    transport.disconnect()
    assert lost == ["lost"]


def test_nfr2_11_supervisor_waits_for_the_lock_at_most_1_2_s(server33: FakeTuyaServer) -> None:
    transport, _ = make_transport(server33, version="3.3", call_s=5.0)
    transport.connect()
    transport.start_monitoring(lambda _: None)
    time.sleep(0.3)
    durations = []
    for _ in range(5):
        started = time.monotonic()
        transport.read_status()
        durations.append(time.monotonic() - started)
        time.sleep(0.05)
    assert max(durations) <= 1.2
    transport.disconnect()


def test_abandon_breaks_a_running_receive(server33: FakeTuyaServer) -> None:
    transport, _ = make_transport(server33, version="3.3", call_s=20.0)  # q = 4 s
    transport.connect()
    server33.mode = Mode.SILENT
    errors: list[BaseException] = []

    def call() -> None:
        try:
            transport.read_status()
        except TransportError as error:
            errors.append(error)

    worker = threading.Thread(target=call)
    started = time.monotonic()
    worker.start()
    time.sleep(0.3)
    transport.abandon()
    worker.join(2.0)
    assert not worker.is_alive()
    assert time.monotonic() - started < 2.0
    assert errors
    with pytest.raises(TransportError, match="abandoned"):
        transport.read_status()
