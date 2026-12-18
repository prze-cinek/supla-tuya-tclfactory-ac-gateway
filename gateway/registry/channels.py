"""Stable SUPLA channel ranges, SubDeviceIds and extra channels per device id.

U4 (BR1.1-BR1.4, BR1.11, BR1.12): ``channels.json`` on the data volume keeps
one ``ChannelAllocation`` per device id. A range and its ``subdevice_id``
depend only on the id, never on the position of the entry in a
configuration file. A new id gets the lowest free range of the configured
size that ends before channel 128 (ADR 0001) and the lowest free
``subdevice_id`` from 1; both are written once and never recalculated. A
disabled, removed or unconfigured device keeps its range as ``reserved``
with a reason; only ``release_reservation`` with a matching confirmation
returns the numbers to the pool.

U5 (BR2, file format 3): every allocation also keeps ``extra_channels``, a
map ``function -> {offset, kind}`` of SUPLA channels for functions outside
the native HVAC channel. ``assign_extra_channels`` (pure) adds an entry the
first time a function appears; an entry never changes its offset or kind and
is never removed while the allocation exists. Offsets 2 and 3 are always
reserved for ``fan_speed`` and ``swing``; ``features.*`` get the lowest
offset from 4 that was never used in the allocation and is below its
``range_size``, new functions of one calculation in alphabetical order.

Files of format 1 (U1: ``version: 1``, no ``subdevice_id``) and format 2
(U4) are migrated once on load, in memory and with one atomic write: the
original is first copied to ``channels.json.v1.bak`` or
``channels.json.v2.bak`` (mode 0600; an existing copy is never overwritten,
the new one gets a time suffix), then format 3 is written (NFR8.15). A file
that cannot be parsed, or has an unknown format, is never overwritten
(BR1.3, NFR8.15a).
"""

from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from gateway.registry.config import DeviceConfig, GatewayConfig
from gateway.registry.storage import write_atomic
from gateway.state.model import ExtraChannel
from gateway.validation import ValidationIssue

CHANNEL_LIMIT = 128
CHANNELS_FILE = "channels.json"
FORMAT_VERSION = 3
U4_VERSION = 2
U1_VERSION = 1
KNOWN_FORMATS = (U1_VERSION, U4_VERSION, FORMAT_VERSION)
NO_FREE_RANGE = "no free channel range"

FAN_SPEED = "fan_speed"
SWING = "swing"
FEATURE_PREFIX = "features."
FIXED_OFFSETS = {FAN_SPEED: 2, SWING: 3}
"""ADR 0001 points 2 and 4: 0 HVAC channel, 1 thermometer, 2 fan speed, 3 swing (BR2.2)."""
FIRST_FEATURE_OFFSET = 4

EXTRA_CHANNEL_KIND_CONFLICT = "extra_channel_kind_conflict"
EXTRA_CHANNEL_RANGE_FULL = "extra_channel_range_full"
EXTRA_CHANNEL_STORE_FAILED = "extra_channel_store_failed"

LOG = logging.getLogger("gateway.registry")


class AllocationStatus(StrEnum):
    ACTIVE = "active"
    RESERVED = "reserved"


class ReservedReason(StrEnum):
    DISABLED = "disabled"
    REMOVED = "removed"
    MISSING_FROM_CONFIG = "missing_from_config"


class ExtraChannelKind(StrEnum):
    """Kind of an extra channel; it follows only from the C2 function type (BR2.4)."""

    SWITCH = "switch"
    LEVEL = "level"
    MEASUREMENT = "measurement"


KIND_BY_TYPE = {
    "boolean": ExtraChannelKind.SWITCH,
    "enum": ExtraChannelKind.LEVEL,
    "composite": ExtraChannelKind.LEVEL,
    "integer": ExtraChannelKind.MEASUREMENT,
}
"""``string`` (and a missing type) gets no channel (BR2.4)."""


@dataclass(frozen=True)
class ExtraChannelSlot:
    """One stored extra channel of an allocation (ENT-U5-2); never changes once written."""

    function: str
    offset: int
    kind: ExtraChannelKind


