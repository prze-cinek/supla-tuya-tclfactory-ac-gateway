"""Discovery of Tuya broadcasts (plan Step 3; BR1.9).

Broadcasts are built with TinyTuya's own packing and the UDP key and sent
to listeners on ``127.0.0.1``. The device ids are fake test values; the
result carries only their hash. Documentation addresses (192.0.2.0/24).
"""

from __future__ import annotations

import json
import socket
import struct
import time
from collections.abc import Iterator
from typing import Any, cast

import pytest
import tinytuya

from gateway.transport import discovery
from gateway.transport.base import DiscoveredDevice, TransportError, device_hash
from gateway.transport.discovery import (
    ask,
    broadcast_networks,
    collect,
    open_listeners,
    parse_broadcast,
)
from gateway.transport.tinytuya_adapter import decode_broadcast

FAKE_ID = "test-discovery-device-1"


def broadcast(payload: dict[str, Any], *, encrypted: bool = True) -> bytes:
    raw = json.dumps(payload).encode("utf-8")
    body = tinytuya.encrypt(raw, tinytuya.udpkey) if encrypted else raw
    message = tinytuya.TuyaMessage(0, 0x13, 0, struct.pack(">I", 0) + body, 0, True, 0x55AA, None)
    return cast("bytes", tinytuya.pack_message(message))


ANNOUNCEMENT = {"ip": "192.0.2.20", "gwId": FAKE_ID, "productKey": "testproduct", "version": "3.3"}


@pytest.fixture
def listeners() -> Iterator[list[socket.socket]]:
    opened = open_listeners((0, 0, 0), host="127.0.0.1")
    yield opened
    for listener in opened:
        listener.close()


def send(listener: socket.socket, data: bytes) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(data, listener.getsockname())


def test_an_encrypted_33_announcement_gives_a_hash_and_no_device_id() -> None:
    device = parse_broadcast(broadcast(ANNOUNCEMENT), "192.0.2.99")
    assert device == DiscoveredDevice("192.0.2.20", "3.3", "testproduct", device_hash(FAKE_ID))
    assert device is not None
    assert device.device_id_hash.startswith("dev-")
    assert len(device.device_id_hash) == 12
    assert FAKE_ID not in json.dumps(device.to_dict())


def test_a_plain_31_announcement_and_garbage() -> None:
    plain = {"gwId": FAKE_ID, "version": "3.1", "ip": "not an address"}
    device = parse_broadcast(broadcast(plain, encrypted=False), "192.0.2.30")
    assert device is not None
    assert (device.address, device.protocol_version, device.product_key) == (
        "192.0.2.30",
        "3.1",
        None,
    )
    assert parse_broadcast(b"garbage that is no tuya frame", "192.0.2.30") is None
    assert parse_broadcast(broadcast({"ip": "192.0.2.31"}), "192.0.2.31") is None  # no id


def test_collect_listens_on_every_port_and_merges_repeats(
    listeners: list[socket.socket],
) -> None:
    other = {**ANNOUNCEMENT, "ip": "192.0.2.21", "gwId": "test-discovery-device-2"}
    send(listeners[0], broadcast(ANNOUNCEMENT))
    send(listeners[1], broadcast(ANNOUNCEMENT))  # the same device on another port
    send(listeners[2], broadcast(other))
    devices = collect(listeners, 0.5)
    assert [device.address for device in devices] == ["192.0.2.20", "192.0.2.21"]
    assert {device.device_id_hash for device in devices} == {
        device_hash(FAKE_ID),
        device_hash("test-discovery-device-2"),
    }


def test_no_answer_gives_an_empty_list_in_time(listeners: list[socket.socket]) -> None:
    started = time.monotonic()
    assert collect(listeners, 0.3) == []
    assert 0.25 <= time.monotonic() - started <= 0.8


def test_a_35_device_that_waits_for_the_question_is_found(
    listeners: list[socket.socket],
) -> None:
    """The device answers the question only; the question itself is not a device."""
    asked = {**ANNOUNCEMENT, "version": "3.5"}

    def question() -> None:
        port = listeners[2].getsockname()[1]
        ask([("127.0.0.1", "127.0.0.1")], port)
        data, _ = listeners[2].recvfrom(4096)
        listeners[2].sendto(data, listeners[1].getsockname())  # our own broadcast comes back
        assert json.loads(decode_broadcast(data) or "") == {"from": "app", "ip": "127.0.0.1"}
        send(listeners[2], broadcast(asked))

    devices = collect(listeners, 0.3, question=question)
    assert [(device.address, device.protocol_version) for device in devices] == [
        ("192.0.2.20", "3.5")
    ]


def test_the_question_is_repeated(
    listeners: list[socket.socket], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(discovery, "ASK_INTERVAL_S", 0.1)
    asked: list[float] = []
    collect(listeners, 0.35, question=lambda: asked.append(time.monotonic()))
    assert 2 <= len(asked) <= 4


def test_a_network_that_refuses_the_question_is_skipped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ask([("192.0.2.1", "192.0.2.255")])  # not an address of this host
    assert "discovery question not sent" in caplog.text
    assert "192.0.2" not in caplog.text


def test_the_networks_of_this_host_have_a_broadcast_address() -> None:
    for own, broadcast_address in broadcast_networks():
        assert not own.startswith("127.")
        assert own != broadcast_address


def test_no_port_at_all_is_a_transport_error() -> None:
    with pytest.raises(TransportError, match="no discovery port"):
        open_listeners((6666,), host="192.0.2.1")  # not an address of this host
