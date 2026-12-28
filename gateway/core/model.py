"""Errors, inputs and views of the core API (C7). No view has a secret field (SD-U4-2)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from gateway.dp_watch import DpChange
from gateway.registry.config import (
    PANEL_FILE,
)
from gateway.secrets.env import (
    RUN_SECRETS_DIR,
)
from gateway.state.model import (
    CoreError,
)
from gateway.transport.base import TuyaTransport
from gateway.validation import ValidationIssue


class CoreValidationError(CoreError):
    """``ValidationError`` of C7: the input or the state does not allow the operation."""

    code = "validation_error"

    def __init__(self, message: str, issues: Sequence[ValidationIssue] = ()) -> None:
        super().__init__(message)
        self.issues = tuple(issues)


class ConflictActiveIdError(CoreError):
    """``add_device`` with an id that already has an entry in a configuration file."""

    code = "conflict_active_id"


class ReservationInUseError(CoreError):
    """``ReservationActive`` of C7: the range is active or its id is still configured."""

    code = "reservation_active"


class ConfirmIdMismatchError(CoreError):
    """``ConfirmMismatch`` of C7: ``confirm_id`` is not the device id."""

    code = "confirm_mismatch"


class PauseRefusedError(CoreError):
    """The device does not connect now (disabled, configuration error), so it cannot pause."""

    code = "pause_refused"


@dataclass
class Pause:
    until: datetime
    task: asyncio.Task[None]


class ChannelRangeFullError(CoreError):
    """No free ``features.*`` channel in the device's range for a new SUPLA channel."""

    code = "channel_range_full"


class StorageError(CoreError):
    """A file on the data volume could not be written; nothing was changed."""

    code = "internal_error"


class SecretStoreLockedError(CoreValidationError):
    """``SecretStoreLocked`` of C7 (U7 E3): the secret store is locked.

    A subclass of ``CoreValidationError``, so code that catches the parent
    works as before; the panel maps it by class to 409.
    """

    code = "secret_store_locked"


class PanelFileUnusableError(StorageError):
    """``PanelFileUnusable`` of C7 (U7 E4): ``devices.panel.yaml`` is damaged or has
    rejected entries, so the core does not write it.
    """

    code = "panel_file_unusable"


@dataclass(frozen=True)
class NewDevice:
    """A device added from the panel (C7 ``add_device``, C4 ``NewDevice``)."""

    device_id: str
    name: str
    profile_id: str
    address: str
    tuya_device_id: str = field(repr=False)
    local_key: str = field(repr=False)
    protocol_version: str = "auto"


@dataclass(frozen=True)
class DeviceConfigView:
    """A configuration entry for the panel and the CLI; secrets are never in it.

    ``device_hash`` is ``dev-`` and 8 characters of SHA-256 of the Tuya
    device_id (``None`` while the secrets are unknown); ``protocol_version``
    is the configured or detected version (BR8.5).
    """

    device_id: str
    name: str
    profile_id: str
    address: str
    enabled: bool
    origin: str
    connection_state: str
    secrets_masked: bool = True
    device_hash: str | None = None
    protocol_version: str | None = None
    image: dict[str, str] | None = None
    """Kind, version and source of the device's picture (panel), ``None`` without one."""
    image_off: dict[str, str] | None = None
    """The optional second picture, for the unit turned off."""
    file_name: str | None = None
    """For a ``gateway.yaml`` device renamed in the panel: the name in the file."""
    dp_change: dict[str, Any] | None = None
    """The device's DP set or protocol changed since its baseline (``dp_watch``)."""
    energy: dict[str, Any] | None = None
    """Energy use per day (``gateway.energy``); ``None`` when the profile has no meter."""
    supla_channels: tuple[dict[str, Any], ...] = ()
    """``features.*`` that may have a SUPLA channel: ``function``, ``enabled``
    (now), ``default`` (as the profile says) and ``has_channel`` (a slot
    exists in the range, so it can always be turned on again)."""
    paused_until: str | None = None
    """While the gateway keeps off the unit for another client (``pause_device``): when it
    comes back (UTC, ISO 8601); ``None`` when it is not paused."""
    supla_channel_room: dict[str, int] | None = None
    """Room for extra channels in the range: ``total``, ``used``, ``free``;
    ``None`` while the device has no range."""
    quiet_commands: bool | None = None
    """The panel setting "quiet commands"; ``None`` when the profile has no ``quiet_command``."""
    room_sensor: dict[str, Any] | None = None
    """The room thermometer: last reading, advice (``gateway.room``) and thermostat."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "profile_id": self.profile_id,
            "address": self.address,
            "enabled": self.enabled,
            "origin": self.origin,
            "connection_state": self.connection_state,
            "secrets_masked": self.secrets_masked,
            "device_hash": self.device_hash,
            "protocol_version": self.protocol_version,
            "image": self.image,
            "image_off": self.image_off,
            "file_name": self.file_name,
            "supla_channels": [dict(item) for item in self.supla_channels],
            "supla_channel_room": self.supla_channel_room,
            "quiet_commands": self.quiet_commands,
            "room_sensor": self.room_sensor,
            "paused_until": self.paused_until,
            "dp_change": self.dp_change,
            "energy": self.energy,
        }


def dp_change_dict(change: DpChange, functions: Mapping[str, list[str]]) -> dict[str, Any]:
    """A ``DpChange`` for the panel; ``functions``: DP id -> profile functions on it."""
    missing = change.missing
    return {
        "since": change.since,
        "baseline_since": change.baseline.since,
        "protocol_before": change.baseline.protocol_version,
        "protocol_now": change.protocol_version,
        "added": list(change.added),
        "missing": list(missing),
        "missing_functions": sorted({name for dp in missing for name in functions.get(dp, [])}),
        "unknown_added": [dp for dp in change.added if dp not in functions],
    }


@dataclass(frozen=True)
class Reservation:
    """A reserved channel range (C7 ``list_reservations``, C4 ``Reservation``)."""

    device_id: str
    first_channel: int
    range_size: int
    subdevice_id: int | None
    reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "channel_range": {"first": self.first_channel, "size": self.range_size},
            "subdevice_id": self.subdevice_id,
            "reason": self.reason,
            "active": False,
        }


@dataclass(frozen=True)
class TestConnectionResult:
    """Result of ``test_connection`` (BR1.13); ``error_kind`` is timeout, auth or network."""

    __test__ = False  # not a pytest test class

    ok: bool
    error_kind: str | None
    protocol_version: str | None
    dps_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_kind": self.error_kind,
            "protocol_version": self.protocol_version,
            "dps_count": self.dps_count,
        }


@dataclass(frozen=True)
class ProfileSummary:
    """One loaded profile for the panel's add form (C7 E5, U7 BR6.1).

    ``usable`` is false for a ``test_only`` profile when the transport is not
    ``fake`` (``check_transport``); the panel does not offer it then.
    """

    profile_id: str
    diagnostic_only: bool
    test_only: bool
    usable: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "diagnostic_only": self.diagnostic_only,
            "test_only": self.test_only,
            "usable": self.usable,
        }


@dataclass(frozen=True)
class CorePaths:
    """Files of the core; the defaults are the container layout."""

    config: Path = Path("/config/gateway.yaml")
    data_dir: Path = Path("/data")
    profiles_dir: Path = Path("/app/profiles")
    secrets_dir: Path = RUN_SECRETS_DIR

    @property
    def panel_file(self) -> Path:
        return self.data_dir / PANEL_FILE

    @property
    def secret_store_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def volume_profiles(self) -> Path:
        return self.data_dir / "profiles"


TransportBuilder = Callable[[], TuyaTransport]