@dataclass(frozen=True)
class ExtraChannelWarning:
    """A function that gets no new channel (BR2.7, BR2.8); ``code`` is a fixed code (NFR9.16)."""

    code: str
    function: str


@dataclass(frozen=True)
class ChannelAllocation:
    """A fixed channel range and SubDeviceId of one device id (entities.md).

    ``extra_channels`` (U5, format 3) is ordered by offset.
    """

    device_id: str
    first_channel: int
    range_size: int
    status: AllocationStatus
    allocated_at: str
    subdevice_id: int | None = None
    reserved_reason: ReservedReason | None = None
    extra_channels: tuple[ExtraChannelSlot, ...] = ()

    @property
    def end(self) -> int:
        return self.first_channel + self.range_size


class ChannelStoreError(Exception):
    """``channels.json`` cannot be read or written; the message names the file."""


class ReservationActiveError(Exception):
    """The range belongs to an active device or to an id that is still configured (C7)."""


class ConfirmMismatchError(Exception):
    """``confirm_id`` is not the device id of the reservation (C7)."""


class UnknownReservationError(Exception):
    """No allocation exists for the device id."""


# --- the file ------------------------------------------------------------------------


class ChannelStore:
    """Reads and writes ``<data dir>/channels.json``.

    ``now`` gives the time suffix of a backup copy whose plain name already
    exists (ISO 8601 text, like ``allocated_at``).
    """

    def __init__(self, data_dir: Path, now: Callable[[], str] | None = None) -> None:
        self.path = data_dir / CHANNELS_FILE
        self._now = now or _utc_now

    def backup_path(self, version: int) -> Path:
        """``channels.json.v<version>.bak``; with a time suffix when that name exists."""
        plain = self.path.with_name(f"{self.path.name}.v{version}.bak")
        if not plain.exists():
            return plain
        stamp = datetime.fromisoformat(self._now()).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        candidate = plain.with_name(f"{plain.name}.{stamp}")
        for number in itertools.count(1):
            if not candidate.exists():
                return candidate
            candidate = plain.with_name(f"{plain.name}.{stamp}-{number}")
        raise AssertionError("unreachable")  # pragma: no cover

    def load(self) -> dict[str, ChannelAllocation]:
        """Read the allocations; migrate a format 1 or 2 file once (backup, then format 3)."""
        if not self.path.exists():
            return {}
        try:
            raw = self.path.read_bytes()
            document = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as error:
            raise ChannelStoreError(
                f"{self.path}: invalid JSON (line {error.lineno}, column {error.colno}); "
                "the file is not overwritten, restore it from a backup"
            ) from None
        except (OSError, UnicodeDecodeError) as error:
            raise ChannelStoreError(f"{self.path}: cannot be read ({error})") from None
        version = self._format_of(document)
        allocations = self._parse(document, version)
        if version != FORMAT_VERSION:
            self._migrate(raw, version, allocations)
            if version == U1_VERSION:
                allocations = _numbered(allocations)
        return allocations

    def _format_of(self, document: object) -> int:
        if not isinstance(document, dict):
            raise self._problem("expected a JSON object")
        if "format_version" not in document:
            return U1_VERSION
        version = document["format_version"]
        if type(version) is not int or version not in KNOWN_FORMATS[1:]:
            raise ChannelStoreError(
                f"{self.path}: unknown format_version {version!r} (this gateway reads 1, 2 "
                f"and {FORMAT_VERSION}); the file is not overwritten. A newer image wrote it: "
                "update the image or restore a backup copy"
            )
        return int(version)

    def _problem(self, detail: str) -> ChannelStoreError:
        return ChannelStoreError(
            f"{self.path}: unexpected content; the file is not overwritten ({detail})"
        )

    def _parse(self, document: object, version: int) -> dict[str, ChannelAllocation]:
        key = "version" if version == U1_VERSION else "format_version"
        if not isinstance(document, dict) or document.get(key) != version:
            raise self._problem(f"expected format_version {FORMAT_VERSION} or version {U1_VERSION}")
        entries = document.get("allocations")
        if not isinstance(entries, list):
            raise self._problem("expected a list 'allocations'")
        allocations: dict[str, ChannelAllocation] = {}
        for index, entry in enumerate(entries):
            allocation = _parse_entry(entry, version)
            if allocation is None or allocation.device_id in allocations:
                raise self._problem(f"allocations[{index}]")
            allocations[allocation.device_id] = allocation
        problem = _consistency_problem(list(allocations.values()), version)
        if problem:
            raise self._problem(problem)
        return allocations

    def _migrate(
        self, raw: bytes, version: int, allocations: Mapping[str, ChannelAllocation]
    ) -> None:
        """Copy the original, then write format 3 once; the original stays on any error."""
        migrated = _numbered(allocations) if version == U1_VERSION else dict(allocations)
        backup = self.backup_path(version)
        try:
            write_atomic(backup, raw)
        except OSError as error:
            raise ChannelStoreError(
                f"{backup}: cannot be written ({error.strerror}); {self.path} is not migrated"
            ) from None
        self.save(migrated)
        LOG.info(
            "channel ranges migrated from format %d to format %d file=%s backup=%s devices=%d",
            version,
            FORMAT_VERSION,
            self.path,
            backup,
            len(migrated),
        )

    def save(self, allocations: Mapping[str, ChannelAllocation]) -> None:
        ordered = sorted(allocations.values(), key=lambda item: item.first_channel)
        document = {
            "format_version": FORMAT_VERSION,
            "allocations": [_entry(allocation) for allocation in ordered],
        }
        data = (json.dumps(document, indent=2) + "\n").encode("utf-8")
        try:
            write_atomic(self.path, data)
        except OSError as error:
            raise ChannelStoreError(f"{self.path}: cannot be written ({error.strerror})") from None


