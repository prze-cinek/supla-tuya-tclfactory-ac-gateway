"""Admin socket for the CLI (contract C5; BR4.17, BR4.18, BR5.1-BR5.3; SD-U4-4).

``/run/gateway/admin.sock``: a Unix socket in a directory with mode 0700;
the socket file gets mode 0600 before ``listen`` and an old file is removed
at start. The process never changes its ``umask``. After ``accept`` the
server reads ``SO_PEERCRED`` and drops, without an answer, a client whose
UID is neither the gateway's UID nor root, or whose PID is 0 (a process in
another PID namespace, e.g. on the host); the drop is logged as WARNING.

Framing: JSON Lines, at most 64 KiB per line. A too long line or broken
JSON gets ``invalid``, a ``v`` other than 1 gets ``unsupported_version``,
and the connection stays open. Requests: ``list_devices``, ``read_dps``,
``monitor`` (events with the request id until ``cancel`` or disconnect),
``cancel``, ``raw_write`` (only with ``confirmed: true``) and
``reset_device``. U3 adds ``discover`` (``timeout_s`` 1-60, default 10;
one discovery at a time, a second one gets ``device_busy``), ``monitor``
with ``raw: true`` (only ``raw_dps`` events: the raw DPs that changed,
unknown DPs included) and ``device_hash`` with ``protocol_version`` in
``list_devices`` and ``read_dps``. U5 adds ``status`` (C7 ``status()``:
SUPLA status with ``registration_hint``, ``bridge_connected`` and the
devices; BR4.1). U6 adds ``supla_identity_reset`` (``confirm``: the
``gateway.name``; result ``{outcome: reset, backup_dir}``; errors
``invalid``, ``confirm_mismatch``, ``supla_not_rejected``, ``device_busy``,
``reset_timeout``, ``io_error``; SD-U6-5) and the SUPLA process state in
``status``. The capture wizard in verify mode adds ``command`` (only with
``confirmed: true``): ``changes`` (model values) go through the normal
command path (C7 ``submit_command`` with source ``panel``, then
``wait_result``) and the answer is ``{command_id, status, reason}``; a
rejected command gets its C7 code (``unconfirmed_function``,
``out_of_range`` ...). C7 errors are mapped to C5 codes in
``error_code``. Every
answer goes through the redaction list. Several sessions may be open; a
closed session ends only its own streams.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import struct
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gateway.bridge import MAX_LINE_BYTES, encode, read_lines
from gateway.core import CoreRuntime
from gateway.observability.redaction import RedactionList, redact_obj
from gateway.state.model import (
    CoreError,
    DeviceBusyError,
    DeviceOfflineError,
    Event,
    OutOfRangeError,
    RawDpsEvent,
    ResetRefusedError,
    ResultTimeoutError,
    SnapshotEvent,
    SubscriptionOverflowError,
    UnconfirmedFunctionError,
    UnknownDeviceError,
)
from gateway.supla_identity import IdentityResetError

LOG = logging.getLogger("gateway.admin")

PROTOCOL_VERSION = 1
SOCKET_NAME = "admin.sock"
DIR_MODE = 0o700
SOCKET_MODE = 0o600
ROOT_UID = 0
DEFAULT_DISCOVERY_S = 10.0
MAX_DISCOVERY_S = 60
_CREDENTIALS = struct.Struct("3i")

PeerCredentials = tuple[int, int, int]
"""``(pid, uid, gid)`` of the connected process."""
IdentityReset = Callable[[object], Awaitable[dict[str, Any]]]
"""``IdentityResetter.reset(confirm)`` (U6 SD-U6-5)."""

ERROR_CODES: tuple[tuple[type[Exception], str], ...] = (
    (UnknownDeviceError, "unknown_device"),
    (DeviceOfflineError, "device_offline"),
    (DeviceBusyError, "device_busy"),
    (ResetRefusedError, "reset_refused"),
    (UnconfirmedFunctionError, "unconfirmed_function"),
    (OutOfRangeError, "out_of_range"),
    (ResultTimeoutError, "gateway_timeout"),
)
COMMAND_RESULT_S = 30.0


def read_peercred(sock: socket.socket) -> PeerCredentials:
    """``SO_PEERCRED`` of a connected Unix socket (Linux)."""
    data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
    pid, uid, gid = _CREDENTIALS.unpack(data)
    return pid, uid, gid


def error_code(error: Exception) -> str:
    """The C5 code of a C7 error; everything else is ``invalid``."""
    for kind, code in ERROR_CODES:
        if isinstance(error, kind):
            return code
    return "invalid"


class RequestError(Exception):
    """A request that gets a C5 error without reaching the core."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class AdminSession:
    """One CLI connection (entities.md ``AdminSession``)."""

    writer: asyncio.StreamWriter
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    opened_at: float = field(default_factory=time.monotonic)
    streams: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    tasks: set[asyncio.Task[None]] = field(default_factory=set)


