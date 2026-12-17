"""C5 client of the CLI (SD-U3-2, NFR3.17; BR2.2, BR2.3).

The CLI talks to devices only through the running gateway
(``/run/gateway/admin.sock``, decision Q2). Every request opens its own
connection and waits for the answer with its ``request_id``; a ``monitor``
stream has its own connection and ends when it is closed.

``ReadOnlyAdminClient`` has no write method: every diagnostic command gets
it. ``WritableAdminClient`` adds ``raw_write`` and is created only by
``gateway.diagnostics.testwrite`` after the confirmation (BR3.1).
"""

from __future__ import annotations

import contextlib
import json
import socket
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from gateway.diagnostics.errors import DeviceError, GatewayUnavailable, RemoteError

PROTOCOL_VERSION = 1
DEFAULT_TIMEOUT_S = 15.0
COMMAND_WAIT_S = 45.0
IDENTITY_RESET_WAIT_S = 60.0 + 20.0 + DEFAULT_TIMEOUT_S
"""Rest-point wait of the supervisor, the reset limit and a margin (RD-U6-9)."""
MAX_LINE_BYTES = 64 * 1024

SocketFactory = Callable[[], socket.socket]


def _unix_socket() -> socket.socket:
    return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)


class _Connection:
    """One JSON Lines connection to the admin socket."""

    def __init__(self, path: Path, timeout_s: float, factory: SocketFactory) -> None:
        self.path = path
        self.sock = factory()
        self.sock.settimeout(timeout_s)
        self._buffer = b""
        try:
            self.sock.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError, PermissionError, TimeoutError) as error:
            self.sock.close()
            raise GatewayUnavailable("gateway_not_running", path=str(path)) from error
        except OSError as error:
            self.sock.close()
            raise GatewayUnavailable("gateway_not_running", path=str(path)) from error

    def send(self, message: Mapping[str, Any]) -> None:
        try:
            self.sock.sendall((json.dumps(message) + "\n").encode("utf-8"))
        except OSError as error:
            raise GatewayUnavailable("gateway_not_running", path=str(self.path)) from error

    def receive(self, timeout_s: float | None = None) -> dict[str, Any] | None:
        """The next message; ``None`` when ``timeout_s`` passes without one."""
        if timeout_s is not None:
            self.sock.settimeout(max(timeout_s, 0.001))
        while b"\n" not in self._buffer:
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError:
                if timeout_s is not None:
                    return None
                raise DeviceError("gateway_timeout") from None
            except OSError as error:
                raise GatewayUnavailable("gateway_not_running", path=str(self.path)) from error
            if not chunk:
                raise GatewayUnavailable("gateway_closed", path=str(self.path))
            self._buffer += chunk
            if len(self._buffer) > MAX_LINE_BYTES * 4:
                raise DeviceError("gateway_bad_answer")
        line, self._buffer = self._buffer.split(b"\n", 1)
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise DeviceError("gateway_bad_answer") from None
        if not isinstance(message, dict):
            raise DeviceError("gateway_bad_answer")
        return message

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()


class MonitorStream:
    """A ``monitor`` stream with ``raw: true``; ``next_event`` waits at most ``timeout_s``."""

    def __init__(self, connection: _Connection, request_id: str) -> None:
        self._connection = connection
        self.request_id = request_id

    def next_event(self, timeout_s: float) -> dict[str, Any] | None:
        """The ``data`` of the next event of this stream, or ``None`` after ``timeout_s``."""
        message = self._connection.receive(timeout_s)
        if message is None or message.get("request_id") != self.request_id:
            return None
        if message.get("type") == "error":
            raise RemoteError(str(message.get("code")), str(message.get("message", "")))
        data = message.get("data")
        return data if message.get("type") == "event" and isinstance(data, dict) else None

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> MonitorStream:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class ReadOnlyAdminClient:
    """C5 requests that never change a device: list, read, monitor, discover, reset, status.

    ``supla_identity_reset`` (U6) changes only the SUPLA files of the gateway.
    """

    def __init__(
        self,
        path: Path,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        socket_factory: SocketFactory = _unix_socket,
    ) -> None:
        self.path = path
        self.timeout_s = timeout_s
        self._factory = socket_factory

    def _connect(self) -> _Connection:
        return _Connection(self.path, self.timeout_s, self._factory)

    def _request(self, kind: str, wait_s: float | None = None, **fields: Any) -> dict[str, Any]:
        connection = self._connect()
        try:
            request_id = uuid.uuid4().hex
            connection.send(
                {"v": PROTOCOL_VERSION, "request_id": request_id, "type": kind, **fields}
            )
            if wait_s is not None:
                connection.sock.settimeout(wait_s)
            while True:
                message = connection.receive()
                if message is None or message.get("request_id") != request_id:
                    continue
                if message.get("type") == "error":
                    raise RemoteError(str(message.get("code")), str(message.get("message", "")))
                data = message.get("data")
                if message.get("type") == "result" and isinstance(data, dict):
                    return data
                raise DeviceError("gateway_bad_answer")
        finally:
            connection.close()

    def ping(self) -> None:
        """Fail with ``GatewayUnavailable`` when the socket does not accept a connection."""
        self._connect().close()

    def list_devices(self) -> list[dict[str, Any]]:
        devices = self._request("list_devices").get("devices", [])
        return [device for device in devices if isinstance(device, dict)]

    def read_dps(self, device_id: str) -> dict[str, Any]:
        return self._request("read_dps", device_id=device_id)

    def discover(self, timeout_s: float) -> list[dict[str, Any]]:
        data = self._request("discover", wait_s=timeout_s + self.timeout_s, timeout_s=timeout_s)
        devices = data.get("devices", [])
        return [device for device in devices if isinstance(device, dict)]

    def reset_device(self, device_id: str) -> dict[str, Any]:
        return self._request("reset_device", device_id=device_id)

    def status(self) -> dict[str, Any]:
        """C7 ``status()`` of the gateway (U5 BR4.1): SUPLA, bridge link and devices."""
        return self._request("status")

    def supla_identity_reset(self, confirm: str) -> dict[str, Any]:
        """U6 BR5.4: move the SUPLA identity to a backup; waits up to 60 s + 20 s of the reset.

        Not a device write: it never reaches a Tuya device.
        """
        return self._request("supla_identity_reset", wait_s=IDENTITY_RESET_WAIT_S, confirm=confirm)

    def monitor(self, device_id: str) -> MonitorStream:
        """Open a raw ``monitor`` stream (BR8.4); close it to end the stream."""
        connection = self._connect()
        request_id = uuid.uuid4().hex
        try:
            connection.send(
                {
                    "v": PROTOCOL_VERSION,
                    "request_id": request_id,
                    "type": "monitor",
                    "device_id": device_id,
                    "raw": True,
                }
            )
        except BaseException:
            connection.close()
            raise
        return MonitorStream(connection, request_id)


class WritableAdminClient(ReadOnlyAdminClient):
    """The read-only client plus ``raw_write`` and ``command`` (SD-U3-2).

    Only ``testwrite`` and the verify mode of ``capture`` (after the user's
    confirmation) create it.
    """

    def command(self, device_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Model-level changes through the normal command path; waits for the result."""
        return self._request(
            "command", wait_s=COMMAND_WAIT_S, device_id=device_id, changes=changes, confirmed=True
        )

    def raw_write(self, device_id: str, dp: str, value: Any) -> dict[str, Any]:
        return self._request("raw_write", device_id=device_id, dp=dp, value=value, confirmed=True)
