"""The only module of the gateway that imports TinyTuya 1.21.1 (SD-U3-7; PD-U3-1, RD-U3-1).

``TinyTuyaDevice`` wraps one ``tinytuya.Device`` behind the small typed
surface ``DeviceConnection`` the transport uses. Settings (PD-U3-1): a
persistent socket, one connection attempt (``connection_retry_limit=1``,
``connection_retry_delay=0``) and no re-send of a payload
(``send_retry_limit=0``); the supervisor in U4 retries with backoff.
TinyTuya's debug mode is never switched on.

TinyTuya does not raise for device errors: it returns a dictionary with
``Err`` (a code as text) or ``None``. ``classify`` maps every result to one
class of RD-U3-1:

| TinyTuya result | class |
|---|---|
| dictionary with ``dps`` | ``OK`` |
| ``Err == '914'`` (wrong or empty key, failed 3.4/3.5 negotiation) | ``AUTH`` |
| ``None``, ``'902'`` or ``'904'`` after a TCP connection | ``AUTH_SUSPECTED`` |
| ``'901'``, ``'905'`` (no TCP connection) | ``NETWORK`` |
| any other code | ``NETWORK``, with the code in the message |

On protocol 3.3 a wrong ``local_key`` does not give 914: the device accepts
TCP and stays silent or closes the connection. ``SuspicionCounter`` counts
such results; the third in a row is reported as an authentication error
with ``SUSPECTED_HINT``. A ``NETWORK`` result breaks the series.

``decode_broadcast`` decodes one UDP discovery packet for
``gateway.transport.discovery`` and ``discovery_request`` builds the question
protocol 3.5 devices wait for. Nothing here keeps or prints the key or
the device_id; ``Payload`` of a TinyTuya error is never used.
"""

from __future__ import annotations

import contextlib
import json
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

import tinytuya

TINYTUYA_VERSION = str(tinytuya.__version__)
TCP_PORT = 6668
CANDIDATE_VERSIONS = ("3.3", "3.4", "3.5", "3.1")
"""Order of the version probe after the last detected version (BR1.2; 3.3 first: FACT)."""

AUTH_CODE = "914"
NO_TCP_CODES = frozenset({"901", "905"})
SUSPECTED_CODES = frozenset({"902", "904"})
AUTH_SUSPECTED_LIMIT = 3
SUSPECTED_HINT = (
    "device accepts TCP but does not answer to the key: check local_key or protocol_version"
)


def probe_timeout(transport_call_s: float) -> float:
    """Limit of one socket operation while probing versions: min(1 s, T/10) (PD-U3-1)."""
    return min(1.0, transport_call_s / 10)


def call_timeout(transport_call_s: float) -> float:
    """Limit of one socket operation in normal work: max(0.5 s, T/5) (PD-U3-1)."""
    return max(0.5, transport_call_s / 5)


class DeviceConnection(Protocol):
    """What the transport needs from one TinyTuya device object."""

    def query_status(self) -> object: ...

    def receive(self) -> object: ...

    def heartbeat(self) -> object: ...

    def write(self, values: Mapping[str, Any]) -> object: ...

    def use_version(self, version: str) -> None: ...

    def set_timeout(self, seconds: float) -> None: ...

    def set_reconnect(self, allowed: bool) -> None: ...

    @property
    def is_open(self) -> bool: ...

    def frames_received(self) -> int: ...

    def close(self) -> None: ...

    def shutdown(self) -> None: ...


class TinyTuyaDevice:
    """``DeviceConnection`` on a real ``tinytuya.Device`` (persistent socket, no retries)."""

    def __init__(
        self,
        tuya_device_id: str,
        address: str,
        local_key: str,
        *,
        timeout: float,
        port: int = TCP_PORT,
    ) -> None:
        self._device = tinytuya.Device(
            tuya_device_id,
            address=address,
            local_key=local_key,
            version=3.3,
            connection_timeout=timeout,
            persist=True,
            connection_retry_limit=1,
            connection_retry_delay=0,
            send_retry_limit=0,
            port=port,
        )

    def __repr__(self) -> str:  # TinyTuya's own repr prints the local key
        return "TinyTuyaDevice()"

    def query_status(self) -> object:
        return self._device.status()

    def receive(self) -> object:
        return self._device.receive()

    def heartbeat(self) -> object:
        return self._device.heartbeat(nowait=True)

    def write(self, values: Mapping[str, Any]) -> object:
        return self._device.set_multiple_values(dict(values))

    def use_version(self, version: str) -> None:
        """Close the socket (3.4/3.5 negotiate per socket) and switch the protocol version."""
        self._device.close()
        self._device.set_version(float(version))

    def set_timeout(self, seconds: float) -> None:
        self._device.set_socketTimeout(seconds)

    def set_reconnect(self, allowed: bool) -> None:
        """One connection attempt (supervisor) or none (monitoring, abandon) (RD-U3-2)."""
        self._device.set_socketRetryLimit(1 if allowed else 0)

    @property
    def is_open(self) -> bool:
        return self._device.socket is not None

    def frames_received(self) -> int:
        """Frames the last call read, empty acknowledgements and heartbeats included."""
        received = self._device.raw_recv
        return len(received) if isinstance(received, list) else 0

    def close(self) -> None:
        self._device.close()

    def shutdown(self) -> None:
        """Break a ``recv`` running on another thread: ``shutdown`` first, then ``close``."""
        sock = self._device.socket
        if sock is None:
            return
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            sock.close()


