"""Core side of contract C3 version 2 on top of the C7 core API (U1, U4 WF9, U5 BR1-BR4).

Unix domain socket, one JSON object per line, at most 64 KiB per line. The
socket file gets mode 0600 before ``listen``. Version 2 is the only version
(BR1.1): ``hello`` without 2 in ``supported_versions`` gets
``unsupported_version`` and the connection is closed; after ``hello`` the
gateway answers ``welcome`` and then ``snapshot``. Before ``hello`` only
``hello`` is accepted (anything else gets ``unknown_type``), and a session
without ``hello`` or heartbeat for ``heartbeat_timeout_s`` is closed. Every
line is checked in this order (SD-U5-1): size (``message_too_large``), JSON
(``malformed_json``), ``type`` (``unknown_type``), ``v`` (anything but 2:
``unsupported_version``), schema (``malformed_json``); the connection stays
open in each case and only a valid message reaches the core. Messages carry
only the fixed device ids from the configuration; GUID, AUTHKEY,
``local_key`` and the Tuya ``device_id`` never cross the bridge.

The bridge uses only C7: ``snapshot`` for the snapshot (``subdevice_id`` and
``extra_channels`` come from the stored channel allocation, BR2.1),
``subscribe`` for ``state_update``, ``device_added`` and ``device_removed``,
and ``submit_command`` with ``wait_result`` for commands. C7 errors become
``command_result`` statuses here, in one place. Several sessions may be
connected (the SUPLA process and, in tests, the test bridge client); events
go to every session, ``command_result`` to the session that sent the
command.

A device with ``diagnostic_only`` (profile ``diagnostic-only``, BR8.3 of
U3) or ``bridge_excluded`` (the snapshot size budget of the core, SD-U5-3)
keeps its channel range in the core, but the bridge creates no SUPLA
channels for it: it is left out of ``snapshot`` and ``device_added``, and no
``state_update`` or ``device_removed`` is sent for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Protocol

from jsonschema import Draft202012Validator, FormatChecker

from gateway.observability.logs import utc_timestamp
from gateway.state.model import (
    CommandResult,
    CommandStatus,
    ConnectionEvent,
    ConnectionState,
    CoreError,
    DeviceAddedEvent,
    DeviceRemovedEvent,
    DeviceView,
    Event,
    SnapshotEvent,
    StateUpdateEvent,
    SubscriptionOverflowError,
    UnknownDeviceError,
    flatten_changes,
    nest_state,
)
from gateway.updates import AVAILABLE, CHANGELOG_URL, ERROR, UP_TO_DATE, UpdateInfo
from gateway.validation import load_schema, validate

LOG = logging.getLogger("gateway.bridge")

BRIDGE_SCHEMA = "bridge-v2.schema.json"
PROTOCOL_VERSION = 2
MAX_LINE_BYTES = 64 * 1024
READ_CHUNK = 64 * 1024
HEARTBEAT_INTERVAL_S = 5.0
HEARTBEAT_TIMEOUT_S = 15.0
RESULT_MARGIN_S = 1.0
INCOMING_TYPES = frozenset(
    {
        "hello",
        "heartbeat",
        "command",
        "supla_status",
        "schedule",
        "check_update",
        "room_reading",
    }
)

SuplaStatusHandler = Callable[[dict[str, Any]], None]
ScheduleHandler = Callable[[str, dict[str, Any]], None]
"""``(device_id, {enabled, programs, days})`` of a ``schedule`` message (read only)."""

RoomReadingHandler = Callable[[str, dict[str, Any]], None]
"""``(device_id, {access, temperature, age_s})`` of a ``room_reading`` message (read only)."""
RoomSensors = Callable[[], list[dict[str, Any]]]
"""The room thermometers to read: ``device_id``, ``channel_id``, ``via``."""

CheckUpdate = Callable[[], Awaitable[UpdateInfo]]


class BridgeCore(Protocol):
    """The part of C7 the bridge uses."""

    def snapshot(self) -> list[DeviceView]: ...

    def subscribe(self) -> AsyncIterator[Event]: ...

    async def submit_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        source: str = "supla",
        command_id: str | None = None,
    ) -> str: ...

    async def wait_result(
        self, command_id: str, timeout_s: float | None = None
    ) -> CommandResult: ...


@cache
def message_validator(message_type: str) -> Draft202012Validator:
    """Validator for one message definition of the bridge schema."""
    schema = load_schema(BRIDGE_SCHEMA)
    subschema = {"$defs": schema["$defs"], **schema["$defs"][message_type]}
    return Draft202012Validator(subschema, format_checker=FormatChecker())


def encode(message: dict[str, Any]) -> bytes:
    return (json.dumps(message, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


# --- snapshot size budget (SD-U5-3, NFR2.16, NFR2.17) -------------------------------------

ENTRY_MAX_BYTES = 8 * 1024
BRIDGE_SNAPSHOT_TOO_LARGE = "bridge_snapshot_too_large"
WORST_NUMBER = -12345678901
"""A number of 12 characters, e.g. a negative scaled DP value like ``-214748364.8``:
the longest value counted for numbers (SD-U5-3)."""
WORST_TEXT = "x" * 32
"""Assumed length of a free text value (type ``string`` without ``values``)."""
WORST_CONNECTION_STATE = max((state.value for state in ConnectionState), key=len)
WORST_REVISION = 9_999_999_999


def _worst_value(capability: Mapping[str, Any]) -> Any:
    values = capability.get("values")
    if isinstance(values, list) and values:
        return max((str(value) for value in values), key=lambda text: len(encode({"v": text})))
    kind = capability.get("type")
    if kind == "boolean":
        return False
    if kind == "string":
        return WORST_TEXT
    return WORST_NUMBER


def bridge_entry_size_max(view: DeviceView) -> int:
    """Bytes (UTF-8) of the C3 entry of ``view`` with the longest possible state (SD-U5-3).

    The state holds every visible function with its longest value, numbers as
    12 characters; the connection state and the revision are the longest
    ones. The result depends only on the configuration, never on the
    current state.
    """
    worst = {
        name: _worst_value(capability)
        for name, capability in view.capabilities.items()
        if capability.get("access") != "hidden"
    }
    entry = view.bridge_entry()
    entry["state"] = nest_state(worst)
    entry["connection_state"] = WORST_CONNECTION_STATE
    entry["state_revision"] = WORST_REVISION
    return len(encode(entry)) - 1


def snapshot_envelope_size() -> int:
    """Bytes of a ``snapshot`` line without devices, newline included."""
    return len(encode({"v": PROTOCOL_VERSION, "type": "snapshot", "devices": []}))


async def read_lines(reader: asyncio.StreamReader) -> AsyncIterator[bytes | None]:
    """Yield complete lines; ``None`` stands for a line longer than 64 KiB (skipped)."""
    buffer = bytearray()
    discarding = False
    while chunk := await reader.read(READ_CHUNK):
        buffer += chunk
        while (index := buffer.find(b"\n")) >= 0:
            line = bytes(buffer[:index])
            del buffer[: index + 1]
            if discarding:
                discarding = False
            elif len(line) > MAX_LINE_BYTES:
                yield None
            else:
                yield line
        if len(buffer) > MAX_LINE_BYTES:
            buffer.clear()
            if not discarding:
                discarding = True
                yield None


@dataclass
class BridgeSession:
    """One connection (entities.md ``BridgeSession``)."""

    writer: asyncio.StreamWriter
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    connected_at: float = field(default_factory=time.monotonic)
    protocol_version: int | None = None
    client: str | None = None
    last_heartbeat: float | None = None
    tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def send(self, message: dict[str, Any]) -> None:
        if not self.writer.is_closing():
            self.writer.write(encode(message))


class BridgeServer:
    """Accepts sessions and connects them to the core (C7)."""

    def __init__(
        self,
        path: Path,
        core: BridgeCore,
        command_confirm_s: float,
        on_supla_status: SuplaStatusHandler | None = None,
        heartbeat: tuple[float, float] = (HEARTBEAT_INTERVAL_S, HEARTBEAT_TIMEOUT_S),
        on_schedule: ScheduleHandler | None = None,
        gateway_version: str | None = None,
        check_update: CheckUpdate | None = None,
        on_room_reading: RoomReadingHandler | None = None,
        room_sensors: RoomSensors | None = None,
    ) -> None:
        self.path = path
        self.core = core
        self.command_confirm_s = command_confirm_s
        self.on_supla_status = on_supla_status
        self.on_schedule = on_schedule
        self.on_room_reading = on_room_reading
        self.room_sensors = room_sensors
        self.gateway_version = gateway_version
        self.check_update = check_update
        """``None``: the check is off, SUPLA Cloud shows no update buttons."""
        self.heartbeat_interval_s, self.heartbeat_timeout_s = heartbeat
        self.sessions: dict[str, BridgeSession] = {}
        self.last_heartbeat: float | None = None
        self._hidden: set[str] = set()
        """Devices with ``diagnostic_only`` (BR8.3) or ``bridge_excluded`` (SD-U5-3):
        never sent to the SUPLA process."""
        self._server: asyncio.AbstractServer | None = None
        self._events: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try:
            sock.bind(str(self.path))
        finally:
            os.umask(old_umask)
        os.chmod(self.path, 0o600)  # before listen (BR5.3); start_unix_server calls listen
        self._server = await asyncio.start_unix_server(self._serve, sock=sock)
        self._events = asyncio.create_task(self._forward_events())
        LOG.info("bridge listening socket=%s", self.path)

    async def close(self) -> None:
        if self._events is not None:
            self._events.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._events
            self._events = None
        if self._server is not None:
            self._server.close()
        for session in list(self.sessions.values()):
            session.writer.close()
        if self._server is not None:
            await self._server.wait_closed()
            self._server = None
        self.path.unlink(missing_ok=True)

    @property
    def connected(self) -> bool:
        return any(session.protocol_version is not None for session in self.sessions.values())

    # --- one session ---------------------------------------------------------

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session = BridgeSession(writer)
        self.sessions[session.session_id] = session
        LOG.info("bridge session opened session=%s", session.session_id)
        heartbeat = asyncio.create_task(self._heartbeat(session))
        try:
            async for line in read_lines(reader):
                if line is None:
                    self._error(
                        session, "message_too_large", f"line longer than {MAX_LINE_BYTES} bytes"
                    )
                    continue
                self._handle_line(session, line)
                await writer.drain()
        except (ConnectionError, OSError) as error:
            LOG.info(
                "bridge session error session=%s error=%s", session.session_id, type(error).__name__
            )
        finally:
            heartbeat.cancel()
            for task in list(session.tasks):
                task.cancel()
            self.sessions.pop(session.session_id, None)
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
            LOG.info("bridge session closed session=%s", session.session_id)

    async def _heartbeat(self, session: BridgeSession) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval_s)
            if session.protocol_version is not None:
                session.send({"v": PROTOCOL_VERSION, "type": "heartbeat", "ts": utc_timestamp()})
            seen = session.last_heartbeat or session.connected_at
            if time.monotonic() - seen > self.heartbeat_timeout_s:
                LOG.warning("bridge heartbeat missing, closing session=%s", session.session_id)
                session.writer.close()
                return

    def _error(self, session: BridgeSession, code: str, message: str) -> None:
        LOG.warning("bridge error sent session=%s code=%s", session.session_id, code)
        session.send({"v": PROTOCOL_VERSION, "type": "error", "code": code, "message": message})

    def _handle_line(self, session: BridgeSession, line: bytes) -> None:
        """Order of SD-U5-1: JSON, ``type``, ``v``, schema, then the handler."""
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._error(session, "malformed_json", "the line is not valid JSON")
            return
        if not isinstance(message, dict):
            self._error(session, "malformed_json", "the line is not a JSON object")
            return
        message_type = message.get("type")
        if message_type not in INCOMING_TYPES:
            self._error(session, "unknown_type", "unknown or unexpected message type")
            return
        if message_type == "hello":
            self._hello(session, message)
            return
        if session.protocol_version is None:
            self._error(session, "unknown_type", "only hello is accepted before the handshake")
            return
        if message.get("v") != PROTOCOL_VERSION:
            self._error(
                session, "unsupported_version", f"the gateway speaks version {PROTOCOL_VERSION}"
            )
            return
        issues = validate(message_validator(str(message_type)), message)
        if issues:
            self._error(session, "malformed_json", "; ".join(issue.render() for issue in issues))
            return
        if message_type == "heartbeat":
            session.last_heartbeat = self.last_heartbeat = time.monotonic()
        elif message_type == "command":
            self._command(session, message)
        elif message_type == "schedule":
            self._schedule(message)
        elif message_type == "room_reading":
            self._room_reading(message)
        elif message_type == "check_update":
            self._start(session, self._answer_update(session))
        else:
            self._supla_status(message)

    def _hello(self, session: BridgeSession, message: dict[str, Any]) -> None:
        """BR1.1: no version 2 closes the session; a hello off the schema is answered only."""
        versions = message.get("supported_versions")
        if isinstance(versions, list) and PROTOCOL_VERSION not in versions:
            self._error(
                session, "unsupported_version", f"the gateway supports version {PROTOCOL_VERSION}"
            )
            session.writer.close()
            return
        issues = validate(message_validator("hello"), message)
        if issues:
            self._error(session, "malformed_json", "; ".join(issue.render() for issue in issues))
            return
        session.protocol_version = PROTOCOL_VERSION
        session.client = str(message["client"])
        session.last_heartbeat = self.last_heartbeat = time.monotonic()
        LOG.info("bridge hello session=%s client=%s", session.session_id, session.client)
        welcome: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": "welcome",
            "session_id": session.session_id,
            "version": PROTOCOL_VERSION,
            "timeouts": {
                "command_confirm_s": self.command_confirm_s,
                "heartbeat_interval_s": self.heartbeat_interval_s,
                "heartbeat_timeout_s": self.heartbeat_timeout_s,
            },
        }
        if self.gateway_version is not None:
            welcome["gateway_version"] = self.gateway_version
        if self.check_update is not None:
            welcome["update_check"] = True
        session.send(welcome)
        if self.room_sensors is not None:
            # Before the snapshot: the SUPLA process starts the library with it.
            session.send(self._room_sensors(self.room_sensors()))
        session.send({"v": PROTOCOL_VERSION, "type": "snapshot", "devices": self._snapshot()})

    def _snapshot(self) -> list[dict[str, Any]]:
        views = self.core.snapshot()
        self._hidden = {view.device_id for view in views if not view.on_bridge}
        return [view.bridge_entry() for view in views if view.on_bridge]

    def _command(self, session: BridgeSession, message: dict[str, Any]) -> None:
        self._start(session, self._run_command(session, message))

    @staticmethod
    def _start(session: BridgeSession, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        session.tasks.add(task)
        task.add_done_callback(session.tasks.discard)

    async def _answer_update(self, session: BridgeSession) -> None:
        """``check_update``: ask for the newest version now; anything unclear is ``error``."""
        info = await self.check_update() if self.check_update is not None else None
        message: dict[str, Any] = {"v": PROTOCOL_VERSION, "type": "update_info", "result": ERROR}
        if info is not None and info.state == AVAILABLE and info.latest is not None:
            message |= {"result": AVAILABLE, "version": info.latest, "url": CHANGELOG_URL}
        elif info is not None and info.state == UP_TO_DATE:
            message["result"] = UP_TO_DATE
        session.send(message)

    async def _run_command(self, session: BridgeSession, message: dict[str, Any]) -> None:
        device_id = str(message["device_id"])
        try:
            command_id = await self.core.submit_command(
                device_id, message["changes"], "supla", str(message["command_id"])
            )
        except UnknownDeviceError:
            self._error(session, "unknown_device", f"device {device_id} is not configured")
            return
        except CoreError as error:  # rejected: the core stored the final status
            command_id = error.command_id or str(message["command_id"])
        try:
            result = await self.core.wait_result(
                command_id, self.command_confirm_s + RESULT_MARGIN_S
            )
        except CoreError:  # no result in time (or forgotten): the client sees a timeout
            result = CommandResult(command_id, CommandStatus.TIMEOUT)
        session.send(command_result_message(result))

    def _supla_status(self, message: dict[str, Any]) -> None:
        status: dict[str, Any] = {
            key: message[key]
            for key in ("cloud_connection", "registration", "last_error")
            if key in message
        }
        if self.on_supla_status is not None:
            self.on_supla_status(status)

    @staticmethod
    def _room_sensors(sensors: list[dict[str, Any]]) -> dict[str, Any]:
        return {"v": PROTOCOL_VERSION, "type": "room_sensors", "sensors": sensors}

    def send_room_sensors(self) -> None:
        """After a change of the setting: the SUPLA process restarts with the new list."""
        if self.room_sensors is not None:
            self._send_all(self._room_sensors(self.room_sensors()))

    def _room_reading(self, message: dict[str, Any]) -> None:
        reading = {key: message[key] for key in ("access", "temperature", "age_s")}
        if self.on_room_reading is not None:
            self.on_room_reading(str(message["device_id"]), reading)

    def _schedule(self, message: dict[str, Any]) -> None:
        """The weekly schedule of a device (read only); the core keeps the last one."""
        schedule = {key: message[key] for key in ("enabled", "programs", "days")}
        if self.on_schedule is not None:
            self.on_schedule(str(message["device_id"]), schedule)

    # --- events from the core -------------------------------------------------------

    async def _forward_events(self) -> None:
        """Send C7 events to every session; resubscribe (and resend a snapshot) on overflow."""
        while True:
            try:
                async for event in self.core.subscribe():
                    self._broadcast(event)
                return
            except SubscriptionOverflowError:
                LOG.warning("bridge fell behind the core events; sending a new snapshot")
                self._send_all(
                    {"v": PROTOCOL_VERSION, "type": "snapshot", "devices": self._snapshot()}
                )

    def _broadcast(self, event: Event) -> None:
        if isinstance(event, SnapshotEvent):
            self._hidden = {view.device_id for view in event.devices if not view.on_bridge}
        elif isinstance(event, DeviceAddedEvent) and not event.device.on_bridge:
            self._hidden.add(event.device.device_id)
        elif isinstance(event, DeviceRemovedEvent) and event.device_id in self._hidden:
            self._hidden.discard(event.device_id)
        elif event.target in self._hidden:
            return  # BR8.3, SD-U5-3: no SUPLA channels, so no state for them either
        else:
            self._forward(event)

    def _forward(self, event: Event) -> None:
        if isinstance(event, StateUpdateEvent):
            self._send_all(
                {
                    "v": PROTOCOL_VERSION,
                    "type": "state_update",
                    "device_id": event.device_id,
                    "state": nest_state({**event.state, **event.held}),
                    "connection_state": event.connection_state.value,
                    "state_revision": event.state_revision,
                }
            )
        elif isinstance(event, ConnectionEvent):
            view = next((v for v in self.core.snapshot() if v.device_id == event.device_id), None)
            if view is not None:
                self._send_all(
                    {
                        "v": PROTOCOL_VERSION,
                        "type": "state_update",
                        "device_id": view.device_id,
                        "state": nest_state({**view.state, **view.held}),
                        "connection_state": event.connection_state.value,
                        "state_revision": view.state_revision,
                    }
                )
        elif isinstance(event, DeviceAddedEvent):
            self._send_all(
                {
                    "v": PROTOCOL_VERSION,
                    "type": "device_added",
                    "device": event.device.bridge_entry(),
                }
            )
        elif isinstance(event, DeviceRemovedEvent):
            self._send_all(
                {
                    "v": PROTOCOL_VERSION,
                    "type": "device_removed",
                    "device_id": event.device_id,
                    "reserved": event.reserved,
                }
            )

    def _send_all(self, message: dict[str, Any]) -> None:
        for session in list(self.sessions.values()):
            if session.protocol_version is not None:
                session.send(message)


def command_result_message(result: CommandResult) -> dict[str, Any]:
    """C3 ``command_result``; a setting held for a unit that is off counts as done.

    SUPLA has no "waiting" state: its channels keep the held setting, which
    is written when the unit is turned on.
    """
    status = CommandStatus.CONFIRMED if result.status is CommandStatus.HELD else result.status
    message: dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "type": "command_result",
        "command_id": result.command_id,
        "status": status.value,
    }
    if result.state is not None:
        message["state"] = nest_state({**flatten_changes(result.state), **result.held})
    return message