def _string(message: dict[str, Any], key: str) -> str:
    value = message.get(key)
    if not isinstance(value, str) or not value:
        raise RequestError("invalid", f"{key} must be a non-empty string")
    return value


def _timeout(message: dict[str, Any]) -> float:
    value = message.get("timeout_s", DEFAULT_DISCOVERY_S)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise RequestError("invalid", "timeout_s must be a number")
    if not 1 <= value <= MAX_DISCOVERY_S:
        raise RequestError("invalid", f"timeout_s must be between 1 and {MAX_DISCOVERY_S}")
    return float(value)


class AdminServer:
    """Serves C5 requests on top of the C7 core API."""

    def __init__(
        self,
        path: Path,
        core: CoreRuntime,
        redaction: RedactionList,
        *,
        peercred: Callable[[socket.socket], PeerCredentials] = read_peercred,
        allowed_uid: int | None = None,
        identity_reset: IdentityReset | None = None,
    ) -> None:
        self.path = path
        self.core = core
        self.redaction = redaction
        self.peercred = peercred
        self.identity_reset = identity_reset
        self.allowed_uid = os.getuid() if allowed_uid is None else allowed_uid
        self.sessions: dict[str, AdminSession] = {}
        self._server: asyncio.AbstractServer | None = None

    # --- lifecycle -----------------------------------------------------------------

    async def start(self) -> None:
        directory = self.path.parent
        directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        os.chmod(directory, DIR_MODE)
        self.path.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(self.path))
            os.chmod(self.path, SOCKET_MODE)  # before listen; start_unix_server calls listen
        except OSError:
            sock.close()
            raise
        self._server = await asyncio.start_unix_server(self._serve, sock=sock)
        LOG.info("admin socket listening socket=%s", self.path)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for session in list(self.sessions.values()):
            session.writer.close()
        if self._server is not None:
            await self._server.wait_closed()
            self._server = None
        self.path.unlink(missing_ok=True)

    # --- one session -----------------------------------------------------------------

    def _allowed(self, writer: asyncio.StreamWriter) -> bool:
        sock = writer.get_extra_info("socket")
        try:
            pid, uid, _gid = self.peercred(sock)
        except (OSError, TypeError, struct.error):
            LOG.warning("admin client rejected: no peer credentials")
            return False
        if pid == 0 or uid not in {self.allowed_uid, ROOT_UID}:
            LOG.warning("admin client rejected uid=%d pid=%d", uid, pid)
            return False
        return True

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self._allowed(writer):
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
            return
        session = AdminSession(writer)
        self.sessions[session.session_id] = session
        LOG.info("admin session opened session=%s", session.session_id)
        try:
            async for line in read_lines(reader):
                if line is None:
                    self._error(
                        session, None, "invalid", f"line longer than {MAX_LINE_BYTES} bytes"
                    )
                else:
                    self._handle(session, line)
                await writer.drain()
        except (ConnectionError, OSError) as error:
            LOG.info(
                "admin session error session=%s error=%s", session.session_id, type(error).__name__
            )
        finally:
            for task in [*session.streams.values(), *session.tasks]:
                task.cancel()
            self.sessions.pop(session.session_id, None)
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
            LOG.info("admin session closed session=%s", session.session_id)

    def _send(self, session: AdminSession, message: dict[str, Any]) -> None:
        if not session.writer.is_closing():
            session.writer.write(encode(redact_obj(message, self.redaction)))

    def _result(self, session: AdminSession, request_id: str, data: dict[str, Any]) -> None:
        self._send(
            session,
            {"v": PROTOCOL_VERSION, "type": "result", "request_id": request_id, "data": data},
        )

    def _error(
        self, session: AdminSession, request_id: str | None, code: str, message: str
    ) -> None:
        self._send(
            session,
            {
                "v": PROTOCOL_VERSION,
                "type": "error",
                "request_id": request_id,
                "code": code,
                "message": message,
            },
        )

    def _handle(self, session: AdminSession, line: bytes) -> None:
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._error(session, None, "invalid", "the line is not valid JSON")
            return
        if not isinstance(message, dict):
            self._error(session, None, "invalid", "the line is not a JSON object")
            return
        request_id = message.get("request_id")
        if not isinstance(request_id, str):
            self._error(session, None, "invalid", "request_id must be a string")
            return
        if message.get("v") != PROTOCOL_VERSION:
            self._error(
                session, request_id, "unsupported_version", "the gateway supports version 1"
            )
            return
        try:
            self._dispatch(session, request_id, message)
        except RequestError as error:
            self._error(session, request_id, error.code, str(error))

    def _dispatch(self, session: AdminSession, request_id: str, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "list_devices":
            devices = [view.to_dict() for view in self.core.list_devices()]
            self._result(session, request_id, {"devices": devices})
        elif kind == "read_dps":
            self._spawn(session, request_id, self._read_dps(_string(message, "device_id")))
        elif kind == "monitor":
            raw = message.get("raw", False)
            if not isinstance(raw, bool):
                raise RequestError("invalid", "raw must be true or false")
            self._start_monitor(session, request_id, _string(message, "device_id"), raw=raw)
        elif kind == "discover":
            self._spawn(session, request_id, self._discover(_timeout(message)))
        elif kind == "cancel":
            target = _string(message, "target_request_id")
            stream = session.streams.pop(target, None)
            if stream is not None:
                stream.cancel()
            self._result(session, request_id, {"cancelled": stream is not None})
        elif kind == "raw_write":
            device_id = _string(message, "device_id")
            dp = _string(message, "dp")
            if message.get("confirmed") is not True:
                LOG.info("raw write refused device=%s dp=%s code=not_confirmed", device_id, dp)
                raise RequestError("not_confirmed", "raw_write needs confirmed: true")
            if "value" not in message:
                raise RequestError("invalid", "value is required")
            self._spawn(session, request_id, self._raw_write(device_id, dp, message["value"]))
        elif kind == "command":
            device_id = _string(message, "device_id")
            changes = message.get("changes")
            if message.get("confirmed") is not True:
                LOG.info("diagnostic command refused device=%s code=not_confirmed", device_id)
                raise RequestError("not_confirmed", "command needs confirmed: true")
            if not isinstance(changes, dict) or not changes:
                raise RequestError("invalid", "changes must be a non-empty object")
            self._spawn(session, request_id, self._command(device_id, changes))
        elif kind == "reset_device":
            self._spawn(session, request_id, self._reset(_string(message, "device_id")))
        elif kind == "status":
            self._spawn(session, request_id, self._status())
        elif kind == "supla_identity_reset":
            self._spawn(session, request_id, self._identity_reset_request(message.get("confirm")))
        else:
            raise RequestError("invalid", "unknown request type")

    def _spawn(self, session: AdminSession, request_id: str, work: Any) -> None:
        task: asyncio.Task[None] = asyncio.create_task(self._answer(session, request_id, work))
        session.tasks.add(task)
        task.add_done_callback(session.tasks.discard)

    async def _answer(self, session: AdminSession, request_id: str, work: Any) -> None:
        try:
            data = await work
        except CoreError as error:
            self._error(session, request_id, error_code(error), str(error))
            return
        except IdentityResetError as error:
            self._error(session, request_id, error.code, str(error))
            return
        except Exception:
            LOG.error("admin request failed request=%s", request_id, exc_info=True)
            self._error(session, request_id, "invalid", "internal error")
            return
        self._result(session, request_id, data)

    # --- requests ---------------------------------------------------------------------

    async def _read_dps(self, device_id: str) -> dict[str, Any]:
        snapshot = await self.core.read_dps(device_id)
        return {
            "device_id": device_id,
            "dps": dict(snapshot.dps),
            "read_at": snapshot.read_at,
            "device_hash": snapshot.device_hash,
            "protocol_version": snapshot.protocol_version,
        }

    async def _discover(self, timeout_s: float) -> dict[str, Any]:
        devices = await self.core.discover(timeout_s)
        return {"devices": [device.to_dict() for device in devices]}

    async def _raw_write(self, device_id: str, dp: str, value: Any) -> dict[str, Any]:
        try:
            await self.core.raw_write(device_id, dp, value)
        except CoreError as error:
            LOG.info("raw write refused device=%s dp=%s code=%s", device_id, dp, error_code(error))
            raise
        LOG.warning(
            "raw write done device=%s dp=%s value=%s source=admin",
            device_id,
            dp,
            self.redaction.redact(json.dumps(value)),
        )
        return {"device_id": device_id, "dp": dp, "written": True}

    async def _command(self, device_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        try:
            command_id = await self.core.submit_command(device_id, changes, "panel")
            result = await self.core.wait_result(command_id, COMMAND_RESULT_S)
        except CoreError as error:
            LOG.info("diagnostic command refused device=%s code=%s", device_id, error_code(error))
            raise
        LOG.warning(
            "diagnostic command done device=%s functions=%s status=%s source=admin",
            device_id,
            ",".join(sorted(changes)),
            result.status.value,
        )
        return {"command_id": command_id, "status": result.status.value, "reason": result.reason}

    async def _reset(self, device_id: str) -> dict[str, Any]:
        LOG.warning("reset_device requested device=%s source=admin", device_id)
        result = await self.core.reset_device(device_id)
        return result.to_dict()

    async def _status(self) -> dict[str, Any]:
        """C7 ``status()`` for ``gateway status`` (U5 BR4.1, NFR9.15), redacted."""
        return self.core.status().to_dict(self.redaction)

    async def _identity_reset_request(self, confirm: object) -> dict[str, Any]:
        """U6 BR5.4: ``{outcome: reset, backup_dir}``; other fields of the request are ignored."""
        if self.identity_reset is None:
            raise IdentityResetError("invalid", "the SUPLA identity reset is not available")
        return await self.identity_reset(confirm)

    def _start_monitor(
        self, session: AdminSession, request_id: str, device_id: str, *, raw: bool = False
    ) -> None:
        if device_id not in self.core.connection_states():
            raise RequestError("unknown_device", f"device {device_id} is not configured")
        if request_id in session.streams:
            raise RequestError("invalid", "request_id already has a stream")
        task = asyncio.create_task(self._monitor(session, request_id, device_id, raw))
        session.streams[request_id] = task
        task.add_done_callback(lambda _: session.streams.pop(request_id, None))

    async def _monitor(
        self, session: AdminSession, request_id: str, device_id: str, raw: bool
    ) -> None:
        subscription = self.core.subscribe(raw=raw)
        try:
            async for event in subscription:
                data = _monitor_data(event, device_id, raw)
                if data is None:
                    continue
                self._send(
                    session,
                    {
                        "v": PROTOCOL_VERSION,
                        "type": "event",
                        "request_id": request_id,
                        "data": data,
                    },
                )
                await session.writer.drain()
        except SubscriptionOverflowError:
            self._error(session, request_id, "invalid", "monitor stream overflowed; monitor again")
        except (ConnectionError, OSError):
            pass
        finally:
            subscription.close()


def _monitor_data(event: Event, device_id: str, raw: bool) -> dict[str, Any] | None:
    """The ``data`` of one monitor event, or ``None`` when the stream skips the event.

    With ``raw`` only ``raw_dps`` events of the device are sent (BR8.4);
    without it the state events of U4.
    """
    if raw:
        if isinstance(event, RawDpsEvent) and event.device_id == device_id:
            return {
                "kind": "raw_dps",
                "device_id": device_id,
                "changed": dict(event.changed),
                "at": event.at,
            }
        return None
    if isinstance(event, SnapshotEvent):
        devices = [d.to_dict() for d in event.devices if d.device_id == device_id]
        return {"kind": event.kind, "devices": devices}
    if event.target != device_id:
        return None
    return event.to_dict()
