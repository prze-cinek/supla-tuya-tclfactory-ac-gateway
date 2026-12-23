"""Core library API (contract C7): StateSync, DeviceRegistry, Observability and Admin.

``CoreRuntime.open`` runs the start of the core (WF1): it reads
``gateway.yaml`` and ``devices.panel.yaml``, unlocks the secret store,
reconciles it with both files, loads the profile library, assigns channel
ranges and prepares one ``DeviceSpec`` per device entry. ``start`` starts
the supervisors. The bridge (U5), the panel (U7), the CLI (U3) and the admin
socket use only the methods of this class.

Panel operations (WF5-WF7):

- ``add_device`` refuses an id that has any entry in either file
  (``ConflictActiveIdError``), writes the secrets to the store, the entry
  (with ``secret_ref`` only) to ``devices.panel.yaml`` and the range to
  ``channels.json``, in this order, under the single volume writer; a
  failure undoes the earlier writes. Then the supervisor starts and
  ``DeviceAdded`` is published.
- ``remove_device`` works only for panel entries and keeps the range
  reserved.
- ``test_connection`` probes a new device with a temporary transport and
  writes nothing.

Admin extensions of U3 (BR8.2, BR8.5): ``discover`` listens for Tuya
broadcasts in a worker thread, one discovery at a time; ``list_devices``
and ``read_dps`` carry ``device_hash`` and ``protocol_version``.

Panel extensions of U7 (C7 E3-E7, E9, all additive in ``v1``):
``SecretStoreLockedError`` and ``PanelFileUnusableError`` are subclasses of
the errors raised before, ``list_profiles`` lists the loaded profiles,
``report_problem`` adds a problem of one source to ``status().problems``
and ``precheck_command`` checks a command without side effects.

Every view returned here is a type without secret fields (SD-U4-2).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Concatenate

import yaml

from gateway import __version__
from gateway.backup import (
    BACKUPS_DIR,
    BackupInfo,
    BackupOptions,
    backup_name,
    create_backup,
    list_backups,
    prune_backups,
)
from gateway.bridge import (
    BRIDGE_SNAPSHOT_TOO_LARGE,
    ENTRY_MAX_BYTES,
    MAX_LINE_BYTES,
    bridge_entry_size_max,
    snapshot_envelope_size,
)
from gateway.clock import Clock, RandomSource, SystemClock, system_random
from gateway.device_settings import NAME_MAX, DeviceNameError, DeviceSettingsStore, clean_name
from gateway.dp_watch import DpChange, DpWatchStore
from gateway.energy import EnergyStore
from gateway.held import HeldStore
from gateway.history import (
    FLUSH_S,
    HISTORY_FILE,
    SAMPLE_S,
    EnergySample,
    HistorySettings,
    HistoryStore,
    availability,
    sample_from_state,
)
from gateway.journal import JournalRecorder
from gateway.media import prepare_picture
from gateway.observability.errors import ErrorEvent, ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.observability.status import (
    REGISTRATION_HINT_LOG,
    DeviceStatus,
    GatewayStatus,
    StatusBoard,
    registration_hint,
)
from gateway.profiles.library import (
    DeviceProfile,
    ProfileError,
    ProfileLibrary,
    ProfileSource,
    channel_choice_functions,
    check_transport,
    parse_profile,
    validate_profile,
    with_channel_choices,
    with_quiet_commands,
)
from gateway.registry.channels import (
    EXTRA_CHANNEL_STORE_FAILED,
    AllocationStatus,
    ChannelAllocation,
    ChannelStore,
    ChannelStoreError,
    ConfirmMismatchError,
    DeviceRegistry,
    FeatureRoom,
    RegisteredDevice,
    ReservationActiveError,
    ReservedReason,
    UnknownReservationError,
    allocate,
    feature_room,
    list_reservations,
    release_reservation,
    reserve,
)
from gateway.registry.config import (
    CONFIG_SCHEMA,
    PANEL_FILE,
    DeviceConfig,
    DeviceOrigin,
    GatewayConfig,
    RejectedDevice,
    SecretSource,
    load_gateway_config,
    panel_document,
)
from gateway.registry.storage import VolumeWriter, ensure_data_dirs, write_atomic
from gateway.schedules import ScheduleBook, ScheduleRecord, record_from
from gateway.secrets.env import (
    RUN_SECRETS_DIR,
    DeviceSecrets,
    referenced_store_keys,
    resolve_reference,
)
from gateway.secrets.store import (
    SecretStore,
    SecretStoreError,
    StoreStatus,
    password_from_environment,
    reconcile,
)
from gateway.state.model import (
    CommandResult,
    ConnectionState,
    CoreError,
    DeviceBusyError,
    DeviceOfflineError,
    DeviceView,
    HeldValue,
    RawDpsSnapshot,
    ResetResult,
    SubscriptionOverflowError,
    UnknownDeviceError,
)
from gateway.state.statesync import (
    DeviceSpec,
    PrecheckResult,
    StateSync,
    Subscription,
    SyncSettings,
    device_view,
)
from gateway.state.supervisor import error_kind
from gateway.transport.base import DiscoveredDevice, TransportError, TuyaTransport, device_hash
from gateway.transport.factory import TransportFactory, TransportUnavailableError
from gateway.validation import ValidationIssue, validate, validator_for_definition

LOG = logging.getLogger("gateway.core")
HISTORY_SOURCE = "history"

YAML_DEFINED = "device defined in gateway.yaml; edit the file and restart"
DEVICE_SETTINGS_SOURCE = "device_settings"
ENERGY_SOURCE = "energy"
ENERGY_SAVE_S = 600.0
POWER_FRESH_S = 300.0
DP_WATCH_SOURCE = "dp_watch"
REGISTERED_CHANNELS_FILE = "channels-registered.json"
FIXED_CHANNEL_OFFSETS = 2
"""Offsets 0 (HVAC) and 1 (thermometer) are planned apart from the extra channels."""
CHECK_WAIT_FACTOR = 3
CHECK_POLL_S = 0.5
PROFILE_FILE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{1,63}")
MIN_DISCOVERY_S = 1
MAX_DISCOVERY_S = 60
PAUSE_MIN_MINUTES = 1
PAUSE_MAX_MINUTES = 720
"""A pause lasts 1 minute to 12 hours; a restart of the gateway ends it."""
PAUSE_UNIT_S = 60.0


# --- errors --------------------------------------------------------------------------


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
class _Pause:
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


# --- input and views (no secret fields) -------------------------------------------------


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
            "paused_until": self.paused_until,
            "dp_change": self.dp_change,
            "energy": self.energy,
        }


def _dp_change_dict(change: DpChange, functions: Mapping[str, list[str]]) -> dict[str, Any]:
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


def _one_change_at_a_time[**P, T](
    method: Callable[Concatenate[CoreRuntime, P], Awaitable[T]],
) -> Callable[Concatenate[CoreRuntime, P], Coroutine[Any, Any, T]]:
    """Run a change of the devices or their files after the one in progress.

    Such a method checks, builds the new file content and saves it with awaits
    in between: two at once would write over each other's result. These methods
    never call one another (the lock is not reentrant).
    """

    @functools.wraps(method)
    async def run(self: CoreRuntime, /, *args: P.args, **kwargs: P.kwargs) -> T:
        async with self._change_lock:
            return await method(self, *args, **kwargs)

    return run


class CoreRuntime:
    """The C7 API of the core process."""

    def __init__(
        self,
        paths: CorePaths,
        environ: Mapping[str, str],
        *,
        redaction: RedactionList,
        error_log: ErrorLog,
        clock: Clock | None = None,
        random: RandomSource | None = None,
        bridge_line_limit: int = MAX_LINE_BYTES,
    ) -> None:
        self.paths = paths
        self.environ = dict(environ)
        self.redaction = redaction
        self.error_log = error_log
        self.clock = clock or SystemClock()
        self.random = random or system_random()
        self.writer = VolumeWriter(paths.data_dir)
        self.board = StatusBoard()
        self.schedules = ScheduleBook()
        """SUPLA weekly schedules per device, read only (panel preview)."""
        self.channels = ChannelStore(paths.data_dir)
        self.registry: DeviceRegistry | None = None
        self.bridge_line_limit = bridge_line_limit
        """Longest ``snapshot`` line the budget admits (SD-U5-3; tests lower it)."""
        self._bridge_used = snapshot_envelope_size() - 1
        self._bridge_devices = 0
        self.config: GatewayConfig | None = None
        self.store: SecretStore | None = None
        self.library: ProfileLibrary | None = None
        self.transports: TransportFactory | None = None
        self.sync: StateSync | None = None
        self.bridge_probe: Callable[[], bool] | None = None
        self.update_probe: Callable[[], Mapping[str, Any]] | None = None
        self.supla_process_probe: Callable[[], Mapping[str, Any]] | None = None
        """State of the SUPLA process for ``status()`` (U6 OD-U6-5), set by ``gateway run``."""
        self.channel_error: str | None = None
        self.history: HistoryStore | None = None
        """Temperature and humidity history (``data/history.sqlite3``); ``None`` when off."""
        self._history_waiting: HistoryStore | None = None
        """A history that could not be opened at the start; tried again every ``FLUSH_S``."""
        self._history_retry: asyncio.Task[None] | None = None
        self._history_task: asyncio.Task[None] | None = None
        self.device_settings = DeviceSettingsStore(paths.data_dir)
        self.held_store = HeldStore(paths.data_dir)
        self.energy = EnergyStore(paths.data_dir)
        self._energy_saved_at: float | None = None
        self._power: dict[str, tuple[float, int | None]] = {}
        """When (monotonic) and what mean power the last window of a device had."""
        self.dp_watch = DpWatchStore(paths.data_dir)
        self._background: set[asyncio.Task[None]] = set()
        self._pauses: dict[str, _Pause] = {}
        """Devices the gateway keeps off for another client, until when (not saved)."""
        self._change_lock = asyncio.Lock()
        """Held by every method that changes the devices (``_one_change_at_a_time``)."""
        self._backup_lock = asyncio.Lock()
        """Names given in the panel to ``gateway.yaml`` devices and device pictures."""
        self._file_names: dict[str, str] = {}
        self._journal_task: asyncio.Task[None] | None = None
        self._devices: dict[str, DeviceConfig] = {}
        self._rejected: list[RejectedDevice] = []
        self._hashes: dict[str, str] = {}
        self._discovery = asyncio.Semaphore(1)
        self._reported: dict[str, str] = {}
        """Problems reported through ``report_problem`` (C7 E7), by source."""

    # --- start (WF1) -------------------------------------------------------------------

    @classmethod
    async def open(
        cls,
        paths: CorePaths,
        environ: Mapping[str, str],
        *,
        redaction: RedactionList,
        error_log: ErrorLog,
        clock: Clock | None = None,
        random: RandomSource | None = None,
        bridge_line_limit: int = MAX_LINE_BYTES,
    ) -> CoreRuntime:
        """Load everything; raise ``ConfigError`` when ``gateway.yaml`` stops the gateway."""
        core = cls(
            paths,
            environ,
            redaction=redaction,
            error_log=error_log,
            clock=clock,
            random=random,
            bridge_line_limit=bridge_line_limit,
        )
        await core._load()
        return core

    async def _load(self) -> None:
        config = await asyncio.to_thread(
            load_gateway_config, self.paths.config, self.paths.panel_file, self.environ
        )
        self.config = config
        self.transports = TransportFactory(
            config.transport_kind,
            transport_call_s=config.transport_call_s,
            redaction=self.redaction,
        )
        try:
            await self.writer.run(lambda: ensure_data_dirs(self.paths.data_dir))
        except OSError as error:
            LOG.warning("data subdirectories cannot be created error=%s", error.strerror)
        await self._open_history()
        await self._load_device_settings()
        await self._load_dp_watch()
        await self.writer.run(self.energy.load)
        self.report_problem(ENERGY_SOURCE, self.energy.problem)
        config = self._named(config)
        self.config = config
        if config.panel_file_error is not None:
            LOG.error(
                "panel device file unusable %s",
                config.panel_file_error.render(),
                extra={"error_kind": "config"},
            )
        for rejected in config.rejected_devices:
            issues = "; ".join(issue.render() for issue in rejected.issues)
            LOG.error(
                "device rejected device=%s state=config_error %s",
                rejected.label,
                issues,
                extra={"error_kind": "config", "error_scope": rejected.label},
            )
        self.store = await self._open_store(config)
        self.library = ProfileLibrary(self.paths.profiles_dir, self.paths.volume_profiles)
        await asyncio.to_thread(self.library.load)
        registered = await self._register(config)
        self._devices = {device.device_id: device for device in config.devices}
        self._rejected = list(config.rejected_devices)
        specs = [self._spec(item) for item in registered]
        specs = await self.writer.run(lambda: [self._extra_channels(spec) for spec in specs])
        specs = self._apply_budget(specs)
        self.sync = StateSync(specs, SyncSettings.from_config(config), self.clock, self.random)
        self.sync.restore_held(await self.writer.run(self.held_store.load))
        self.sync.held_observer = self._save_held

    # --- extra channels and the snapshot budget (U5: BR2.1, SD-U5-3) ----------------------

    def _extra_channels(self, spec: DeviceSpec) -> DeviceSpec:
        """The spec with the extra channels of its profile (blocking: runs in the writer)."""
        profile = spec.profile
        if spec.allocation is None or profile is None or profile.diagnostic_only:
            return spec
        if self.registry is None:
            return spec
        device_id = spec.config.device_id
        try:
            allocation = self.registry.assign_extra_channels(device_id, profile.capabilities())
        except ChannelStoreError as error:
            LOG.error(
                "extra channels not assigned code=%s device=%s error=%s",
                EXTRA_CHANNEL_STORE_FAILED,
                device_id,
                error,
                extra={"error_kind": "config", "error_scope": device_id},
            )
            return spec
        return spec if allocation is None else replace(spec, allocation=allocation)

    def _apply_budget(self, specs: Sequence[DeviceSpec]) -> list[DeviceSpec]:
        """Admit devices by first channel while the worst-case ``snapshot`` fits (NFR2.17).

        A device whose own entry is larger than 8 KiB is left out alone; the
        first device that does not fit and every later one are left out too.
        The decision holds until the next start.
        """
        candidates = sorted(
            (
                (view, spec)
                for spec in specs
                if (view := device_view(spec)) is not None and not view.diagnostic_only
            ),
            key=lambda pair: pair[0].channel_first,
        )
        overflow = False
        excluded: dict[str, DeviceSpec] = {}
        for view, spec in candidates:
            size = bridge_entry_size_max(view)
            if size > ENTRY_MAX_BYTES:
                excluded[view.device_id] = self._exclude(spec, size, "entry larger than 8 KiB")
                continue
            overflow = overflow or not self._fits(size)
            if overflow:
                excluded[view.device_id] = self._exclude(spec, size, "snapshot line full")
                continue
            self._admit(size)
        return [excluded.get(spec.config.device_id, spec) for spec in specs]

    def _budget_new(self, spec: DeviceSpec) -> DeviceSpec:
        """The budget for a device added at run time (``add_device``)."""
        view = device_view(spec)
        if view is None or view.diagnostic_only:
            return spec
        size = bridge_entry_size_max(view)
        if size > ENTRY_MAX_BYTES:
            return self._exclude(spec, size, "entry larger than 8 KiB")
        if not self._fits(size):
            return self._exclude(spec, size, "snapshot line full")
        self._admit(size)
        return spec

    def _fits(self, size: int) -> bool:
        separator = 1 if self._bridge_devices else 0
        return self._bridge_used + separator + size <= self.bridge_line_limit

    def _admit(self, size: int) -> None:
        self._bridge_used += size + (1 if self._bridge_devices else 0)
        self._bridge_devices += 1

    def _exclude(self, spec: DeviceSpec, size: int, reason: str) -> DeviceSpec:
        device_id = spec.config.device_id
        message = (
            f"{BRIDGE_SNAPSHOT_TOO_LARGE}: not sent to the SUPLA process ({reason}; "
            f"entry up to {size} bytes, line limit {self.bridge_line_limit} bytes)"
        )
        LOG.error(
            "device not started device=%s state=config_error %s",
            device_id,
            message,
            extra={"error_kind": "config", "error_scope": device_id},
        )
        return replace(
            spec,
            bridge_excluded=True,
            initial_state=ConnectionState.CONFIG_ERROR,
            validation_error=message,
        )

    async def _open_store(self, config: GatewayConfig) -> SecretStore:
        password = password_from_environment(self.environ)
        store = SecretStore(self.paths.secret_store_dir, password, self.redaction)
        await asyncio.to_thread(store.unlock)
        both_loaded = config.gateway_file_loaded and config.panel_file_loaded
        keys = referenced_store_keys(config)
        try:
            await self.writer.run(lambda: reconcile(store, keys, both_files_loaded=both_loaded))
        except SecretStoreError as error:
            LOG.error("secret store reconciliation failed error=%s", error)
        return store

    async def _register(self, config: GatewayConfig) -> list[RegisteredDevice]:
        registry = DeviceRegistry(self.channels)
        self.registry = registry
        try:
            return await self.writer.run(lambda: registry.register(config))
        except ChannelStoreError as error:
            self.channel_error = str(error)
            LOG.error(
                "channel ranges unavailable, no device is started: %s",
                error,
                extra={"error_kind": "config"},
            )
            return [RegisteredDevice(device, None) for device in config.devices]

    def _spec(self, item: RegisteredDevice) -> DeviceSpec:
        device = item.config
        profile = None
        issue = item.issue
        if self.channel_error is not None:
            issue = ValidationIssue(str(self.channels.path), "a readable channel file")
        if not device.enabled:
            LOG.info("device disabled device=%s", device.device_id)
            return DeviceSpec(device, item.allocation, None, None, ConnectionState.DISABLED)
        try:
            profile = self._chosen(device.device_id, self._library().get(device.profile_id))
            issue = issue or check_transport(profile, self._config().transport_kind)
        except ProfileError as error:
            issue = issue or error.issues[0]
        factory: TransportBuilder | None = None
        if issue is None:
            resolution = resolve_reference(
                device,
                self.environ,
                self.store,
                self.redaction,
                transport=self._config().transport_kind,
                secrets_dir=self.paths.secrets_dir,
            )
            if resolution.warning:
                LOG.warning("%s", resolution.warning)
            if resolution.secrets is not None:
                self._hashes[device.device_id] = device_hash(resolution.secrets.device_id)
            issue = resolution.issue
            if issue is None:
                try:
                    factory = self._builder(device, resolution.secrets)
                except TransportUnavailableError as error:
                    issue = error.issue
        if issue is not None or factory is None:
            rendered = issue.render() if issue else "no transport"
            LOG.error(
                "device not started device=%s state=config_error %s",
                device.device_id,
                rendered,
                extra={"error_kind": "config", "error_scope": device.device_id},
            )
            return DeviceSpec(
                device, item.allocation, profile, None, ConnectionState.CONFIG_ERROR, rendered
            )
        return DeviceSpec(device, item.allocation, profile, factory, ConnectionState.CONNECTING)

    def _builder(self, device: DeviceConfig, secrets: DeviceSecrets | None) -> TransportBuilder:
        """A transport factory; the first instance is created now to surface config errors."""
        transports = self._transports()
        first = [transports.create(device, secrets)]

        def build() -> TuyaTransport:
            return first.pop() if first else transports.create(device, secrets)

        return build

    def start(self) -> None:
        sync = self._sync()
        sync.status_observer = self._observe_status
        if self.history is not None:
            self._start_history(self.history)
        elif self._history_waiting is not None:
            self._history_retry = asyncio.create_task(self._retry_history(self._history_waiting))
        sync.start()

    def _start_history(self, store: HistoryStore) -> None:
        recorder = JournalRecorder(store, self._now_ms)
        self._sync().command_observer = recorder.on_command
        self._journal_task = asyncio.create_task(self._record_journal(recorder))
        self._history_task = asyncio.create_task(self._record_history())

    async def _retry_history(self, store: HistoryStore) -> None:
        await self.clock.sleep(FLUSH_S)
        while not await self._try_history(store):
            await self.clock.sleep(FLUSH_S)
        LOG.info("history available again")
        self._start_history(store)

    async def close(self) -> None:
        for pause in self._pauses.values():
            pause.task.cancel()
        self._pauses.clear()
        if self._background:  # saves of the DP watch and held settings: let them end
            await asyncio.gather(*self._background, return_exceptions=True)
        for task in (self._history_retry, self._history_task, self._journal_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._history_retry = self._history_task = self._journal_task = None
        if self.sync is not None:
            await self.sync.stop()
        if self._energy_saved_at is not None:
            await self._write_energy()
        if self.history is not None:
            store = self.history
            try:
                await self.writer.run(store.close)
            except (OSError, sqlite3.Error) as error:
                LOG.warning("history not saved at the stop error=%s", error)

    # --- history of temperature and humidity ---------------------------------------------

    async def _open_history(self) -> None:
        settings, problems = HistorySettings.from_environment(self.environ)
        for problem in problems:
            LOG.warning("history setting ignored %s", problem)
        self.report_problem(HISTORY_SOURCE, "; ".join(problems) or None)
        if not settings.enabled:
            LOG.info("history off (%s=0)", "GATEWAY_HISTORY_DAYS")
            return
        store = HistoryStore(self.paths.data_dir / HISTORY_FILE, settings)
        if not await self._try_history(store):
            self._history_waiting = store

    async def _try_history(self, store: HistoryStore) -> bool:
        try:
            await self.writer.run(store.open)
        except (OSError, sqlite3.Error) as error:
            LOG.error("history unavailable error=%s", error, extra={"error_kind": "storage"})
            self.report_problem(HISTORY_SOURCE, f"history unavailable: {error}")
            return False
        if store.problem is not None or self._history_waiting is not None:
            self.report_problem(HISTORY_SOURCE, store.problem)
        self.history = store
        return True

    def record_history_sample(self) -> int:
        """One sample of every online device (kept in memory until the next flush)."""
        store = self.history
        if store is None or self.sync is None:
            return 0
        ts = int(self.clock.now().timestamp()) // SAMPLE_S * SAMPLE_S
        count = 0
        for view in self.snapshot():
            if view.diagnostic_only or view.connection_state is not ConnectionState.ONLINE:
                continue
            store.add(sample_from_state(view.device_id, ts, view.state))
            count += 1
        return count

    async def flush_history(self, prune: bool = False) -> None:
        """Write the kept samples (and drop the old ones); a failure is only a problem."""
        store = self.history
        if store is None:
            return
        now_ts = int(self.clock.now().timestamp())
        try:
            await self.writer.run(store.flush)
            if prune:
                await self.writer.run(lambda: store.prune(now_ts))
        except (OSError, sqlite3.Error) as error:
            LOG.warning("history not saved error=%s", error)
            self.report_problem(HISTORY_SOURCE, f"history not saved: {error}")
            return
        self.report_problem(HISTORY_SOURCE, store.problem)

    async def _record_history(self) -> None:
        samples = 0
        per_flush = max(1, FLUSH_S // SAMPLE_S)
        per_prune = max(1, 3600 // SAMPLE_S)
        while True:
            await asyncio.sleep(SAMPLE_S)
            self.record_history_sample()
            samples += 1
            if samples % per_flush == 0:
                await self.flush_history(prune=samples % per_prune == 0)

    def _now_ms(self) -> int:
        return int(self.clock.now().timestamp() * 1000)

    async def _record_journal(self, recorder: JournalRecorder) -> None:
        """Every core event into the journal; a new subscription after an overflow."""
        sync = self._sync()
        while True:
            subscription = sync.subscribe(raw=True)
            try:
                async for event in subscription:
                    recorder.on_event(event)
            except SubscriptionOverflowError:
                LOG.warning("journal fell behind the events, subscribing again")
            finally:
                subscription.close()

    async def device_journal(
        self, device_id: str, start_ms: int, end_ms: int, kinds: tuple[str, ...]
    ) -> list[dict[str, Any]] | None:
        """Journal entries of the window, newest first; ``None`` when the history is off."""
        self._sync().device_state(device_id)
        store = self.history
        if store is None:
            return None
        return await asyncio.to_thread(store.events, device_id, start_ms, end_ms, kinds)

    async def connection_quality(self, device_id: str, hours: int) -> dict[str, Any]:
        """Call times, failures, reconnections and the availability of the last ``hours``."""
        sync = self._sync()
        state = sync.device_state(device_id)
        now_ms = self._now_ms()
        start_ms = now_ms - hours * 3_600_000
        result: dict[str, Any] = {
            "connection_state": state.connection_state.value,
            "protocol_version": state.protocol_version,
            "last_read_at": state.last_read_at,
            "error_kind": state.error_kind.value if state.error_kind is not None else None,
            "hint": state.hint,
            "calls": sync.call_stats(device_id),
            "hours": hours,
            "from": start_ms,
            "to": now_ms,
            "availability": None,
            "online_share": None,
            "disconnects": None,
        }
        store = self.history
        if store is None:
            return result
        events, first = await asyncio.to_thread(
            lambda: (
                store.events(device_id, start_ms, now_ms, ("connection",)),
                store.last_event(device_id, "connection", start_ms),
            )
        )
        stretches = availability(events, first, start_ms, now_ms)
        known = sum(end - begin for begin, end, _ in stretches)
        online = sum(end - begin for begin, end, value in stretches if value == "online")
        result["availability"] = stretches
        result["online_share"] = round(online / known, 4) if known else None
        result["disconnects"] = sum(1 for event in events if event["data"].get("state") != "online")
        return result

    async def device_history(self, device_id: str, start: int, end: int) -> dict[str, Any] | None:
        """Averaged points of the window, or ``None`` when the history is off."""
        store = self.history
        if store is None:
            return None
        return await asyncio.to_thread(store.query, device_id, start, end)

    async def history_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]:
        """Raw samples for the CSV export; empty when the history is off."""
        store = self.history
        if store is None:
            return []
        return await asyncio.to_thread(store.export_batch, device_id, after, end)

    async def energy_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]:
        """Measuring windows of the energy meter for the CSV export."""
        store = self.history
        if store is None:
            return []
        return await asyncio.to_thread(store.energy_batch, device_id, after, end)

    # --- accessors ---------------------------------------------------------------------

    def _sync(self) -> StateSync:
        if self.sync is None:
            raise RuntimeError("core is not open")
        return self.sync

    def _config(self) -> GatewayConfig:
        if self.config is None:
            raise RuntimeError("core is not open")
        return self.config

    def _library(self) -> ProfileLibrary:
        if self.library is None:
            raise RuntimeError("core is not open")
        return self.library

    def _secret_store(self) -> SecretStore:
        if self.store is None:
            raise RuntimeError("core is not open")
        return self.store

    def _transports(self) -> TransportFactory:
        if self.transports is None:
            raise RuntimeError("core is not open")
        return self.transports

    def connection_states(self) -> dict[str, str]:
        return self._sync().connection_states()

    # --- C7 StateSync --------------------------------------------------------------------

    def subscribe(self, raw: bool = False) -> Subscription:
        return self._sync().subscribe(raw=raw)

    def snapshot(self) -> list[DeviceView]:
        return self._sync().snapshot()

    async def submit_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        source: str = "supla",
        command_id: str | None = None,
    ) -> str:
        return await self._sync().submit_command(device_id, changes, source, command_id)

    def precheck_command(
        self,
        device_id: str,
        changes: Mapping[str, Any],
        command_id: str | None = None,
    ) -> PrecheckResult:
        """C7 E9: the checks of ``submit_command`` without side effects."""
        return self._sync().precheck_command(device_id, changes, command_id)

    async def wait_result(self, command_id: str, timeout_s: float | None = None) -> CommandResult:
        return await self._sync().wait_result(command_id, timeout_s)

    def drop_held(self, device_id: str) -> None:
        """Forget the settings that wait for the device to be turned on."""
        self._sync().drop_held(device_id)

    def _save_held(self, devices: dict[str, dict[str, HeldValue]]) -> None:
        async def save() -> None:
            try:
                await self.writer.run(lambda: self.held_store.save(devices))
            except OSError as error:
                LOG.warning("held settings not saved error=%s", error.strerror)

        task = asyncio.get_running_loop().create_task(save())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    # --- C7 DeviceRegistry -----------------------------------------------------------

    def list_devices(self) -> list[DeviceConfigView]:
        sync = self._sync()
        states = sync.connection_states()
        return [
            DeviceConfigView(
                device.device_id,
                device.name,
                device.profile_id,
                device.address,
                device.enabled,
                device.origin.value,
                states.get(device.device_id, ConnectionState.CONFIG_ERROR.value),
                device_hash=self._hashes.get(device.device_id),
                protocol_version=self._protocol_version(device.device_id),
                image=self._image_dict(device.device_id),
                image_off=self._image_dict(device.device_id, off=True),
                file_name=self._renamed_from(device),
                supla_channels=self._channel_choices(device),
                supla_channel_room=self._room_dict(device.device_id),
                quiet_commands=self._quiet_setting(device),
                paused_until=self._paused_until(device.device_id),
                dp_change=self.dp_change(device.device_id),
                energy=self._energy_dict(device),
            )
            for device in self._devices.values()
        ]

    def list_profiles(self) -> list[ProfileSummary]:
        """C7 E5: every loaded profile, by id; profiles with errors are left out."""
        transport = self._config().transport_kind
        return [
            ProfileSummary(
                profile.profile_id,
                profile.diagnostic_only,
                profile.test_only,
                check_transport(profile, transport) is None,
            )
            for _, profile in sorted(self._library().profiles().items())
        ]

    def device_hashes(self) -> dict[str, str]:
        """``dev-`` hash -> device id of every configured device with known secrets."""
        return {digest: device_id for device_id, digest in self._hashes.items() if digest}

    @_one_change_at_a_time
    async def save_profile(self, profile_id: str, text: str) -> ProfileSummary:
        """Save a reviewed profile to ``/data/profiles`` and read the library again.

        The panel's new-device wizard calls this with the YAML of a capture
        proposal. The profile must pass the C2 schema, the brand rule and the
        round trip of every mapping; an id that already has a file (image or
        volume, valid or not) is refused, so a volume file never shadows or
        duplicates a profile of the image. Access still follows the
        confidence: only levels 1-3 make a function writable.
        """
        if not PROFILE_FILE_ID.fullmatch(profile_id):
            raise CoreValidationError(
                f"profile id {profile_id!r} is not valid",
                [ValidationIssue("profile_id", "letters, digits and '-' (2-64)")],
            )
        library = self._library()
        if profile_id in library.profiles() or profile_id in library.errors():
            raise ConflictActiveIdError(f"profile {profile_id} already exists")
        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError:
            raise CoreValidationError(
                "profile is not valid YAML", [ValidationIssue("yaml", "valid YAML")]
            ) from None
        if isinstance(document, dict) and isinstance(document.get("profile"), dict):
            document["profile"]["id"] = profile_id
        try:
            profile = parse_profile(
                document, profile_id, ProfileSource.VOLUME, library.forbidden_terms
            )
        except ProfileError as error:
            raise CoreValidationError(str(error), list(error.issues)) from None
        issues = validate_profile(profile)
        if issues:
            raise CoreValidationError("; ".join(i.render() for i in issues), issues)
        data = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
        header = f"# Saved from the panel's new-device wizard ({profile_id}); review it.\n"
        path = self.paths.volume_profiles / f"{profile_id}.yaml"

        def save() -> None:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_atomic(path, (header + data).encode("utf-8"))

        await self.writer.run(save)
        await asyncio.to_thread(library.reload)
        LOG.info("profile saved profile=%s source=volume", profile_id)
        return next(item for item in self.list_profiles() if item.profile_id == profile_id)

    @_one_change_at_a_time
    async def change_profile(self, device_id: str, profile_id: str) -> DeviceConfigView:
        """Move a panel device from a diagnostic profile to a real one (new-device wizard).

        Only a device that runs a ``diagnostic_only`` profile can move: it
        has no SUPLA channels yet, so the move adds them like ``add_device``
        and keeps the channel range. Another device is removed and added
        again instead (its channels would change under SUPLA).
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if device.origin is DeviceOrigin.YAML:
            raise CoreValidationError(YAML_DEFINED)
        library = self._library()
        current = library.profiles().get(device.profile_id)
        if current is None or not current.diagnostic_only:
            raise CoreValidationError(
                f"device {device_id} does not run a diagnostic profile",
                [ValidationIssue("profile_id", "a device on a diagnostic profile")],
            )
        try:
            profile = self._chosen(device_id, library.get(profile_id))
        except ProfileError as error:
            raise CoreValidationError(str(error), list(error.issues)) from None
        issue = check_transport(profile, self._config().transport_kind)
        if profile.diagnostic_only:
            issue = ValidationIssue("profile_id", "a profile with functions")
        if issue is not None:
            raise CoreValidationError(issue.render(), [issue])
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            raise SecretStoreLockedError("secret store locked")
        self._panel_writable()
        secret = store.get(device_id)
        if secret is None:
            raise CoreValidationError(
                f"device {device_id} has no stored secrets",
                [ValidationIssue("device_id", "stored secrets")],
            )
        moved = replace(device, profile_id=profile_id)
        data = self._panel_devices(extra=moved, without=device_id)
        await self.writer.run(lambda: self._write_panel(data))
        await self._sync().remove_device(device_id, publish=False)
        self._devices[device_id] = moved
        allocation = await self.writer.run(lambda: self._allocate(device_id))
        secrets = DeviceSecrets(secret.tuya_device_id, secret.local_key)
        try:
            spec = DeviceSpec(
                moved,
                allocation,
                profile,
                self._builder(moved, secrets),
                ConnectionState.CONNECTING,
            )
        except TransportUnavailableError as error:
            spec = DeviceSpec(
                moved, allocation, profile, None, ConnectionState.CONFIG_ERROR, error.issue.render()
            )
        spec = await self.writer.run(lambda: self._extra_channels(spec))
        spec = self._budget_new(spec)
        self._sync().add_device(spec)
        LOG.info("device profile changed device=%s profile=%s", device_id, profile_id)
        return self._view(device_id)

    # --- diagnostics of a configured device ----------------------------------------------

    def device_comparison(self, device_id: str) -> dict[str, Any]:
        """The device, the gateway and SUPLA side by side (the panel's comparison card)."""
        sync = self._sync()
        state = sync.full_state(device_id)
        held = {name: item.value for name, item in sync.held(device_id).items()}
        view = next((item for item in self.snapshot() if item.device_id == device_id), None)
        raw = sync.last_raw(device_id)
        published = state.last_published_state
        names = sorted(
            set(state.confirmed_state)
            | set(state.pending_state)
            | set(state.desired_state)
            | set(held)
        )
        fields = []
        for name in names:
            confirmed = state.confirmed_state.get(name)
            sent = None if published is None else published.get(name)
            if name in state.pending_state:
                status = "pending"
            elif name in held:
                status = "held"
            elif published is None or sent != confirmed:
                status = "not_published"
            elif name in state.desired_state and state.desired_state[name] != confirmed:
                status = "differs"
            else:
                status = "ok"
            fields.append(
                {
                    "field": name,
                    "device": confirmed,
                    "desired": held.get(name, state.desired_state.get(name)),
                    "pending": state.pending_state.get(name),
                    "published": sent,
                    "status": status,
                }
            )
        gateway = self.status()
        return {
            "device": {
                "connection_state": state.connection_state.value,
                "last_read_at": state.last_read_at,
                "raw_read_at": raw.read_at if raw is not None else None,
                "dps": dict(raw.dps) if raw is not None else None,
            },
            "fields": fields,
            "supla": {
                "cloud_connection": gateway.supla.get("cloud_connection"),
                "registration": gateway.supla.get("registration"),
                "bridge_connected": gateway.bridge_connected,
                "diagnostic_only": bool(view and view.diagnostic_only),
                "bridge_excluded": bool(view and view.bridge_excluded),
                "channels": self._channel_check(view),
            },
        }

    def _channel_check(self, view: DeviceView | None) -> list[dict[str, Any]]:
        """Planned channels of the device against ``channels-registered.json``."""
        if view is None or view.diagnostic_only or view.bridge_excluded:
            return []
        planned = [(0, "hvac")]
        if view.channel_size >= 2:
            planned.append((1, "thermometer"))
        planned += [
            (extra.offset, extra.function)
            for extra in view.extra_channels
            if extra.offset >= FIXED_CHANNEL_OFFSETS
        ]
        registered = self._registered_channels()
        rows = []
        for offset, role in planned:
            number = view.channel_first + offset
            entry = None if registered is None else registered.get(number)
            if registered is None:
                check = "unknown"
            elif entry is None:
                check = "missing"
            elif entry.get("subdevice_id") != view.subdevice_id:
                check = "conflict"
            else:
                check = "ok"
            rows.append({"number": number, "role": role, "status": check})
        return rows

    def _registered_channels(self) -> dict[int, dict[str, Any]] | None:
        """``channels-registered.json`` of the SUPLA process by number; ``None``: unreadable."""
        path = self.paths.data_dir / "supla" / REGISTERED_CHANNELS_FILE
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return None
        channels = document.get("channels") if isinstance(document, dict) else None
        if not isinstance(channels, list):
            return None
        return {
            int(item["number"]): item
            for item in channels
            if isinstance(item, dict) and isinstance(item.get("number"), int)
        }

    async def check_connection(self, device_id: str) -> dict[str, Any]:
        """A fresh read of an online device (timed), or a reconnection of an offline one."""
        sync = self._sync()
        state = sync.device_state(device_id)
        started = self.clock.monotonic()
        if state.connection_state is ConnectionState.ONLINE:
            try:
                snapshot = await sync.read_dps(device_id)
            except (DeviceOfflineError, DeviceBusyError) as error:
                return self._check_result(device_id, "read_failed", started, str(error))
            return self._check_result(device_id, "read", started, None, len(snapshot.dps))
        await sync.reset_device(device_id)
        polls = int(CHECK_WAIT_FACTOR * self._config().transport_call_s / CHECK_POLL_S) + 1
        for _ in range(polls):
            if sync.device_state(device_id).connection_state is ConnectionState.ONLINE:
                return self._check_result(device_id, "reconnected", started, None)
            await asyncio.sleep(CHECK_POLL_S)
        return self._check_result(device_id, "still_offline", started, None)

    def _check_result(
        self,
        device_id: str,
        outcome: str,
        started: float,
        detail: str | None,
        dps_count: int | None = None,
    ) -> dict[str, Any]:
        state = self._sync().device_state(device_id)
        return {
            "outcome": outcome,
            "ok": outcome in ("read", "reconnected"),
            "duration_ms": round((self.clock.monotonic() - started) * 1000),
            "dps_count": dps_count,
            "connection_state": state.connection_state.value,
            "protocol_version": state.protocol_version,
            "error_kind": state.error_kind.value if state.error_kind is not None else None,
            "hint": state.hint,
            "detail": detail,
        }

    @_one_change_at_a_time
    async def update_connection(
        self,
        device_id: str,
        *,
        local_key: str | None = None,
        tuya_device_id: str | None = None,
        address: str | None = None,
    ) -> dict[str, Any]:
        """New ``local_key`` (after pairing again in the app) or address of a panel device.

        The channels and the SubDeviceId stay. An offline device is probed
        with the new values first and nothing is saved when the probe fails;
        an online one already has a working connection, so a probe would
        compete with it: the values are saved and the device reconnects.
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if device.origin is DeviceOrigin.YAML:
            raise CoreValidationError(YAML_DEFINED)
        if not (local_key or tuya_device_id or address):
            raise CoreValidationError(
                "nothing to change", [ValidationIssue("local_key", "a new key or address")]
            )
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            raise SecretStoreLockedError("secret store locked")
        self._panel_writable()
        stored = store.get(device_id)
        new_id = tuya_device_id or (stored.tuya_device_id if stored is not None else "")
        new_key = local_key or (stored.local_key if stored is not None else "")
        candidate = NewDevice(
            device_id,
            device.name,
            device.profile_id,
            address or device.address,
            new_id,
            new_key,
            device.protocol_version,
        )
        self._validate_new(candidate)
        sync = self._sync()
        probe: TestConnectionResult | None = None
        if sync.device_state(device_id).connection_state is not ConnectionState.ONLINE:
            probe = await self.test_connection(candidate)
            if not probe.ok:
                return {"saved": False, "probe": probe.to_dict()}
        moved = replace(device, address=candidate.address)
        secrets_changed = stored is None or (new_id, new_key) != (
            stored.tuya_device_id,
            stored.local_key,
        )
        if secrets_changed:
            await self.writer.run(lambda: store.put(device_id, new_id, new_key))
        if moved != device:
            data = self._panel_devices(extra=moved, without=device_id)
            await self.writer.run(lambda: self._write_panel(data))
            self._devices[device_id] = moved
        builder = self._builder(moved, DeviceSecrets(new_id, new_key))
        await sync.replace_transport(device_id, moved, builder)
        LOG.info(
            "device connection updated device=%s key=%s address=%s",
            device_id,
            "changed" if secrets_changed else "same",
            "changed" if moved != device else "same",
        )
        return {"saved": True, "probe": probe.to_dict() if probe is not None else None}

    # --- device name and picture (panel) ---------------------------------------------------

    # --- DP watch: a changed DP set or protocol (firmware update) ----------------------

    async def _load_dp_watch(self) -> None:
        watch = self.dp_watch
        try:
            await self.writer.run(watch.load)
        except OSError as error:
            LOG.warning("device DP watch not read error=%s", error)
        self.report_problem(DP_WATCH_SOURCE, watch.problem)

    def _observe_status(self, device_id: str, dps: Mapping[str, Any], protocol: str | None) -> None:
        if device_id not in self._devices:
            return
        at = self.clock.now().astimezone(UTC).isoformat(timespec="seconds")
        off = self._read_says_off(device_id, dps)
        if self.dp_watch.observe(device_id, dps.keys(), protocol, at, off=off):
            self._save_dp_watch(device_id)
        self._observe_energy(device_id, dps)

    # --- energy use (profile.energy) ------------------------------------------------------

    def _today(self) -> date:
        return self.clock.now().astimezone().date()

    def _energy_dict(self, device: DeviceConfig) -> dict[str, Any] | None:
        profile = self._library().profiles().get(device.profile_id)
        if profile is None or profile.energy is None:
            return None
        found = self.energy.summary(device.device_id, self._today()) or {
            "since": None,
            "today_kwh": None,
            "yesterday_kwh": None,
            "last_30_days_kwh": None,
        }
        at, watts = self._power.get(device.device_id, (0.0, None))
        fresh = self.clock.monotonic() - at <= POWER_FRESH_S
        return {
            **found,
            "power_w": watts if fresh else None,
            "unconfirmed": profile.energy.unconfirmed,
        }

    def _observe_energy(self, device_id: str, dps: Mapping[str, Any]) -> None:
        profile = self._library().profiles().get(self._devices[device_id].profile_id)
        if profile is None or profile.energy is None:
            return
        measured = self.energy.observe(device_id, profile.energy, dps, self._today())
        if measured is None:
            return
        now = self.clock.monotonic()
        self._power[device_id] = (now, measured.watts)
        if self.history is not None and measured.wh is not None:
            start = int(self.clock.now().timestamp()) - measured.seconds
            self.history.add_energy(EnergySample(device_id, start, measured.seconds, measured.wh))
        self._sync().publish_updated(device_id)
        if self._energy_saved_at is None or now - self._energy_saved_at >= ENERGY_SAVE_S:
            self._energy_saved_at = now
            task = asyncio.create_task(self._write_energy())
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def _write_energy(self) -> None:
        content = self.energy.dump()
        try:
            await self.writer.run(lambda: self.energy.write(content))
        except OSError as error:
            LOG.warning("energy not saved error=%s", error)

    def _read_says_off(self, device_id: str, dps: Mapping[str, Any]) -> bool:
        """Only this read counts: a lost power DP must not leave the unit "off" for good."""
        profile = self._library().profiles().get(self._devices[device_id].profile_id)
        power = profile.datapoints.get("power") if profile else None
        if power is None or power.dp is None or power.dp not in dps:
            return False
        return power.to_model(dps[power.dp]) is False

    def _save_dp_watch(self, device_id: str) -> None:
        async def save() -> None:
            try:
                await self.writer.run(self.dp_watch.save)
            except OSError as error:
                LOG.warning("device DP watch not saved error=%s", error)
            if self.sync is not None and self.sync.knows(device_id):
                self.sync.publish_updated(device_id)

        task = asyncio.create_task(save())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def dp_change(self, device_id: str) -> dict[str, Any] | None:
        """The device's DP change for the panel, with the functions it touches."""
        change = self.dp_watch.change(device_id)
        device = self._devices.get(device_id)
        if change is None or device is None:
            return None
        profile = self._library().profiles().get(device.profile_id)
        by_dp: dict[str, list[str]] = {dp: [] for dp in profile.known_dps} if profile else {}
        for name, mapping in profile.datapoints.items() if profile else ():
            if mapping.dp:
                by_dp.setdefault(str(mapping.dp), []).append(name)
        return _dp_change_dict(change, by_dp)

    @_one_change_at_a_time
    async def accept_dp_change(self, device_id: str) -> DeviceConfigView:
        """The device's new DP set becomes its baseline (panel "Accept the change")."""
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        watch = self.dp_watch
        try:
            at = self.clock.now().astimezone(UTC).isoformat(timespec="seconds")
            accepted = await self.writer.run(lambda: watch.accept(device_id, at))
        except OSError as error:
            raise StorageError(f"device {device_id} DP baseline not saved: {error}") from None
        if not accepted:
            issue = ValidationIssue("device_id", "a device with a changed DP set")
            raise CoreValidationError(issue.render(), [issue])
        LOG.info("device DP change accepted device=%s", device_id)
        self._sync().publish_updated(device_id)
        return self._view(device_id)

    async def _load_device_settings(self) -> None:
        settings = self.device_settings
        try:
            await self.writer.run(settings.load)
        except OSError as error:
            LOG.warning("device settings not read error=%s", error)
        self.report_problem(DEVICE_SETTINGS_SOURCE, settings.problem)

    def _named(self, config: GatewayConfig) -> GatewayConfig:
        """``gateway.yaml`` devices with the names given in the panel."""
        self._file_names = {
            device.device_id: device.name
            for device in config.devices
            if device.origin is DeviceOrigin.YAML
        }
        devices = tuple(
            replace(device, name=self.device_settings.name(device.device_id) or device.name)
            if device.origin is DeviceOrigin.YAML
            else device
            for device in config.devices
        )
        return replace(config, devices=devices)

    def _image_dict(self, device_id: str, off: bool = False) -> dict[str, str] | None:
        info = self.device_settings.image(device_id, off)
        return info.to_dict() if info is not None else None

    # --- SUPLA channels of the extras (panel choice over ``local_only``) ------------------

    def _chosen(self, device_id: str, profile: DeviceProfile) -> DeviceProfile:
        """The profile with the device's panel choices: SUPLA channels and quiet commands."""
        settings = self.device_settings
        chosen = with_channel_choices(profile, settings.supla_channels(device_id))
        return with_quiet_commands(chosen, settings.quiet_commands(device_id))

    def _quiet_setting(self, device: DeviceConfig) -> bool | None:
        profile = self._library().profiles().get(device.profile_id)
        if profile is None or profile.quiet_command is None:
            return None
        return self.device_settings.quiet_commands(device.device_id)

    @_one_change_at_a_time
    async def set_quiet_commands(self, device_id: str, enabled: bool) -> DeviceConfigView:
        """Every write of the device carries the profile's no-beep value, or not.

        Kept in ``data/device-settings.json``; the running device is rebuilt
        with the setting (a short reconnect, the channels stay).
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if self._quiet_setting(device) is None:
            issue = ValidationIssue("quiet_command", "a profile with quiet_command")
            raise CoreValidationError(issue.render(), [issue])
        settings = self.device_settings
        try:
            await self.writer.run(lambda: settings.set_quiet_commands(device_id, enabled))
        except OSError as error:
            raise StorageError(f"device {device_id} quiet commands not saved: {error}") from None
        await self._rebuild_channels(device)
        LOG.info("device quiet commands device=%s enabled=%s", device_id, str(enabled).lower())
        return self._view(device_id)

    def _room(self, device_id: str) -> FeatureRoom | None:
        """Room for extra channels in the device's range (``None`` without a range)."""
        sync = self.sync
        if sync is None or not sync.knows(device_id):
            return None
        allocation = sync.spec(device_id).allocation
        return None if allocation is None else feature_room(allocation)

    def _room_dict(self, device_id: str) -> dict[str, int] | None:
        room = self._room(device_id)
        return None if room is None else room.to_dict()

    def _channel_choices(self, device: DeviceConfig) -> tuple[dict[str, Any], ...]:
        profile = self._library().profiles().get(device.profile_id)
        if profile is None or profile.diagnostic_only:
            return ()
        chosen = self.device_settings.supla_channels(device.device_id)
        room = self._room(device.device_id)
        return tuple(
            {
                "function": name,
                "enabled": chosen.get(name, not profile.datapoints[name].local_only),
                "default": not profile.datapoints[name].local_only,
                "has_channel": room is not None and name in room.functions,
            }
            for name in channel_choice_functions(profile)
        )

    @_one_change_at_a_time
    async def set_supla_channel(
        self, device_id: str, function: str, enabled: bool | None
    ) -> DeviceConfigView:
        """Give an extra a SUPLA channel or keep it in the panel only (``None``: as the profile).

        The choice is kept in ``data/device-settings.json``. The device is
        then rebuilt with the new channel plan, as after a profile change: a
        new channel makes the SUPLA process restart (channel set changed), a
        channel taken away stays registered and inactive and comes back on
        the same number.
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        choices = {item["function"]: item for item in self._channel_choices(device)}
        if function not in choices:
            issue = ValidationIssue("function", "an extra function of the device's profile")
            raise CoreValidationError(issue.render(), [issue])
        wanted = choices[function]["default"] if enabled is None else enabled
        room = self._room(device_id)
        if wanted and room is not None and not room.fits(function):
            raise ChannelRangeFullError(
                f"device {device_id} has no free channel in its range ({room.total} for extras)"
            )
        settings = self.device_settings
        try:
            await self.writer.run(lambda: settings.set_supla_channel(device_id, function, enabled))
        except OSError as error:
            raise StorageError(f"device {device_id} channel choice not saved: {error}") from None
        await self._rebuild_channels(device)
        LOG.info(
            "device supla channel device=%s function=%s enabled=%s",
            device_id,
            function,
            "profile" if enabled is None else str(enabled).lower(),
        )
        return self._view(device_id)

    async def _rebuild_channels(self, device: DeviceConfig) -> None:
        """The running device again with the channel plan of its chosen profile."""
        sync = self._sync()
        if not sync.knows(device.device_id):
            return
        old = sync.spec(device.device_id)
        if old.profile is None or old.allocation is None:
            return
        profile = self._chosen(device.device_id, self._library().get(device.profile_id))
        spec = await self.writer.run(lambda: self._extra_channels(replace(old, profile=profile)))
        held = sync.held(device.device_id)
        await sync.remove_device(device.device_id, publish=False)
        sync.add_device(spec, held)

    def _renamed_from(self, device: DeviceConfig) -> str | None:
        original = self._file_names.get(device.device_id)
        return original if original is not None and original != device.name else None

    @_one_change_at_a_time
    async def rename_device(self, device_id: str, name: str | None) -> DeviceConfigView:
        """A new name; ``None`` gives a ``gateway.yaml`` device its file name back.

        A panel device keeps the name in the panel device file; a
        ``gateway.yaml`` device in ``data/device-settings.json`` (the file
        is read-only in the container). The channels stay; SUPLA Cloud keeps
        the captions set there (the gateway's name is only the first one).
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        try:
            cleaned = None if name is None else clean_name(name)
        except DeviceNameError as error:
            issue = ValidationIssue("name", f"a name of 1-{NAME_MAX} characters ({error})")
            raise CoreValidationError(issue.render(), [issue]) from None
        if device.origin is DeviceOrigin.YAML:
            settings = self.device_settings
            try:
                await self.writer.run(lambda: settings.set_name(device_id, cleaned))
            except OSError as error:
                raise StorageError(f"device {device_id} name not saved: {error}") from None
            renamed = replace(device, name=cleaned or self._file_names.get(device_id, device.name))
        else:
            if cleaned is None:
                issue = ValidationIssue("name", "a new name")
                raise CoreValidationError(issue.render(), [issue])
            self._panel_writable()
            renamed = replace(device, name=cleaned)
            self._devices[device_id] = renamed  # keeps the device's place in the file
            data = self._panel_devices()
            try:
                await self.writer.run(lambda: self._write_panel(data))
            except OSError as error:
                self._devices[device_id] = device
                raise StorageError(f"device {device_id} name not saved: {error}") from None
        self._devices[device_id] = renamed
        self._sync().update_config(device_id, renamed)
        LOG.info("device renamed device=%s origin=%s", device_id, device.origin.value)
        return self._view(device_id)

    # --- encrypted backup of /data (panel; the CLI uses gateway.backup itself) ---------

    async def create_backup(self, password: str, options: BackupOptions) -> BackupInfo:
        """A new backup in ``/data/backups`` (three kept); ``DeviceBusyError`` while one runs."""
        if self._backup_lock.locked():
            raise DeviceBusyError("a backup is being made")
        async with self._backup_lock:
            now = self.clock.now().astimezone(UTC)
            data_dir = self.paths.data_dir
            target = data_dir / BACKUPS_DIR / backup_name(now)
            info = await asyncio.to_thread(
                create_backup, data_dir, target, password, options, version=__version__, now=now
            )
            await asyncio.to_thread(prune_backups, data_dir)
        LOG.info(
            "backup created file=%s files=%d bytes=%d history=%s",
            target.name,
            len(info.manifest.files),
            info.size,
            str(options.history).lower(),
        )
        return info

    def backups(self) -> list[tuple[str, int]]:
        """``(name, bytes)`` of the backups in ``/data/backups``, newest first."""
        found = []
        for path in list_backups(self.paths.data_dir):
            with contextlib.suppress(OSError):
                found.append((path.name, path.stat().st_size))
        return found

    def backup_file(self, name: str) -> Path | None:
        """The path of one backup in ``/data/backups``, ``None`` for any other name."""
        return next((p for p in list_backups(self.paths.data_dir) if p.name == name), None)

    @_one_change_at_a_time
    async def set_device_image(
        self, device_id: str, fmt: str, data: bytes, off: bool = False
    ) -> DeviceConfigView:
        """Check (DXF: convert) and keep the device's picture; ``MediaError`` when unusable.

        ``off``: the second picture, shown while the unit is turned off.
        """
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        picture = await asyncio.to_thread(prepare_picture, fmt, data)
        settings = self.device_settings
        try:
            info = await self.writer.run(lambda: settings.set_image(device_id, picture, off))
        except OSError as error:
            raise StorageError(f"device {device_id} picture not saved: {error}") from None
        self._sync().publish_updated(device_id)
        LOG.info(
            "device picture saved device=%s type=%s source=%s bytes=%d",
            device_id,
            info.kind,
            info.source,
            len(picture.data),
        )
        return self._view(device_id)

    @_one_change_at_a_time
    async def remove_device_image(self, device_id: str, off: bool = False) -> DeviceConfigView:
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        settings = self.device_settings
        await self.writer.run(lambda: settings.remove_image(device_id, off))
        self._sync().publish_updated(device_id)
        return self._view(device_id)

    async def device_image(
        self, device_id: str, off: bool = False
    ) -> tuple[bytes, str, str] | None:
        """``(data, content type, version)`` of the device's picture, or ``None``."""
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        return await asyncio.to_thread(self.device_settings.image_bytes, device_id, off)

    def _protocol_version(self, device_id: str) -> str | None:
        """The detected version, else the configured one (``auto`` gives ``None``)."""
        sync = self._sync()
        if sync.knows(device_id):
            version = sync.device_state(device_id).protocol_version
            if version:
                return version
        device = self._devices.get(device_id)
        if device is None or device.protocol_version == "auto":
            return None
        return device.protocol_version

    def _view(self, device_id: str) -> DeviceConfigView:
        return next(view for view in self.list_devices() if view.device_id == device_id)

    def _configured_ids(self) -> set[str]:
        ids = set(self._devices)
        ids.update(item.device_id for item in self._rejected if item.device_id)
        return ids

    def _validate_new(self, new: NewDevice) -> None:
        entry = {
            "id": new.device_id,
            "name": new.name,
            "profile": new.profile_id,
            "connection": {
                "address": new.address,
                "protocol_version": new.protocol_version,
                "secret_ref": new.device_id,
            },
        }
        issues = list(validate(validator_for_definition(CONFIG_SCHEMA, "device"), entry))
        for name, value in (("device_id", new.tuya_device_id), ("local_key", new.local_key)):
            if not value:
                issues.append(ValidationIssue(name, "a non-empty value"))
        if not issues:
            try:
                profile = self._library().get(new.profile_id)
            except ProfileError as error:
                issues.extend(error.issues)
            else:
                transport_issue = check_transport(profile, self._config().transport_kind)
                if transport_issue is not None:
                    issues.append(transport_issue)
        if issues:
            raise CoreValidationError("; ".join(issue.render() for issue in issues), issues)

    def _panel_writable(self) -> None:
        config = self._config()
        if config.panel_file_error is not None:
            raise PanelFileUnusableError(
                f"{self.paths.panel_file} is unusable and is not overwritten"
            )
        if any(item.origin is DeviceOrigin.PANEL for item in self._rejected):
            raise PanelFileUnusableError(
                f"{self.paths.panel_file} has rejected entries; fix the file before changes"
            )

    @_one_change_at_a_time
    async def add_device(self, new: NewDevice) -> DeviceConfigView:
        """WF5, BR1.9: add a panel device at once; nothing partial stays on the volume."""
        self._validate_new(new)
        if new.device_id in self._configured_ids():
            raise ConflictActiveIdError(f"device id {new.device_id} already has an entry")
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            reason = store.lock_reason.value if store.lock_reason else "unknown"
            raise SecretStoreLockedError(f"secret store locked ({reason})")
        self._panel_writable()
        self.redaction.add(new.tuya_device_id, new.local_key)
        device = DeviceConfig(
            new.device_id,
            new.name,
            new.profile_id,
            new.address,
            SecretSource(secret_ref=new.device_id),
            protocol_version=new.protocol_version,
            origin=DeviceOrigin.PANEL,
        )
        allocation = await self.writer.run(lambda: self._persist_new(device, new))
        self._devices[device.device_id] = device
        self._hashes[device.device_id] = device_hash(new.tuya_device_id)
        secrets = DeviceSecrets(new.tuya_device_id, new.local_key)
        profile = self._chosen(device.device_id, self._library().get(new.profile_id))
        try:
            spec = DeviceSpec(
                device,
                allocation,
                profile,
                self._builder(device, secrets),
                ConnectionState.CONNECTING,
            )
        except TransportUnavailableError as error:
            spec = DeviceSpec(
                device,
                allocation,
                profile,
                None,
                ConnectionState.CONFIG_ERROR,
                error.issue.render(),
            )
        spec = await self.writer.run(lambda: self._extra_channels(spec))
        spec = self._budget_new(spec)
        self._sync().add_device(spec)
        LOG.info(
            "device added device=%s origin=panel first_channel=%d subdevice_id=%s",
            device.device_id,
            allocation.first_channel,
            allocation.subdevice_id,
        )
        return self._view(device.device_id)

    def _panel_devices(
        self, extra: DeviceConfig | None = None, without: str | None = None
    ) -> bytes:
        devices = [
            device
            for device in self._devices.values()
            if device.origin is DeviceOrigin.PANEL and device.device_id != without
        ]
        if extra is not None:
            devices.append(extra)
        document = panel_document(devices)
        return yaml.safe_dump(document, sort_keys=False, allow_unicode=True).encode("utf-8")

    def _write_panel(self, data: bytes | None) -> None:
        path = self.paths.panel_file
        if data is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_atomic(path, data)

    def _persist_new(self, device: DeviceConfig, new: NewDevice) -> ChannelAllocation:
        """Store, then panel file, then ``channels.json``; undo on failure (RD-U4-3)."""
        store = self._secret_store()
        previous = store.get(device.device_id)
        panel_path = self.paths.panel_file
        panel_before = panel_path.read_bytes() if panel_path.exists() else None
        steps_done: list[str] = []
        try:
            store.put(device.device_id, new.tuya_device_id, new.local_key)
            steps_done.append("store")
            self._write_panel(self._panel_devices(extra=device))
            steps_done.append("panel")
            return self._allocate(device.device_id)
        except (OSError, SecretStoreError, ChannelStoreError, CoreError) as error:
            self._undo_add(device.device_id, steps_done, previous, panel_before)
            if isinstance(error, CoreError):
                raise
            raise StorageError(f"device {device.device_id} not added: {error}") from None

    def _undo_add(
        self, device_id: str, steps: list[str], previous: Any, panel_before: bytes | None
    ) -> None:
        store = self._secret_store()
        try:
            if "panel" in steps:
                self._write_panel(panel_before)
            if "store" in steps:
                if previous is not None:
                    store.put(device_id, previous.tuya_device_id, previous.local_key)
                else:
                    store.delete(device_id)
        except (OSError, SecretStoreError) as error:
            LOG.error("add_device rollback incomplete device=%s error=%s", device_id, error)
        LOG.warning("add_device rolled back device=%s steps=%s", device_id, ",".join(steps))

    def _allocate(self, device_id: str) -> ChannelAllocation:
        allocations = self.channels.load()
        existing = allocations.get(device_id)
        if existing is not None:
            allocation = replace(existing, status=AllocationStatus.ACTIVE, reserved_reason=None)
        else:
            new = allocate(allocations, device_id, self._config().channel_range_size)
            if new is None:
                raise CoreValidationError(
                    f"device {device_id}: no free channel range",
                    [ValidationIssue(f"devices.{device_id}", "a free channel range")],
                )
            allocation = new
        allocations[device_id] = allocation
        self.channels.save(allocations)
        return allocation

    @_one_change_at_a_time
    async def remove_device(self, device_id: str) -> None:
        """WF6, BR1.10: only panel entries; the range stays reserved.

        Raises, in this order (C7 E6): ``UnknownDeviceError``,
        ``CoreValidationError`` (a ``gateway.yaml`` device),
        ``SecretStoreLockedError``, ``PanelFileUnusableError``, and
        ``StorageError`` when the removal cannot be saved.
        """
        device = self._devices.get(device_id)
        if device is None:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if device.origin is DeviceOrigin.YAML:
            raise CoreValidationError(YAML_DEFINED)
        store = self._secret_store()
        if store.status is StoreStatus.LOCKED:
            raise SecretStoreLockedError("secret store locked")
        self._panel_writable()
        await self._sync().remove_device(device_id, publish=False)
        data = self._panel_devices(without=device_id)
        try:
            await self.writer.run(lambda: self._persist_removal(device_id, data))
        except (OSError, SecretStoreError, ChannelStoreError) as error:
            LOG.error("device removal not fully saved device=%s error=%s", device_id, error)
            raise StorageError(f"device {device_id} removal not saved: {error}") from None
        finally:
            del self._devices[device_id]
            self.schedules.forget(device_id)
            await self._forget_history(device_id)
            await self._forget_settings(device_id)
            await self._forget_dp_watch(device_id)
            self._power.pop(device_id, None)
            if self.energy.forget(device_id):
                await self._write_energy()
            self._sync().publish_removed(device_id, reserved=True)
        LOG.info("device removed device=%s range=reserved", device_id)

    async def _forget_dp_watch(self, device_id: str) -> None:
        watch = self.dp_watch
        try:
            await self.writer.run(lambda: watch.forget(device_id))
        except OSError as error:
            LOG.warning("device DP watch not cleaned device=%s error=%s", device_id, error)

    async def _forget_settings(self, device_id: str) -> None:
        settings = self.device_settings
        try:
            await self.writer.run(lambda: settings.forget(device_id))
        except OSError as error:
            LOG.warning("removed device picture not deleted device=%s error=%s", device_id, error)

    async def _forget_history(self, device_id: str) -> None:
        store = self.history
        if store is None:
            return
        try:
            await self.writer.run(lambda: store.forget(device_id))
        except (OSError, sqlite3.Error) as error:
            LOG.warning("removed device history not deleted device=%s error=%s", device_id, error)

    def _persist_removal(self, device_id: str, panel: bytes) -> None:
        self._write_panel(panel)
        self._secret_store().delete(device_id)
        allocations = self.channels.load()
        if device_id in allocations:
            self.channels.save(reserve(allocations, device_id, ReservedReason.REMOVED))

    async def list_reservations(self) -> list[Reservation]:
        allocations = await self.writer.run(self.channels.load)
        return [
            Reservation(
                item.device_id,
                item.first_channel,
                item.range_size,
                item.subdevice_id,
                item.reserved_reason.value if item.reserved_reason else None,
            )
            for item in list_reservations(allocations)
        ]

    @_one_change_at_a_time
    async def release_reservation(self, device_id: str, confirm_id: str) -> None:
        """WF7, BR1.11: remove a reserved range; other numbers do not change."""
        configured = self._configured_ids()

        def release() -> None:
            updated = release_reservation(self.channels.load(), device_id, confirm_id, configured)
            self.channels.save(updated)

        try:
            await self.writer.run(release)
        except UnknownReservationError:
            raise UnknownDeviceError(f"no reservation for device {device_id}") from None
        except ReservationActiveError:
            raise ReservationInUseError(
                f"range of {device_id} is active or still configured"
            ) from None
        except ConfirmMismatchError:
            raise ConfirmIdMismatchError(f"confirm_id does not match {device_id}") from None
        except ChannelStoreError as error:
            raise StorageError(str(error)) from None
        LOG.warning("channel reservation released device=%s", device_id)

    async def test_connection(self, new: NewDevice) -> TestConnectionResult:
        """BR1.13: connect, read and disconnect a temporary transport; nothing is saved."""
        self._validate_new(new)
        self.redaction.add(new.tuya_device_id, new.local_key)
        device = DeviceConfig(
            new.device_id,
            new.name,
            new.profile_id,
            new.address,
            SecretSource(secret_ref=new.device_id),
            protocol_version=new.protocol_version,
            origin=DeviceOrigin.PANEL,
        )
        secrets = DeviceSecrets(new.tuya_device_id, new.local_key)
        try:
            transport = self._transports().create(device, secrets, register=False)
        except TransportUnavailableError as error:
            raise CoreValidationError(error.issue.render(), [error.issue]) from None
        limit = 3 * self._config().transport_call_s
        try:
            dps, protocol = await asyncio.wait_for(asyncio.to_thread(_probe, transport), limit)
        except TimeoutError:
            return TestConnectionResult(False, "timeout", None, 0)
        except TransportError as error:
            return TestConnectionResult(False, error_kind(error).value, None, 0)
        return TestConnectionResult(True, None, protocol, len(dps))

    # --- C7 Observability ----------------------------------------------------------

    def status(self) -> GatewayStatus:
        sync = self._sync()
        devices: list[DeviceStatus] = []
        for device in self._devices.values():
            if not sync.knows(device.device_id):
                continue
            state = sync.device_state(device.device_id)
            devices.append(
                DeviceStatus(
                    device_id=device.device_id,
                    name=device.name,
                    origin=device.origin.value,
                    connection_state=state.connection_state.value,
                    protocol_version=state.protocol_version,
                    last_read_at=state.last_read_at,
                    next_retry_at=state.next_retry_at,
                    error_kind=state.error_kind.value if state.error_kind else None,
                    hint=state.hint,
                    validation_error=sync.validation_error(device.device_id),
                    abandoned_threads=sync.abandoned.device_count(device.device_id),
                )
            )
        for rejected in self._rejected:
            devices.append(
                DeviceStatus(
                    device_id=rejected.label,
                    name=rejected.label,
                    origin=rejected.origin.value,
                    connection_state=ConnectionState.CONFIG_ERROR.value,
                    validation_error="; ".join(issue.render() for issue in rejected.issues),
                )
            )
        store = self._secret_store()
        if self.bridge_probe is not None:
            self.board.bridge_connected = self.bridge_probe()
        return self.board.build(
            devices,
            store.status.value,
            self._config().effective_settings(),
            secret_store_reason=store.lock_reason.value if store.lock_reason else None,
            problems=self._problems(),
            supla_process=self.supla_process_probe() if self.supla_process_probe else None,
            update=self.update_probe() if self.update_probe else None,
        )

    def _problems(self) -> list[str]:
        problems = []
        if self.channel_error:
            problems.append(self.channel_error)
        config = self._config()
        if config.panel_file_error is not None:
            problems.append(config.panel_file_error.render())
        problems.extend(f"{source}: {problem}" for source, problem in self._reported.items())
        return problems

    def report_problem(self, source: str, problem: str | None) -> None:
        """C7 E7: set (or with ``None`` clear) the problem of one source, e.g. ``panel``.

        The text is redacted and shows up in ``status().problems`` as
        ``<source>: <problem>``; it must never carry a secret value.
        """
        if problem is None:
            self._reported.pop(source, None)
            return
        self._reported[source] = self.redaction.redact(problem)

    def recent_errors(self, limit: int = 100) -> list[ErrorEvent]:
        return self.error_log.recent(limit)

    def report_schedule(self, device_id: str, schedule: Mapping[str, Any]) -> None:
        """Called by the bridge after a ``schedule`` message: keep the device's weekly schedule.

        Read only: the panel shows it, nothing here acts on it (the SUPLA
        process runs the schedule). A device the core does not have is skipped.
        """
        if device_id not in self._devices:
            LOG.debug("supla schedule of an unknown device skipped device=%s", device_id)
            return
        try:
            record = record_from(schedule, self.clock.now().isoformat())
        except (KeyError, TypeError, ValueError) as error:
            LOG.warning("supla schedule not kept device=%s error=%s", device_id, error)
            return
        if self.schedules.report(device_id, record):
            LOG.info(
                "supla schedule device=%s enabled=%s programs=%d",
                device_id,
                record.enabled,
                len(record.programs),
            )

    def schedule(self, device_id: str) -> ScheduleRecord | None:
        """The last weekly schedule of the device, or ``None`` before the SUPLA process sent one."""
        return self.schedules.get(device_id)

    def report_supla_status(self, status: Mapping[str, Any]) -> None:
        """Called by the bridge (U5) after a ``supla_status`` message.

        ``last_error`` is redacted before it reaches the status board or the
        log (BR4.4, NFR3.24). The log gets one entry per change of
        ``registration`` (NFR9.15); a rejected registration is a WARNING with
        the English instruction (BR4.2). Health does not depend on it (BR4.3).
        """
        status = dict(status)
        if "last_error" in status:
            status["last_error"] = self.redaction.redact(str(status["last_error"]))
        previous = self.board.supla.get("registration")
        if not self.board.report_supla_status(status):
            return
        registration = self.board.supla.get("registration")
        if registration == previous:
            return
        hint = registration_hint(registration)
        level = logging.INFO if registration in {"registered", "pending"} else logging.WARNING
        LOG.log(
            level,
            "supla status cloud_connection=%s registration=%s last_error=%s%s",
            status.get("cloud_connection"),
            registration,
            status.get("last_error", ""),
            "" if hint is None else f" hint={hint}: {REGISTRATION_HINT_LOG[hint]}",
        )

    def register_redaction(self, values: Iterable[str]) -> None:
        """Extra values to redact, e.g. the GUID and AUTHKEY (BR2.6)."""
        self.redaction.add(*values)

    # --- C7 Admin -----------------------------------------------------------------------

    async def read_dps(self, device_id: str) -> RawDpsSnapshot:
        """A fresh raw read with ``device_hash`` and ``protocol_version`` (BR4.18, BR8.5)."""
        snapshot = await self._sync().read_dps(device_id)
        return replace(
            snapshot,
            device_hash=self._hashes.get(device_id),
            protocol_version=self._protocol_version(device_id),
        )

    async def raw_write(self, device_id: str, dp: str, value: Any) -> None:
        await self._sync().raw_write(device_id, dp, value)

    async def reset_device(self, device_id: str) -> ResetResult:
        return await self._sync().reset_device(device_id)

    @_one_change_at_a_time
    async def pause_device(self, device_id: str, minutes: int | None) -> DeviceConfigView:
        """Leave the unit to another client for ``minutes``; ``None`` comes back now.

        The supervisor stops, so the unit's one local connection is free (a
        test gateway, a capture on another machine). The device stays
        configured with its SUPLA channels (offline meanwhile, state
        ``disabled``) and reconnects by itself when the time ends. A second
        call sets a new end. The pause is kept in memory only: a restart of
        the gateway ends it.
        """
        if device_id not in self._devices:
            raise UnknownDeviceError(f"device {device_id} is not configured")
        if minutes is None:
            await self._resume(device_id)
            return self._view(device_id)
        if (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not PAUSE_MIN_MINUTES <= minutes <= PAUSE_MAX_MINUTES
        ):
            issue = ValidationIssue(
                "minutes", f"{PAUSE_MIN_MINUTES}-{PAUSE_MAX_MINUTES} minutes or null"
            )
            raise CoreValidationError(issue.render(), [issue])
        sync = self._sync()
        current = self._pauses.get(device_id)
        if current is not None and self._paused_until(device_id) is not None:
            current.task.cancel()
        else:
            spec = sync.spec(device_id) if sync.knows(device_id) else None
            if (
                spec is None
                or spec.transport_factory is None
                or spec.initial_state is not ConnectionState.CONNECTING
            ):
                raise PauseRefusedError(f"device {device_id} does not connect now")
            await sync.remove_device(device_id, publish=False)
            sync.add_device(replace(spec, initial_state=ConnectionState.DISABLED))
        until = self.clock.now().astimezone(UTC) + timedelta(minutes=minutes)
        task = asyncio.get_running_loop().create_task(
            self._resume_later(device_id, minutes * PAUSE_UNIT_S)
        )
        self._pauses[device_id] = _Pause(until, task)
        LOG.warning("device paused device=%s minutes=%d", device_id, minutes)
        return self._view(device_id)

    async def _resume_later(self, device_id: str, seconds: float) -> None:
        await self.clock.sleep(seconds)
        async with self._change_lock:
            await self._resume(device_id)

    async def _resume(self, device_id: str) -> None:
        """End a pause: the device connects again (nothing when it is not paused)."""
        pause = self._pauses.pop(device_id, None)
        if pause is None:
            return
        if pause.task is not asyncio.current_task():
            pause.task.cancel()
        sync = self.sync
        if sync is None or not sync.knows(device_id):
            return
        spec = sync.spec(device_id)
        if spec.initial_state is not ConnectionState.DISABLED:
            return  # rebuilt from its configuration meanwhile: it already connects
        await sync.remove_device(device_id, publish=False)
        sync.add_device(replace(spec, initial_state=ConnectionState.CONNECTING))
        LOG.info("device resumed device=%s", device_id)

    def _paused_until(self, device_id: str) -> str | None:
        pause = self._pauses.get(device_id)
        sync = self.sync
        if pause is None or sync is None or not sync.knows(device_id):
            return None
        if sync.spec(device_id).initial_state is not ConnectionState.DISABLED:
            return None
        return pause.until.isoformat(timespec="seconds")

    async def discover(self, timeout_s: float) -> list[DiscoveredDevice]:
        """BR8.2: UDP discovery in a worker thread, one at a time (a second: ``device_busy``)."""
        if isinstance(timeout_s, bool) or not MIN_DISCOVERY_S <= timeout_s <= MAX_DISCOVERY_S:
            raise CoreValidationError(
                f"timeout_s must be between {MIN_DISCOVERY_S} and {MAX_DISCOVERY_S}",
                [ValidationIssue("timeout_s", f"{MIN_DISCOVERY_S}-{MAX_DISCOVERY_S} seconds")],
            )
        if self._discovery.locked():
            raise DeviceBusyError("discovery is already running")
        async with self._discovery:
            LOG.info("discovery started timeout_s=%.1f", timeout_s)
            return await asyncio.to_thread(self._transports().discover, float(timeout_s))


def _probe(transport: TuyaTransport) -> tuple[dict[str, Any], str | None]:
    try:
        transport.connect()
        dps = transport.read_status()
        protocol = transport.health_check().protocol_version
    finally:
        transport.disconnect()
    return dps, protocol