def _entry(allocation: ChannelAllocation) -> dict[str, Any]:
    return {
        "device_id": allocation.device_id,
        "first_channel": allocation.first_channel,
        "range_size": allocation.range_size,
        "subdevice_id": allocation.subdevice_id,
        "status": allocation.status.value,
        "reserved_reason": allocation.reserved_reason.value if allocation.reserved_reason else None,
        "allocated_at": allocation.allocated_at,
        "extra_channels": {
            slot.function: {"offset": slot.offset, "kind": slot.kind.value}
            for slot in allocation.extra_channels
        },
    }


def _parse_entry(entry: object, version: int) -> ChannelAllocation | None:
    if not isinstance(entry, dict):
        return None
    try:
        reason = entry.get("reserved_reason") if version != U1_VERSION else None
        allocation = ChannelAllocation(
            device_id=str(entry["device_id"]),
            first_channel=entry["first_channel"],
            range_size=entry["range_size"],
            status=AllocationStatus(entry["status"]),
            allocated_at=str(entry["allocated_at"]),
            subdevice_id=entry["subdevice_id"] if version != U1_VERSION else None,
            reserved_reason=ReservedReason(reason) if reason is not None else None,
        )
    except (KeyError, ValueError):
        return None
    numbers: list[object] = [allocation.first_channel, allocation.range_size]
    if version != U1_VERSION:
        numbers.append(allocation.subdevice_id)
    if not all(type(number) is int for number in numbers):
        return None
    if allocation.first_channel < 0 or allocation.range_size < 1:
        return None
    if allocation.subdevice_id is not None and allocation.subdevice_id < 1:
        return None
    if version != FORMAT_VERSION:
        return allocation
    slots = _parse_slots(entry.get("extra_channels"), allocation.range_size)
    return None if slots is None else replace(allocation, extra_channels=slots)


def _parse_slots(value: object, range_size: int) -> tuple[ExtraChannelSlot, ...] | None:
    """``extra_channels`` of a format 3 entry; ``None`` when it is not what format 3 writes."""
    if not isinstance(value, dict):
        return None
    slots: list[ExtraChannelSlot] = []
    for function, item in value.items():
        if not isinstance(item, dict) or not _channel_function(str(function)):
            return None
        offset = item.get("offset")
        try:
            kind = ExtraChannelKind(str(item.get("kind")))
        except ValueError:
            return None
        if type(offset) is not int or not 2 <= offset < range_size:
            return None
        fixed = FIXED_OFFSETS.get(str(function))
        if offset != fixed and (fixed is not None or offset < FIRST_FEATURE_OFFSET):
            return None
        slots.append(ExtraChannelSlot(str(function), offset, kind))
    if len({slot.offset for slot in slots}) != len(slots):
        return None
    return tuple(sorted(slots, key=lambda slot: slot.offset))


