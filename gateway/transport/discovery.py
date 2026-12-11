"""Discovery of Tuya devices by their UDP broadcasts (BR1.9; C1 ``discover``).

``discover`` listens on UDP ports 6666, 6667 and 7000 for ``timeout_s``
seconds and sends nothing to any device. Every packet that decodes to a JSON
object with a device id becomes one ``DiscoveredDevice``: the address, the
protocol version, the product key and ``device_id_hash`` (``dev-`` and 8
characters of SHA-256). The full device_id never leaves this module. No
answer gives an empty list.

Normal work never uses discovery (BR1.5): the gateway connects to the
address from the configuration. Discovery runs only on request of the CLI
(C5 ``discover``), in a worker thread of the core, one at a time. It needs
``network_mode: host`` to see broadcasts of the local network.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import select
import socket
import time
from collections.abc import Callable, Iterable, Sequence

from gateway.transport.base import DiscoveredDevice, TransportError, device_hash
from gateway.transport.tinytuya_adapter import decode_broadcast

LOG = logging.getLogger("gateway.transport.discovery")

DISCOVERY_PORTS = (6666, 6667, 7000)
MAX_PACKET = 4096
UNKNOWN_VERSION = "unknown"


def _address(value: object, sender: str) -> str:
    if isinstance(value, str):
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
    return sender


def parse_broadcast(data: bytes, sender: str) -> DiscoveredDevice | None:
    """One broadcast as ``DiscoveredDevice``; ``None`` when it is not a Tuya announcement."""
    text = decode_broadcast(data)
    if text is None:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    tuya_id = payload.get("gwId") or payload.get("devId")
    if not isinstance(tuya_id, str) or not tuya_id:
        return None
    version = payload.get("version")
    product_key = payload.get("productKey")
    return DiscoveredDevice(
        address=_address(payload.get("ip"), sender),
        protocol_version=str(version) if version else UNKNOWN_VERSION,
        product_key=product_key if isinstance(product_key, str) and product_key else None,
        device_id_hash=device_hash(tuya_id),
    )


def open_listeners(ports: Iterable[int] = DISCOVERY_PORTS, host: str = "") -> list[socket.socket]:
    """UDP sockets bound to ``ports``; a port that cannot be bound is skipped with a warning."""
    listeners: list[socket.socket] = []
    for port in ports:
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            listener.bind((host, port))
        except OSError as error:
            listener.close()
            LOG.warning("discovery port unavailable port=%d error=%s", port, error.strerror)
            continue
        listener.setblocking(False)
        listeners.append(listener)
    if not listeners:
        raise TransportError("no discovery port could be opened")
    return listeners


def collect(
    listeners: Sequence[socket.socket],
    timeout_s: float,
    now: Callable[[], float] = time.monotonic,
) -> list[DiscoveredDevice]:
    """Read broadcasts until ``timeout_s`` passes; one entry per device, sorted by address."""
    found: dict[str, DiscoveredDevice] = {}
    deadline = now() + timeout_s
    while (remaining := deadline - now()) > 0:
        ready, _, _ = select.select(list(listeners), [], [], remaining)
        for listener in ready:
            with contextlib.suppress(BlockingIOError, InterruptedError):
                data, sender = listener.recvfrom(MAX_PACKET)
                device = parse_broadcast(data, str(sender[0]))
                if device is not None:
                    found[device.device_id_hash] = device
    return sorted(found.values(), key=lambda device: (device.address, device.device_id_hash))


def discover(timeout_s: float, ports: Iterable[int] = DISCOVERY_PORTS) -> list[DiscoveredDevice]:
    """Listen for broadcasts on ``ports`` for ``timeout_s`` seconds (BR1.9)."""
    listeners = open_listeners(ports)
    try:
        devices = collect(listeners, timeout_s)
    finally:
        for listener in listeners:
            listener.close()
    LOG.info("discovery finished devices=%d timeout_s=%.1f", len(devices), timeout_s)
    return devices
