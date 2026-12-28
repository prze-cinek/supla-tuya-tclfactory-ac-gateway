"""Types of the full StateSync (entities.md; contract C7 ``StateSync``, C3 ``DeviceEntry``).

Values of the HVAC model are kept flat inside the core: a feature is the key
``features.<name>`` (the key of the profile mapping). ``nest_state`` turns a
flat state into the C3 ``HvacState`` shape for events and views, and
``flatten_changes`` does the opposite for incoming commands.

No type here has a field for a Tuya ``device_id``, a ``local_key``, a GUID or
an AUTHKEY (SD-U4-2).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Any, ClassVar

FEATURES = "features"


class ConnectionState(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    CONNECTING = "connecting"
    CONFIG_ERROR = "config_error"
    AUTH_ERROR = "auth_error"
    DISABLED = "disabled"


class CommandStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    TIMEOUT = "timeout"
    SUPERSEDED = "superseded"
    REJECTED_UNCONFIRMED_FUNCTION = "rejected_unconfirmed_function"
    DEVICE_OFFLINE = "device_offline"
    INVALID = "invalid"
    DUPLICATE = "duplicate"
    HELD = "held"
    """The unit is off: the setting is kept and written after it is turned on."""


class ErrorKind(StrEnum):
    """Why a transport call or a connection failed (BR4.11, ``Connection.errorKind``)."""

    TIMEOUT = "timeout"
    AUTH = "auth"
    NETWORK = "network"
    INTERNAL = "internal"


class CommandSource(StrEnum):
    SUPLA = "supla"
    PANEL = "panel"
    ROOM = "room"
    """The thermostat of the gateway (``gateway.thermostat``)."""


class ChangeSource(StrEnum):
    """Where the last change of the confirmed state came from (U7 E1, E2, BR5.5).

    ``supla``, ``panel`` or ``room``: the read confirmed a command from there (the
    newest one when several). ``external``: at least one changed field
    confirms no command (remote, Smart Life). ``unknown``: a full read after
    a (re)connection, or nothing changed yet.
    """

    SUPLA = "supla"
    PANEL = "panel"
    ROOM = "room"
    EXTERNAL = "external"
    UNKNOWN = "unknown"


class BatchStatus(StrEnum):
    COLLECTING = "collecting"
    WRITING = "writing"
    CONFIRMING = "confirming"
    DONE = "done"


class JobKind(IntEnum):
    """Priority of a supervisor job, highest first (PD-U4-1)."""

    WRITE = 0
    CONFIRM_READ = 1
    ADMIN = 2
    POLL = 3


# --- C7 errors --------------------------------------------------------------------


class CoreError(Exception):
    """A C7 error; ``code`` is the name the adapters map to C3, C4 and C5 codes."""

    code: ClassVar[str] = "internal"

    def __init__(self, message: str, *, command_id: str | None = None) -> None:
        super().__init__(message)
        self.command_id = command_id


class UnknownDeviceError(CoreError):
    """No device with this id is configured."""

    code = "unknown_device"


class DeviceOfflineError(CoreError):
    """The device is not ``online``."""

    code = "device_offline"


class UnconfirmedFunctionError(CoreError):
    """The function is read-only: no evidence of level 1-3 (BR3.2)."""

    code = "unconfirmed_function"


class OutOfRangeError(CoreError):
    """A field the device does not have, a value out of range, or the wrong mode."""

    code = "out_of_range"


class DeviceBusyError(CoreError):
    """The device has an open batch or a command in progress (BR4.17)."""

    code = "device_busy"


class UnknownCommandError(CoreError):
    """``wait_result`` for an id that is unknown or older than 10 minutes."""

    code = "unknown_command"


class ResultTimeoutError(CoreError):
    """``wait_result`` waited ``timeout_s``; the command goes on."""

    code = "result_timeout"


class ResetRefusedError(CoreError):
    """``reset_device`` refused: 16 abandoned threads in the gateway (RD-U4-2)."""

    code = "reset_refused"


class SubscriptionOverflowError(CoreError):
    """The subscriber did not keep up with 1000 events and was disconnected (BR4.14)."""

    code = "subscription_overflow"


# --- HVAC state helpers -----------------------------------------------------------


def flatten_changes(changes: Mapping[str, Any]) -> dict[str, Any]:
    """``{"features": {"turbo": true}}`` becomes ``{"features.turbo": true}``."""
    flat: dict[str, Any] = {}
    for key, value in changes.items():
        if key == FEATURES and isinstance(value, Mapping):
            for name, item in value.items():
                flat[f"{FEATURES}.{name}"] = item
        else:
            flat[key] = value
    return flat


def nest_state(flat: Mapping[str, Any]) -> dict[str, Any]:
    """The C3 ``HvacState`` shape of a flat state."""
    nested: dict[str, Any] = {}
    for key, value in flat.items():
        if key.startswith(f"{FEATURES}."):
            nested.setdefault(FEATURES, {})[key[len(FEATURES) + 1 :]] = value
        else:
            nested[key] = value
    return nested


# --- device state -----------------------------------------------------------------


@dataclass
class DeviceState:
    """Full state model of one device (FR4.1, entities.md ``DeviceState``)."""

    device_id: str
    connection_state: ConnectionState
    desired_state: dict[str, Any] = field(default_factory=dict)
    pending_state: dict[str, Any] = field(default_factory=dict)
    confirmed_state: dict[str, Any] = field(default_factory=dict)
    last_published_state: dict[str, Any] | None = None
    state_revision: int = 0
    last_read_at: str | None = None
    protocol_version: str | None = None
    hint: str | None = None
    error_kind: ErrorKind | None = None
    next_retry_at: str | None = None
    last_change_source: ChangeSource = ChangeSource.UNKNOWN
    """Source of the last change of ``confirmed_state`` (U7 E1, BR5.5)."""
    last_change_at: str | None = None
    """Time of the read that made the last change; ``None`` before the first one."""


@dataclass(frozen=True)
class RawDpsSnapshot:
    """The last raw DPS of a device, unknown DPs included (BR3.5).

    ``device_hash`` (``dev-`` and 8 characters of SHA-256 of the Tuya
    device_id) and ``protocol_version`` are filled for C7 ``read_dps``
    (BR8.5); the full device_id never leaves the core.
    """

    device_id: str
    dps: Mapping[str, Any]
    read_at: str
    device_hash: str | None = None
    protocol_version: str | None = None


@dataclass(frozen=True)
class CommandResult:
    """Final result of a command (C7 ``wait_result``, C3 ``command_result``).

    ``state`` is the confirmed state in the C3 ``HvacState`` shape.
    """

    command_id: str
    status: CommandStatus
    state: dict[str, Any] | None = None
    superseded_by: str | None = None
    reason: str | None = None
    held: Mapping[str, Any] = field(default_factory=dict)
    """The settings (flat) waiting for the unit to be turned on, for the bridge."""


@dataclass(eq=False)
class Command:
    """One command from SUPLA or the panel (entities.md ``Command``); ``changes`` is flat."""

    command_id: str
    device_id: str
    source: CommandSource
    changes: dict[str, Any]
    created_at: str
    created_monotonic: float
    status: CommandStatus = CommandStatus.PENDING
    superseded_by: str | None = None
    reason: str | None = None
    batch_id: str | None = None
    completed_at: str | None = None
    live_fields: set[str] = field(default_factory=set)
    """Fields this command still owns in its batch (later commands take fields over)."""
    unresolved: set[str] = field(default_factory=set)
    """Fields this command still waits to see confirmed."""
    result: CommandResult | None = None
    waiters: list[asyncio.Future[CommandResult]] = field(default_factory=list)
    duplicate_waits: int = 0

    @property
    def final(self) -> bool:
        return self.status is not CommandStatus.PENDING


@dataclass(eq=False)
class FieldWatch:
    """One written field of a batch waiting for the confirming read (BR4.6)."""

    name: str
    value: Any
    previous: list[Any]
    """Values before the write: a read with one of them means the write has not landed yet."""
    commands: list[Command]


@dataclass(eq=False)
class WriteBatch:
    """Commands of one device merged in the quiet window (entities.md ``WriteBatch``)."""

    batch_id: str
    device_id: str
    opened_at: float
    last_command_at: float
    merged_changes: dict[str, Any] = field(default_factory=dict)
    owners: dict[str, Command] = field(default_factory=dict)
    commands: list[Command] = field(default_factory=list)
    watches: dict[str, FieldWatch] = field(default_factory=dict)
    status: BatchStatus = BatchStatus.COLLECTING
    written_at: float | None = None

    @property
    def previous_values(self) -> dict[str, list[Any]]:
        return {name: list(watch.previous) for name, watch in self.watches.items()}


# --- views and events -------------------------------------------------------------


@dataclass(frozen=True)
class ExtraChannel:
    """One extra SUPLA channel of a device (ENT-U5-1; C7 ``DeviceView``, C3 ``DeviceEntry``).

    ``offset`` and ``kind`` come from the stored allocation and never change;
    ``active``, ``access`` and ``values`` come from today's capabilities.
    """

    function: str
    kind: str
    offset: int
    active: bool
    access: str
    values: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "function": self.function,
            "kind": self.kind,
            "offset": self.offset,
            "active": self.active,
            "access": self.access,
        }
        if self.values is not None:
            data["values"] = list(self.values)
        return data


@dataclass(frozen=True)
class HeldValue:
    """A setting chosen while the unit is off; it is written after the unit is on."""

    value: Any
    source: CommandSource


@dataclass(frozen=True)
class PendingCommand:
    """A command of a device without a final result (U7 E1, BR4.4).

    ``changes`` (flat) holds only the fields the command still waits for.
    """

    command_id: str
    source: CommandSource
    changes: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "source": self.source.value,
            "changes": nest_state(self.changes),
        }


@dataclass(frozen=True)
class DeviceView:
    """One device as C3 ``DeviceEntry`` (C7 ``snapshot``); no secret fields.

    ``diagnostic_only`` is true for a device with the profile
    ``diagnostic-only`` (BR8.3): it is in the snapshot with its channel
    range, but the bridge creates no SUPLA channels for it.
    ``bridge_excluded`` (U5, SD-U5-3) is true for a device that does not fit
    the ``snapshot`` size budget; the bridge leaves it out like a
    ``diagnostic_only`` device. Neither field is part of C3 v2:
    ``bridge_entry`` gives the C3 shape.

    U7 (E1): ``pending`` (commands without a final result, oldest first),
    ``last_change_source`` and ``last_change_at`` (BR5.5) are only in
    ``to_dict`` (C7, C5 ``monitor``), never in ``bridge_entry`` (C3).
    """

    device_id: str
    name: str
    channel_first: int
    channel_size: int
    subdevice_id: int
    capabilities: Mapping[str, Any]
    state: Mapping[str, Any]
    connection_state: ConnectionState
    state_revision: int
    diagnostic_only: bool = False
    extra_channels: tuple[ExtraChannel, ...] = ()
    bridge_excluded: bool = False
    pending: tuple[PendingCommand, ...] = ()
    last_change_source: ChangeSource = ChangeSource.UNKNOWN
    last_change_at: str | None = None
    held: Mapping[str, Any] = field(default_factory=dict)
    """Settings (flat) waiting for the unit to be turned on."""

    @property
    def on_bridge(self) -> bool:
        """``True`` when the bridge sends this device to the SUPLA process."""
        return not (self.diagnostic_only or self.bridge_excluded)

    def bridge_entry(self) -> dict[str, Any]:
        """The C3 v2 ``DeviceEntry`` of this device.

        SUPLA has no "waiting" state, so its channels show the held settings.
        """
        return {
            "device_id": self.device_id,
            "name": self.name,
            "channel_range": {"first": self.channel_first, "size": self.channel_size},
            "subdevice_id": self.subdevice_id,
            "capabilities": {key: dict(value) for key, value in self.capabilities.items()},
            "extra_channels": [channel.to_dict() for channel in self.extra_channels],
            "state": nest_state({**self.state, **self.held}),
            "connection_state": self.connection_state.value,
            "state_revision": self.state_revision,
        }

    def to_dict(self) -> dict[str, Any]:
        """The C7 view: the C3 entry plus ``diagnostic_only``, ``bridge_excluded`` and E1."""
        return {
            **self.bridge_entry(),
            "state": nest_state(self.state),
            "held": nest_state(self.held),
            "diagnostic_only": self.diagnostic_only,
            "bridge_excluded": self.bridge_excluded,
            "pending": [command.to_dict() for command in self.pending],
            "last_change_source": self.last_change_source.value,
            "last_change_at": self.last_change_at,
        }


class Event:
    """Base of the C7 events; ``kind`` is the C7 event name."""

    kind: ClassVar[str] = ""

    @property
    def target(self) -> str | None:
        """The device the event is about; ``None`` for a snapshot."""
        value = getattr(self, "device_id", None)
        return value if isinstance(value, str) else None

    def to_dict(self) -> dict[str, Any]:  # pragma: no cover - every subclass overrides it
        raise NotImplementedError


@dataclass(frozen=True)
class SnapshotEvent(Event):
    kind: ClassVar[str] = "Snapshot"
    devices: tuple[DeviceView, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "devices": [device.to_dict() for device in self.devices]}


@dataclass(frozen=True)
class DeviceAddedEvent(Event):
    kind: ClassVar[str] = "DeviceAdded"
    device: DeviceView

    @property
    def target(self) -> str | None:
        return self.device.device_id

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "device": self.device.to_dict()}


@dataclass(frozen=True)
class DeviceUpdatedEvent(Event):
    """The name or picture of a device changed (panel); the bridge ignores it."""

    kind: ClassVar[str] = "DeviceUpdated"
    device: DeviceView

    @property
    def target(self) -> str | None:
        return self.device.device_id

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "device": self.device.to_dict()}


@dataclass(frozen=True)
class DeviceRemovedEvent(Event):
    kind: ClassVar[str] = "DeviceRemoved"
    device_id: str
    reserved: bool

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "device_id": self.device_id, "reserved": self.reserved}


@dataclass(frozen=True)
class StateUpdateEvent(Event):
    """Confirmed state of a device; U7 (E2) adds ``source`` and ``last_change_at`` (BR5.5)."""

    kind: ClassVar[str] = "StateUpdate"
    device_id: str
    state: Mapping[str, Any]
    connection_state: ConnectionState
    state_revision: int
    source: ChangeSource = ChangeSource.UNKNOWN
    last_change_at: str | None = None
    held: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "device_id": self.device_id,
            "state": nest_state(self.state),
            "connection_state": self.connection_state.value,
            "state_revision": self.state_revision,
            "source": self.source.value,
            "last_change_at": self.last_change_at,
            "held": nest_state(self.held),
        }


@dataclass(frozen=True)
class CommandResultEvent(Event):
    kind: ClassVar[str] = "CommandResult"
    device_id: str
    result: CommandResult

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": self.kind,
            "device_id": self.device_id,
            "command_id": self.result.command_id,
            "status": self.result.status.value,
            "state": self.result.state,
        }
        if self.result.superseded_by:
            data["superseded_by"] = self.result.superseded_by
        if self.result.reason:
            data["reason"] = self.result.reason
        return data


@dataclass(frozen=True)
class ConnectionEvent(Event):
    kind: ClassVar[str] = "Connection"
    device_id: str
    connection_state: ConnectionState
    error_kind: ErrorKind | None
    hint: str | None
    next_retry_at: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "device_id": self.device_id,
            "connection_state": self.connection_state.value,
            "error_kind": self.error_kind.value if self.error_kind else None,
            "hint": self.hint,
            "retry_at": self.next_retry_at,
        }


@dataclass(frozen=True)
class RawDpsEvent(Event):
    """Raw DPS that changed in one report or read, unknown DPs included (BR8.4).

    Only subscribers that ask for it (``subscribe(raw=True)``) get it.
    ``changed`` maps each changed DP to its new value; ``dps`` is the whole
    raw snapshot after the change.
    """

    kind: ClassVar[str] = "RawDps"
    device_id: str
    changed: Mapping[str, Any]
    dps: Mapping[str, Any]
    at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "device_id": self.device_id,
            "changed": dict(self.changed),
            "dps": dict(self.dps),
            "at": self.at,
        }


@dataclass(frozen=True)
class ResetResult:
    """Result of ``reset_device`` (C5, C7 ``Admin.reset_device``)."""

    device_id: str
    released_threads: int
    gateway_abandoned_threads: int
    supervisor_generation: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "released_threads": self.released_threads,
            "gateway_abandoned_threads": self.gateway_abandoned_threads,
            "supervisor_generation": self.supervisor_generation,
        }
