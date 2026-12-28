"""C7 to C4 mapping: ``PanelCore``, DTOs, errors by class, BR6.7 fields, redacted JSON (S13).

- ``PanelCore`` is the narrow C7 protocol the panel uses (functional-spec.md
  section 5 plus E5, E7 and E9). It has no ``raw_write`` and no ``discover``
  (S14, BR4.1); ``CoreRuntime`` fits it structurally.
- ``error_for`` maps C7 exceptions by class, subclasses first, never by the
  text of a message; anything unknown is 500 ``internal_error``.
- ``field_for`` maps a core validation path to the C4 field (BR6.7), exact
  paths only; the variable parts are a whole ``id`` or ``profile_id``.
- ``json_response`` and ``error_response`` run every document through the
  redaction list; error messages are fixed English texts by ``code``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web

from gateway.backup import BackupInfo, BackupOptions
from gateway.core import (
    ChannelRangeFullError,
    ConfirmIdMismatchError,
    ConflictActiveIdError,
    CoreValidationError,
    DeviceConfigView,
    NewDevice,
    PanelFileUnusableError,
    PauseRefusedError,
    ProfileSummary,
    Reservation,
    ReservationInUseError,
    SecretStoreLockedError,
    TestConnectionResult,
)
from gateway.observability.errors import ErrorEvent
from gateway.observability.redaction import RedactionList
from gateway.observability.status import DeviceStatus, GatewayStatus
from gateway.profiles.library import ProfileLibrary
from gateway.schedules import ScheduleRecord
from gateway.state.model import (
    CommandResult,
    DeviceBusyError,
    DeviceOfflineError,
    DeviceView,
    OutOfRangeError,
    RawDpsSnapshot,
    ResetRefusedError,
    ResetResult,
    UnconfirmedFunctionError,
    UnknownDeviceError,
    nest_state,
)
from gateway.state.statesync import PrecheckResult, Subscription
from gateway.transport.base import DiscoveredDevice

LOG = logging.getLogger("gateway.panel")

MESSAGES: Mapping[str, str] = {
    "password_required": "Set a panel password to use this function.",
    "password_invalid": "The panel password file cannot be used; see the gateway log.",
    "unauthorized": "Log in to the panel.",
    "busy": "Too many logins at once; try again in a moment.",
    "forbidden_origin": "The request did not come from the panel.",
    "payload_too_large": "The request body is too large.",
    "too_many_streams": "Too many open event streams.",
    "rate_limited": "Too many changes in a short time; try again in a moment.",
    "not_found": "Not found.",
    "conflict_active_id": "A device with this id already exists.",
    "validation_error": "The gateway rejected the data.",
    "device_offline": "The device is offline.",
    "unconfirmed_function": "This function is not confirmed for this model yet.",
    "out_of_range": "The value is out of range.",
    "secret_store_locked": "The secret store is locked.",
    "panel_file_unusable": "devices.panel.yaml has errors.",
    "reservation_active": "The channel range belongs to a configured device.",
    "confirm_mismatch": "The confirmation does not match the device id.",
    "reset_refused": "The device cannot be restarted now.",
    "channel_range_full": "No free SUPLA channel is left in the device's channel range.",
    "pause_refused": "The device does not connect now, so it cannot be paused.",
    "capture_active": "A capture session is already running for this device.",
    "invalid_step_action": "This action does not fit the capture session now.",
    "invalid_image": "The picture cannot be used; the field says why.",
    "internal_error": "Internal error; see the gateway log.",
}


class PanelCore(Protocol):
    """The C7 methods the panel uses; no ``raw_write`` and no ``discover`` (S14)."""

    library: ProfileLibrary | None

    def subscribe(self, raw: bool = False) -> Subscription: ...

    def snapshot(self) -> list[DeviceView]: ...

    def connection_states(self) -> dict[str, str]: ...

    def precheck_command(
        self, device_id: str, changes: Mapping[str, Any], command_id: str | None = None
    ) -> PrecheckResult: ...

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

    def list_devices(self) -> list[DeviceConfigView]: ...

    def list_profiles(self) -> list[ProfileSummary]: ...

    async def add_device(self, new: NewDevice) -> DeviceConfigView: ...

    async def remove_device(self, device_id: str) -> None: ...

    async def list_reservations(self) -> list[Reservation]: ...

    async def release_reservation(self, device_id: str, confirm_id: str) -> None: ...

    async def test_connection(self, new: NewDevice) -> TestConnectionResult: ...

    def status(self) -> GatewayStatus: ...

    def recent_errors(self, limit: int = 100) -> list[ErrorEvent]: ...

    def report_problem(self, source: str, problem: str | None) -> None: ...

    async def read_dps(self, device_id: str) -> RawDpsSnapshot: ...

    async def reset_device(self, device_id: str) -> ResetResult: ...

    async def discover(self, timeout_s: float) -> list[DiscoveredDevice]: ...

    def device_hashes(self) -> dict[str, str]: ...

    async def save_profile(self, profile_id: str, text: str) -> ProfileSummary: ...

    async def change_profile(self, device_id: str, profile_id: str) -> DeviceConfigView: ...

    def schedule(self, device_id: str) -> ScheduleRecord | None: ...

    async def device_history(
        self, device_id: str, start: int, end: int
    ) -> dict[str, Any] | None: ...

    async def history_batch(
        self, device_id: str, after: int, end: int
    ) -> list[tuple[Any, ...]]: ...

    async def energy_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]: ...

    async def device_journal(
        self, device_id: str, start_ms: int, end_ms: int, kinds: tuple[str, ...]
    ) -> list[dict[str, Any]] | None: ...

    async def connection_quality(self, device_id: str, hours: int) -> dict[str, Any]: ...

    def device_comparison(self, device_id: str) -> dict[str, Any]: ...

    async def check_connection(self, device_id: str) -> dict[str, Any]: ...

    async def update_connection(
        self,
        device_id: str,
        *,
        local_key: str | None = None,
        tuya_device_id: str | None = None,
        address: str | None = None,
    ) -> dict[str, Any]: ...

    async def rename_device(self, device_id: str, name: str | None) -> DeviceConfigView: ...

    async def set_supla_channel(
        self, device_id: str, function: str, enabled: bool | None
    ) -> DeviceConfigView: ...

    async def set_quiet_commands(self, device_id: str, enabled: bool) -> DeviceConfigView: ...

    async def set_room_sensor(
        self, device_id: str, setting: Mapping[str, Any] | None
    ) -> DeviceConfigView: ...

    async def accept_dp_change(self, device_id: str) -> DeviceConfigView: ...

    async def pause_device(self, device_id: str, minutes: int | None) -> DeviceConfigView: ...

    async def create_backup(self, password: str, options: BackupOptions) -> BackupInfo: ...

    def backups(self) -> list[tuple[str, int]]: ...

    def backup_file(self, name: str) -> Path | None: ...

    async def set_device_image(
        self, device_id: str, fmt: str, data: bytes, off: bool = False
    ) -> DeviceConfigView: ...

    def drop_held(self, device_id: str) -> None: ...

    async def remove_device_image(self, device_id: str, off: bool = False) -> DeviceConfigView: ...

    async def device_image(
        self, device_id: str, off: bool = False
    ) -> tuple[bytes, str, str] | None: ...


# --- errors ------------------------------------------------------------------------


class ApiError(Exception):
    """An error answer of C4; ``field`` names a C4 field, never a value."""

    def __init__(
        self,
        status: int,
        code: str,
        field: str | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.field = field
        self.retry_after = retry_after


ERRORS_BY_CLASS: Sequence[tuple[type[BaseException], int, str]] = (
    (UnknownDeviceError, 404, "not_found"),
    (DeviceOfflineError, 409, "device_offline"),
    (UnconfirmedFunctionError, 422, "unconfirmed_function"),
    (OutOfRangeError, 422, "out_of_range"),
    (SecretStoreLockedError, 409, "secret_store_locked"),
    (CoreValidationError, 422, "validation_error"),
    (ConflictActiveIdError, 409, "conflict_active_id"),
    (ReservationInUseError, 409, "reservation_active"),
    (ConfirmIdMismatchError, 422, "confirm_mismatch"),
    (ResetRefusedError, 409, "reset_refused"),
    (PanelFileUnusableError, 409, "panel_file_unusable"),
    (DeviceBusyError, 409, "busy"),
    (ChannelRangeFullError, 409, "channel_range_full"),
    (PauseRefusedError, 409, "pause_refused"),
)
"""Subclasses before their parents (``SecretStoreLockedError`` before ``CoreValidationError``)."""


_EXACT_FIELDS: Mapping[str, str] = {
    "id": "id",
    "connection.secret_ref": "id",
    "name": "name",
    "connection.address": "address",
    "profile": "profile_id",
    "connection.protocol_version": "protocol_version",
    "device_id": "device_id",
    "local_key": "local_key",
    "function": "function",
    "channel_id": "channel_id",
    "via": "via",
    "mode": "mode",
    "start_at": "start_at",
    "control": "control",
    "stop_at": "stop_at",
}
_PROFILE_FILE_RE = re.compile(r".*/[A-Za-z0-9._-]+\.yaml")
_PROFILE_LABEL_RE = re.compile(r"profile [A-Za-z0-9._-]+")
_CHANNEL_RANGE_RE = re.compile(r"devices\.[a-z0-9-]+")


def field_for(path: str) -> str | None:
    """BR6.7: the C4 field for a core validation path; ``None`` outside the table."""
    if path in _EXACT_FIELDS:
        return _EXACT_FIELDS[path]
    if _PROFILE_FILE_RE.fullmatch(path) or _PROFILE_LABEL_RE.fullmatch(path):
        return "profile_id"
    if _CHANNEL_RANGE_RE.fullmatch(path):
        return "channel_range"
    return None


def error_for(error: BaseException) -> ApiError:
    """The C4 error of a C7 exception, by class only."""
    for kind, status, code in ERRORS_BY_CLASS:
        if isinstance(error, kind):
            field = None
            if isinstance(error, CoreValidationError) and code == "validation_error":
                field = field_for(error.issues[0].field) if error.issues else None
            return ApiError(status, code, field)
    return ApiError(500, "internal_error")


# --- responses -------------------------------------------------------------------


def dumps(data: Any, redaction: RedactionList) -> str:
    return json.dumps(redaction.redact_obj(data), ensure_ascii=False, separators=(",", ":"))


def json_response(
    data: Any,
    redaction: RedactionList,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
) -> web.Response:
    """The only JSON answer of the panel: redacted before encoding (S13)."""
    return web.Response(
        text=dumps(data, redaction),
        status=status,
        content_type="application/json",
        headers=headers,
    )


def error_response(error: ApiError, redaction: RedactionList) -> web.Response:
    body: dict[str, Any] = {"code": error.code, "message": MESSAGES[error.code]}
    if error.field is not None:
        body["field"] = error.field
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after is not None else None
    return json_response(body, redaction, error.status, headers)


# --- DTOs ------------------------------------------------------------------------


def config_error(status: DeviceStatus | None) -> dict[str, str] | None:
    """``Device.config_error`` from the rendered issue ``field: expected X (note)``."""
    if status is None or not status.validation_error:
        return None
    first = status.validation_error.split("; ")[0]
    field, _, rest = first.partition(": expected ")
    expected, _, note = rest.partition(" (")
    return {"field": field, "value": note.rstrip(")"), "expected": expected}


def device_dto(
    config: DeviceConfigView | None,
    view: DeviceView | None,
    status: DeviceStatus | None,
) -> dict[str, Any]:
    """C4 ``Device`` from the configuration, the live view and the status entry."""
    if config is not None:
        device_id, name, origin = config.device_id, config.name, config.origin
        connection = config.connection_state
    elif view is not None:
        device_id, name, origin = view.device_id, view.name, "yaml"
        connection = view.connection_state.value
    elif status is not None:
        device_id, name, origin = status.device_id, status.name, status.origin
        connection = status.connection_state
    else:
        raise ValueError("a device needs a configuration, a view or a status")
    if view is not None:
        connection = view.connection_state.value
    pending = [command.to_dict() for command in view.pending] if view else []
    return {
        "id": device_id,
        "name": name,
        "profile_id": config.profile_id if config else None,
        "address": config.address if config else None,
        "origin": origin,
        "connection_state": connection,
        "config_error": config_error(status),
        "capabilities": {k: dict(v) for k, v in view.capabilities.items()} if view else {},
        "state": nest_state(view.state) if view else {},
        "held": nest_state(view.held) if view else {},
        "state_revision": view.state_revision if view else 0,
        "diagnostic_only": view.diagnostic_only if view else False,
        "protocol_version": config.protocol_version if config else None,
        "pending": pending[-1] if pending else None,
        "pending_commands": pending,
        "last_change_source": view.last_change_source.value if view else "unknown",
        "last_change_at": view.last_change_at if view else None,
        "image": config.image if config else None,
        "image_off": config.image_off if config else None,
        "file_name": config.file_name if config else None,
        "supla_channels": [dict(item) for item in config.supla_channels] if config else [],
        "supla_channel_room": config.supla_channel_room if config else None,
        "quiet_commands": config.quiet_commands if config else None,
        "room_sensor": config.room_sensor if config else None,
        "paused_until": config.paused_until if config else None,
        "dp_change": config.dp_change if config else None,
        "energy": config.energy if config else None,
    }


def devices_dto(core: PanelCore) -> list[dict[str, Any]]:
    """Every device: configured ones, then the rejected entries of the status."""
    views = {view.device_id: view for view in core.snapshot()}
    statuses = {item.device_id: item for item in core.status().devices}
    devices = []
    seen: set[str] = set()
    for config in core.list_devices():
        seen.add(config.device_id)
        devices.append(
            device_dto(config, views.get(config.device_id), statuses.get(config.device_id))
        )
    for device_id, status in statuses.items():
        if device_id not in seen:
            devices.append(device_dto(None, None, status))
    return devices


def connection_result_dto(new: NewDevice, result: TestConnectionResult) -> dict[str, Any]:
    """BR6.2: C7 ``ok``/``error_kind`` to C4 ``TestConnectionResult.result``."""
    if result.ok:
        if new.protocol_version == "auto" and not result.protocol_version:
            return {"result": "unknown_protocol", "protocol_version": None, "dps_count": 0}
        version = result.protocol_version or new.protocol_version
        return {"result": "ok", "protocol_version": version, "dps_count": result.dps_count}
    if result.error_kind == "auth":
        kind = "auth_error"
    else:
        if result.error_kind not in ("timeout", "network"):
            LOG.warning("test connection unknown error_kind=%s", result.error_kind)
        kind = "timeout"
    return {"result": kind, "protocol_version": None, "dps_count": 0}
