"""Discovery of Tuya devices by their UDP broadcasts (BR1.9; C1 ``discover``).

``discover`` listens on UDP ports 6666, 6667 and 7000 for ``timeout_s``
seconds. Devices with protocol 3.5 announce themselves only when asked, so a
short question goes to the broadcast address of every network of this host,
at the start and every ``ASK_INTERVAL_S`` seconds. It is no command: no device
changes anything. Every packet that decodes to a JSON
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
import fcntl
import ipaddress
import json
import logging
import select
import socket
import struct
import time
from collections.abc import Callable, Iterable, Sequence

from gateway.transport.base import DiscoveredDevice, TransportError, device_hash
from gateway.transport.tinytuya_adapter import decode_broadcast, discovery_request

LOG = logging.getLogger("gateway.transport.discovery")

DISCOVERY_PORTS = (6666, 6667, 7000)
MAX_PACKET = 4096
UNKNOWN_VERSION = "unknown"
ASK_PORT = 7000
ASK_INTERVAL_S = 2.0  # three questions in the 6 s search of the panel: UDP may lose one
# Linux: the IPv4 address and the broadcast address of an interface.
SIOCGIFADDR = 0x8915
SIOCGIFBRDADDR = 0x8919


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


def broadcast_networks() -> list[tuple[str, str]]:
    """(own address, broadcast address) of every IPv4 network of this host."""
    networks: list[tuple[str, str]] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for _, name in socket.if_nameindex():
            request = struct.pack("256s", name.encode())
            try:
                own, broadcast = (
                    socket.inet_ntoa(fcntl.ioctl(probe.fileno(), code, request)[20:24])
                    for code in (SIOCGIFADDR, SIOCGIFBRDADDR)
                )
            except OSError:
                continue  # no IPv4 address
            if any(socket.inet_aton(broadcast)) and broadcast != own:  # not loopback, not a tunnel
                networks.append((own, broadcast))
    return networks


def ask(networks: Iterable[tuple[str, str]], port: int = ASK_PORT) -> None:
    """One question per network; a network that refuses it is skipped with a warning."""
    for own, broadcast in networks:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sender.bind((own, 0))
                sender.sendto(discovery_request(own), (broadcast, port))
        except OSError as error:
            LOG.warning("discovery question not sent error=%s", error.strerror)


def collect(
    listeners: Sequence[socket.socket],
    timeout_s: float,
    now: Callable[[], float] = time.monotonic,
    question: Callable[[], None] | None = None,
) -> list[DiscoveredDevice]:
    """Read broadcasts until ``timeout_s`` passes; one entry per device, sorted by address.

    ``question`` is called at the start and every ``ASK_INTERVAL_S`` seconds.
    """
    found: dict[str, DiscoveredDevice] = {}
    next_question = now()
    deadline = next_question + timeout_s
    while (remaining := deadline - now()) > 0:
        if question is not None:
            if now() >= next_question:
                question()
                next_question = now() + ASK_INTERVAL_S
            remaining = min(remaining, max(0.0, next_question - now()))
        ready, _, _ = select.select(list(listeners), [], [], remaining)
        for listener in ready:
            with contextlib.suppress(BlockingIOError, InterruptedError):
                data, sender = listener.recvfrom(MAX_PACKET)
                device = parse_broadcast(data, str(sender[0]))
                if device is not None:
                    found[device.device_id_hash] = device
    return sorted(found.values(), key=lambda device: (device.address, device.device_id_hash))


def discover(timeout_s: float, ports: Iterable[int] = DISCOVERY_PORTS) -> list[DiscoveredDevice]:
    """Ask and listen for broadcasts on ``ports`` for ``timeout_s`` seconds (BR1.9)."""
    listeners = open_listeners(ports)
    try:
        networks = broadcast_networks()
        devices = collect(listeners, timeout_s, question=lambda: ask(networks))
    finally:
        for listener in listeners:
            listener.close()
    LOG.info("discovery finished devices=%d timeout_s=%.1f", len(devices), timeout_s)
    return devices
