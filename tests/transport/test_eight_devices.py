"""Eight TinyTuya transports against eight simulated devices (NFR10.7, RD-U3-4).

Each instance has its own socket, lock and monitoring thread. One device
stops answering; commands to the other seven must not be delayed by more
than 1 s. Real ``tinytuya.Device`` objects, fake keys and local ports only.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from gateway.transport.base import TransportTimeoutError
from gateway.transport.tinytuya import TinyTuyaTransport
from transport.fake_tuya_server import TEST_DEVICE_ID, TEST_LOCAL_KEY, FakeTuyaServer, Mode

DEVICES = 8
CALL_S = 5.0


@pytest.fixture
def fleet() -> Iterator[list[tuple[FakeTuyaServer, TinyTuyaTransport]]]:
    servers = [FakeTuyaServer(version="3.3", dps={"1": True, "2": 200 + i}) for i in range(DEVICES)]
    pairs = []
    for index, server in enumerate(servers):
        server.start()
        transport = TinyTuyaTransport(
            f"device-{index}",
            "127.0.0.1",
            TEST_DEVICE_ID,
            TEST_LOCAL_KEY,
            protocol_version="3.3",
            transport_call_s=CALL_S,
            port=server.port,
        )
        transport.connect()
        pairs.append((server, transport))
    yield pairs
    for server, transport in pairs:
        transport.disconnect()
        server.stop()


def test_a_silent_device_does_not_delay_the_others(
    fleet: list[tuple[FakeTuyaServer, TinyTuyaTransport]],
) -> None:
    fleet[0][0].mode = Mode.SILENT
    durations: dict[int, float] = {}
    errors: dict[int, BaseException] = {}

    def work(index: int, transport: TinyTuyaTransport) -> None:
        started = time.monotonic()
        try:
            for value in (21, 22, 23):
                transport.write_dps({"2": value * 10})
                transport.read_status()
        except TransportTimeoutError as error:
            errors[index] = error
        durations[index] = time.monotonic() - started

    threads = [
        threading.Thread(target=work, args=(index, transport))
        for index, (_, transport) in enumerate(fleet)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert set(errors) == {0}
    healthy = [durations[index] for index in range(1, DEVICES)]
    assert max(healthy) <= 1.0
    assert all(server.dps["2"] == 230 for server, _ in fleet[1:])


def test_every_instance_has_its_own_monitoring_thread(
    fleet: list[tuple[FakeTuyaServer, TinyTuyaTransport]],
) -> None:
    received: dict[int, list[dict[str, Any]]] = {index: [] for index in range(DEVICES)}
    for index, (_, transport) in enumerate(fleet):
        transport.start_monitoring(received[index].append)
    names = {thread.name for thread in threading.enumerate()}
    assert {f"tuya-monitor-device-{index}" for index in range(DEVICES)} <= names
    fleet[3][0].push({"5": "low"})
    deadline = time.monotonic() + 3
    while {"5": "low"} not in received[3] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert received[3] == [{"5": "low"}]
    assert all(not received[index] for index in range(DEVICES) if index != 3)


def test_monitoring_of_a_silent_device_does_not_block_the_others(
    fleet: list[tuple[FakeTuyaServer, TinyTuyaTransport]],
) -> None:
    for _, transport in fleet:
        transport.start_monitoring(lambda _: None)
    fleet[0][0].mode = Mode.SILENT
    time.sleep(0.3)
    for _, transport in fleet[1:]:
        started = time.monotonic()
        assert transport.read_status()["1"] is True
        assert time.monotonic() - started <= 1.0