def _consistency_problem(allocations: Sequence[ChannelAllocation], version: int) -> str | None:
    ordered = sorted(allocations, key=lambda item: item.first_channel)
    if any(left.end > right.first_channel for left, right in itertools.pairwise(ordered)):
        return "overlapping ranges"
    if any(item.end > CHANNEL_LIMIT for item in ordered):
        return f"a range ends after channel {CHANNEL_LIMIT - 1}"
    numbers = [item.subdevice_id for item in ordered]
    if version != U1_VERSION and len(set(numbers)) != len(numbers):
        return "duplicate subdevice_id"
    return None


def _positions(allocations: Mapping[str, ChannelAllocation]) -> dict[str, int]:
    """U1 numbering: position of the range by first channel, from 1 (ADR 0001 point 3)."""
    ordered = sorted(allocations.values(), key=lambda item: item.first_channel)
    return {allocation.device_id: index for index, allocation in enumerate(ordered, start=1)}


def _numbered(allocations: Mapping[str, ChannelAllocation]) -> dict[str, ChannelAllocation]:
    """A U1 file with the ``subdevice_id`` of each position (the numbers U1 computed)."""
    return {
        device_id: replace(allocations[device_id], subdevice_id=number)
        for device_id, number in _positions(allocations).items()
    }


def subdevice_ids(allocations: Mapping[str, ChannelAllocation]) -> dict[str, int]:
    """SUPLA SubDeviceId per device id, as written in each allocation (BR1.2, BR1.12)."""
    return {
        device_id: allocation.subdevice_id
        for device_id, allocation in allocations.items()
        if allocation.subdevice_id is not None
    }


# --- extra channels (U5, BR2) ---------------------------------------------------------


def _channel_function(function: str) -> bool:
    return function in FIXED_OFFSETS or (
        function.startswith(FEATURE_PREFIX) and len(function) > len(FEATURE_PREFIX)
    )


@dataclass(frozen=True)
class FeatureRoom:
    """Room for ``features.*`` channels in one range: offsets from 4 below ``range_size``.

    ``used`` counts every slot ever given (active or not): an offset is never
    given twice, so a channel turned off keeps its place.
    """

    total: int
    used: int
    functions: frozenset[str]
    """Functions that already have a slot (they can always be turned on again)."""

    @property
    def free(self) -> int:
        return max(0, self.total - self.used)

    def fits(self, function: str) -> bool:
        return function in self.functions or self.free > 0

    def to_dict(self) -> dict[str, int]:
        return {"total": self.total, "used": self.used, "free": self.free}


def feature_room(allocation: ChannelAllocation) -> FeatureRoom:
    slots = [slot for slot in allocation.extra_channels if slot.offset >= FIRST_FEATURE_OFFSET]
    return FeatureRoom(
        total=max(0, allocation.range_size - FIRST_FEATURE_OFFSET),
        used=len(slots),
        functions=frozenset(slot.function for slot in slots),
    )


def channel_kind(capability: Mapping[str, Any] | None) -> ExtraChannelKind | None:
    """The kind of a visible function's channel.

    ``None`` for hidden, ``local_only`` (panel only), ``string`` or untyped.
    """
    if capability is None or capability.get("access") == "hidden":
        return None
    if capability.get("local_only"):
        return None
    return KIND_BY_TYPE.get(str(capability.get("type")))