class ResultKind(StrEnum):
    OK = "ok"
    AUTH = "auth"
    AUTH_SUSPECTED = "auth_suspected"
    TIMEOUT = "timeout"
    NETWORK = "network"


@dataclass(frozen=True)
class Classified:
    """One TinyTuya result in a class of RD-U3-1; ``dps`` only for ``OK`` with data."""

    kind: ResultKind
    code: str | None = None
    description: str | None = None
    dps: dict[str, Any] | None = None

    @property
    def tcp_connected(self) -> bool:
        return self.code not in NO_TCP_CODES

    def message(self) -> str:
        """Code and description of TinyTuya; never the key, the device_id or ``Payload``."""
        if self.code is None:
            return f"tinytuya: {self.description or 'no answer from the device'}"
        return f"tinytuya error {self.code}: {self.description or 'unknown error'}"


def _error(result: Mapping[str, Any], tcp_connected: bool) -> Classified:
    code = str(result["Err"])
    description = str(result.get("Error") or "")
    if code == AUTH_CODE:
        return Classified(ResultKind.AUTH, code, description)
    if code in NO_TCP_CODES:
        return Classified(ResultKind.NETWORK, code, description)
    if code in SUSPECTED_CODES:
        kind = ResultKind.AUTH_SUSPECTED if tcp_connected else ResultKind.TIMEOUT
        return Classified(kind, code, description)
    return Classified(ResultKind.NETWORK, code, description)


def classify(result: object, *, tcp_connected: bool = True) -> Classified:
    """Class of a status or receive result (RD-U3-1)."""
    if result is None:
        kind = ResultKind.AUTH_SUSPECTED if tcp_connected else ResultKind.TIMEOUT
        return Classified(kind, None, "no answer from the device")
    if not isinstance(result, Mapping):
        return Classified(ResultKind.NETWORK, None, "unexpected answer type")
    if "Err" in result:
        return _error(result, tcp_connected)
    dps = result.get("dps")
    if isinstance(dps, Mapping):
        return Classified(ResultKind.OK, dps={str(key): value for key, value in dps.items()})
    return Classified(ResultKind.AUTH_SUSPECTED, None, "answer without DPS")


def classify_write(result: object) -> Classified:
    """Class of a write result: an empty acknowledgement (``None``) is a success."""
    if result is None:
        return Classified(ResultKind.OK)
    if isinstance(result, Mapping) and "Err" not in result:
        dps = result.get("dps")
        if isinstance(dps, Mapping):
            return Classified(ResultKind.OK, dps={str(key): value for key, value in dps.items()})
        return Classified(ResultKind.OK)
    return classify(result)


class SuspicionCounter:
    """Consecutive ``AUTH_SUSPECTED`` results of one transport instance (RD-U3-1).

    A successful read (``OK``) and a ``NETWORK`` result (901, 905: the device
    was unreachable) both end the series, so only silent answers in a row
    count towards the limit.
    """

    def __init__(self, limit: int = AUTH_SUSPECTED_LIMIT) -> None:
        self.limit = limit
        self.count = 0

    def reset(self) -> None:
        self.count = 0

    def add(self) -> bool:
        """Count one more; ``True`` when the limit is reached (report an auth error)."""
        self.count += 1
        return self.count >= self.limit

    def observe(self, kind: ResultKind) -> bool:
        """Update the series with one result; ``True`` when the limit is reached."""
        if kind in (ResultKind.OK, ResultKind.NETWORK):
            self.reset()
            return False
        if kind in (ResultKind.AUTH_SUSPECTED, ResultKind.TIMEOUT):
            return self.add()
        return False


def discovery_request(address: str) -> bytes:
    """The broadcast to port 7000 that makes protocol 3.5 devices announce themselves.

    ``address`` is this host's address on the network it is sent to. The packet
    asks who is there; it is no command and holds no key of a device.
    """
    body = json.dumps({"from": "app", "ip": address}).encode()
    message = tinytuya.TuyaMessage(
        0, tinytuya.REQ_DEVINFO, None, body, 0, True, tinytuya.PREFIX_6699_VALUE, True
    )
    return bytes(tinytuya.pack_message(message, hmac_key=tinytuya.udpkey))


def decode_broadcast(data: bytes) -> str | None:
    """The JSON text of one UDP discovery packet (ports 6666, 6667, 7000), or ``None``."""
    try:
        text = tinytuya.decrypt_udp(data)
    except Exception:  # any undecodable packet is ignored, never raised
        return None
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            return None
    return text if isinstance(text, str) else None