def assign_extra_channels(
    allocation: ChannelAllocation, capabilities: Mapping[str, Mapping[str, Any]]
) -> tuple[ChannelAllocation, list[ExtraChannelWarning]]:
    """Add slots for functions seen for the first time (BR2.2-BR2.9); pure, no I/O.

    Existing slots never change. The result is ``allocation`` itself when
    nothing was added. Warnings: ``extra_channel_kind_conflict`` (a stored
    function now has another kind) and ``extra_channel_range_full`` (no free
    offset below ``range_size``).
    """
    stored = {slot.function: slot for slot in allocation.extra_channels}
    used = {slot.offset for slot in allocation.extra_channels}
    added: list[ExtraChannelSlot] = []
    warnings: list[ExtraChannelWarning] = []
    for function in sorted(capabilities):
        kind = channel_kind(capabilities[function]) if _channel_function(function) else None
        if kind is None:
            continue
        slot = stored.get(function)
        if slot is not None:
            if slot.kind is not kind:
                warnings.append(ExtraChannelWarning(EXTRA_CHANNEL_KIND_CONFLICT, function))
            continue
        offset = _free_offset(function, used, allocation.range_size)
        if offset is None:
            warnings.append(ExtraChannelWarning(EXTRA_CHANNEL_RANGE_FULL, function))
            continue
        used.add(offset)
        added.append(ExtraChannelSlot(function, offset, kind))
    if not added:
        return allocation, warnings
    slots = sorted((*allocation.extra_channels, *added), key=lambda slot: slot.offset)
    return replace(allocation, extra_channels=tuple(slots)), warnings


def _free_offset(function: str, used: set[int], range_size: int) -> int | None:
    fixed = FIXED_OFFSETS.get(function)
    if fixed is not None:
        return fixed if fixed < range_size and fixed not in used else None
    for offset in range(FIRST_FEATURE_OFFSET, range_size):
        if offset not in used:
            return offset
    return None


def extra_channels_of(
    allocation: ChannelAllocation | None, capabilities: Mapping[str, Mapping[str, Any]]
) -> tuple[ExtraChannel, ...]:
    """Every stored slot as C7/C3 ``ExtraChannel`` with today's access (BR2.4a, BR2.6, BR2.7)."""
    if allocation is None:
        return ()
    channels: list[ExtraChannel] = []
    for slot in allocation.extra_channels:
        capability = capabilities.get(slot.function)
        active = capability is not None and channel_kind(capability) is slot.kind
        values: tuple[str, ...] | None = None
        access = "read_only"
        if active and capability is not None:
            access = str(capability.get("access"))
            if slot.kind is ExtraChannelKind.LEVEL and "values" in capability:
                values = tuple(str(value) for value in capability["values"])
        channels.append(
            ExtraChannel(slot.function, slot.kind.value, slot.offset, active, access, values)
        )
    return tuple(channels)


# --- allocation ----------------------------------------------------------------------


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def lowest_free_range(allocations: Iterable[ChannelAllocation], range_size: int) -> int | None:
    """Lowest first channel whose range overlaps nothing and ends before 128 (BR1.2)."""
    taken = sorted(allocations, key=lambda item: item.first_channel)
    for first in sorted({0, *(item.end for item in taken)}):
        end = first + range_size
        if end > CHANNEL_LIMIT:
            return None
        if all(end <= item.first_channel or first >= item.end for item in taken):
            return first
    return None


def lowest_free_subdevice_id(allocations: Iterable[ChannelAllocation]) -> int:
    used = {item.subdevice_id for item in allocations}
    return next(number for number in itertools.count(1) if number not in used)


def allocate(
    allocations: Mapping[str, ChannelAllocation],
    device_id: str,
    range_size: int,
    now: Callable[[], str] = _utc_now,
) -> ChannelAllocation | None:
    """A new active allocation for ``device_id``, or ``None`` when no range is free."""
    first = lowest_free_range(allocations.values(), range_size)
    if first is None:
        return None
    return ChannelAllocation(
        device_id=device_id,
        first_channel=first,
        range_size=range_size,
        status=AllocationStatus.ACTIVE,
        allocated_at=now(),
        subdevice_id=lowest_free_subdevice_id(allocations.values()),
    )


def no_free_range_issue(device_id: str, range_size: int) -> ValidationIssue:
    return ValidationIssue(
        f"devices.{device_id}",
        f"a free channel range of {range_size} (limit {CHANNEL_LIMIT} channels reached)",
        NO_FREE_RANGE,
    )


def assign_ranges(
    existing: Mapping[str, ChannelAllocation],
    devices: Sequence[DeviceConfig],
    range_size: int,
    now: Callable[[], str] = _utc_now,
    configured_ids: Iterable[str] = (),
) -> tuple[dict[str, ChannelAllocation], dict[str, ValidationIssue]]:
    """Keep existing ranges, allocate new ids in order, set statuses and reasons (BR1.2, BR1.4).

    ``configured_ids`` are ids of rejected entries: they are in a file, so
    their ranges stay reserved but are not ``missing_from_config``.
    """
    allocations = dict(existing)
    issues: dict[str, ValidationIssue] = {}
    for device in devices:
        if device.device_id in allocations:
            continue
        allocation = allocate(allocations, device.device_id, range_size, now)
        if allocation is None:
            issues[device.device_id] = no_free_range_issue(device.device_id, range_size)
            continue
        allocations[device.device_id] = allocation
    by_id = {device.device_id: device for device in devices}
    rejected = set(configured_ids)
    for device_id, allocation in allocations.items():
        status, reason = _status(by_id.get(device_id), device_id in rejected, allocation)
        if (allocation.status, allocation.reserved_reason) != (status, reason):
            allocations[device_id] = replace(allocation, status=status, reserved_reason=reason)
    return allocations, issues


def _status(
    device: DeviceConfig | None, is_rejected: bool, allocation: ChannelAllocation
) -> tuple[AllocationStatus, ReservedReason | None]:
    if device is not None and device.enabled:
        return AllocationStatus.ACTIVE, None
    if device is not None:
        return AllocationStatus.RESERVED, ReservedReason.DISABLED
    if is_rejected:
        return AllocationStatus.RESERVED, allocation.reserved_reason
    if allocation.reserved_reason is ReservedReason.REMOVED:
        return AllocationStatus.RESERVED, ReservedReason.REMOVED
    return AllocationStatus.RESERVED, ReservedReason.MISSING_FROM_CONFIG


# --- reservations (BR1.11) ------------------------------------------------------------


def list_reservations(allocations: Mapping[str, ChannelAllocation]) -> list[ChannelAllocation]:
    """Reserved allocations ordered by first channel."""
    reserved = [item for item in allocations.values() if item.status is AllocationStatus.RESERVED]
    return sorted(reserved, key=lambda item: item.first_channel)


def release_reservation(
    allocations: Mapping[str, ChannelAllocation],
    device_id: str,
    confirm_id: str,
    configured_ids: Iterable[str],
) -> dict[str, ChannelAllocation]:
    """Allocations without the released one; the other ranges and numbers do not change."""
    allocation = allocations.get(device_id)
    if allocation is None:
        raise UnknownReservationError(device_id)
    if allocation.status is AllocationStatus.ACTIVE or device_id in set(configured_ids):
        raise ReservationActiveError(device_id)
    if confirm_id != device_id:
        raise ConfirmMismatchError(device_id)
    return {key: value for key, value in allocations.items() if key != device_id}


def reserve(
    allocations: Mapping[str, ChannelAllocation], device_id: str, reason: ReservedReason
) -> dict[str, ChannelAllocation]:
    """Allocations with ``device_id`` reserved for ``reason`` (``remove_device``, BR1.10)."""
    updated = dict(allocations)
    updated[device_id] = replace(
        allocations[device_id], status=AllocationStatus.RESERVED, reserved_reason=reason
    )
    return updated


# --- start of the gateway ------------------------------------------------------------


@dataclass(frozen=True)
class RegisteredDevice:
    """A valid device entry with its allocation, or the issue that blocks it."""

    config: DeviceConfig
    allocation: ChannelAllocation | None
    issue: ValidationIssue | None = None
    subdevice_id: int | None = None


class DeviceRegistry:
    """Combines the configuration with ``channels.json`` at start (WF1 step 7)."""

    def __init__(self, store: ChannelStore, now: Callable[[], str] = _utc_now) -> None:
        self.store = store
        self._now = now
        self._warned: set[tuple[str, str, str]] = set()
        """(code, device id, function) already logged since this start (NFR9.16)."""

    def assign_extra_channels(
        self, device_id: str, capabilities: Mapping[str, Mapping[str, Any]]
    ) -> ChannelAllocation | None:
        """Add extra channels for new functions and save them (BR2.1, BR2.5, BR2.10).

        The file is written only when a slot was added. When ``save`` fails
        (``ChannelStoreError``) the stored allocation is kept, one
        ``extra_channel_store_failed`` error is logged per device and start,
        and the next calculation tries again; the device is not stopped.
        Returns ``None`` when the device has no allocation. A failing
        ``load`` raises ``ChannelStoreError`` to the caller.
        """
        allocations = self.store.load()
        allocation = allocations.get(device_id)
        if allocation is None:
            return None
        updated, warnings = assign_extra_channels(allocation, capabilities)
        for warning in warnings:
            self._warn_once(warning.code, device_id, warning.function)
        if updated is allocation:
            return allocation
        try:
            self.store.save({**allocations, device_id: updated})
        except ChannelStoreError as error:
            if self._first(EXTRA_CHANNEL_STORE_FAILED, device_id, ""):
                LOG.error(
                    "extra channels not saved code=%s device=%s error=%s",
                    EXTRA_CHANNEL_STORE_FAILED,
                    device_id,
                    error,
                    extra={"error_kind": "config", "error_scope": device_id},
                )
            return allocation
        added = [slot for slot in updated.extra_channels if slot not in allocation.extra_channels]
        LOG.info(
            "extra channels assigned device=%s channels=%s",
            device_id,
            ",".join(f"{slot.function}:{slot.offset}:{slot.kind.value}" for slot in added),
        )
        return updated

    def _first(self, code: str, device_id: str, function: str) -> bool:
        key = (code, device_id, function)
        if key in self._warned:
            return False
        self._warned.add(key)
        return True

    def _warn_once(self, code: str, device_id: str, function: str) -> None:
        if not self._first(code, device_id, function):
            return
        if code == EXTRA_CHANNEL_RANGE_FULL:
            # The user expects a channel that will not come: "Recent errors" in S1.
            LOG.error(
                "extra channel not assigned code=%s device=%s function=%s"
                " (no free channel in the device's range)",
                code,
                device_id,
                function,
                extra={"error_kind": "config", "error_scope": device_id},
            )
        else:
            LOG.warning(
                "extra channel not assigned code=%s device=%s function=%s",
                code,
                device_id,
                function,
            )

    def register(self, config: GatewayConfig) -> list[RegisteredDevice]:
        """Return every valid device with its range; persist new or changed allocations.

        Raises ``ChannelStoreError`` when the file is unreadable or cannot be
        written; the caller then starts no devices (BR1.3).
        """
        existing = self.store.load()
        self._warn_size_change(existing, config.channel_range_size)
        rejected_ids = [item.device_id for item in config.rejected_devices if item.device_id]
        allocations, issues = assign_ranges(
            existing, config.devices, config.channel_range_size, self._now, rejected_ids
        )
        if allocations != existing:
            self.store.save(allocations)
            LOG.info("channel ranges saved file=%s devices=%d", self.store.path, len(allocations))
        return [
            RegisteredDevice(
                config=device,
                allocation=allocations.get(device.device_id),
                issue=issues.get(device.device_id),
                subdevice_id=_number(allocations.get(device.device_id)),
            )
            for device in config.devices
        ]

    def list_reservations(self) -> list[ChannelAllocation]:
        return list_reservations(self.store.load())

    def release_reservation(
        self, device_id: str, confirm_id: str, configured_ids: Iterable[str]
    ) -> None:
        """Remove a reserved allocation (BR1.11); raises the C7 errors, writes nothing then."""
        updated = release_reservation(self.store.load(), device_id, confirm_id, configured_ids)
        self.store.save(updated)
        LOG.warning("channel reservation released device=%s", device_id)

    @staticmethod
    def _warn_size_change(existing: Mapping[str, ChannelAllocation], range_size: int) -> None:
        differing = sorted(
            device_id
            for device_id, allocation in existing.items()
            if allocation.range_size != range_size
        )
        if differing:
            LOG.warning(
                "channel range size is %d but existing ranges keep their size devices=%s",
                range_size,
                ",".join(differing),
            )


def _number(allocation: ChannelAllocation | None) -> int | None:
    return allocation.subdevice_id if allocation is not None else None
