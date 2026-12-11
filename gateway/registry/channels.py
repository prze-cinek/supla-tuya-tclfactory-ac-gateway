"""Stable SUPLA channel ranges and SubDeviceIds per device id (BR1.1-BR1.4, BR1.11, BR1.12).

``channels.json`` on the data volume keeps one ``ChannelAllocation`` per
device id, in file format 2 (``format_version: 2``). A range and its
``subdevice_id`` depend only on the id, never on the position of the entry
in a configuration file. A new id gets the lowest free range of the
configured size that ends before channel 128 (ADR 0001) and the lowest free
``subdevice_id`` from 1; both are written once and never recalculated. A
disabled, removed or unconfigured device keeps its range as ``reserved``
with a reason; only ``release_reservation`` with a matching confirmation
returns the numbers to the pool.

A U1 file (``version: 1``, no ``subdevice_id``) is migrated once on load:
every allocation gets the ``subdevice_id`` of its position by first channel
(the same numbers U1 computed), the old file is kept as
``channels.json.v1.bak`` and the new format is written (RD-U4-3). The file
is written atomically with mode 0600; a file that cannot be parsed is never
overwritten (BR1.3).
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
from gateway.validation import ValidationIssue

CHANNEL_LIMIT = 128
CHANNELS_FILE = "channels.json"
BACKUP_SUFFIX = ".v1.bak"
FORMAT_VERSION = 2
U1_VERSION = 1
NO_FREE_RANGE = "no free channel range"

LOG = logging.getLogger("gateway.registry")


class AllocationStatus(StrEnum):
    ACTIVE = "active"
    RESERVED = "reserved"


class ReservedReason(StrEnum):
    DISABLED = "disabled"
    REMOVED = "removed"
    MISSING_FROM_CONFIG = "missing_from_config"


@dataclass(frozen=True)
class ChannelAllocation:
    """A fixed channel range and SubDeviceId of one device id (entities.md)."""

    device_id: str
    first_channel: int
    range_size: int
    status: AllocationStatus
    allocated_at: str
    subdevice_id: int | None = None
    reserved_reason: ReservedReason | None = None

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
    """Reads and writes ``<data dir>/channels.json``."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / CHANNELS_FILE

    @property
    def backup_path(self) -> Path:
        return self.path.with_name(self.path.name + BACKUP_SUFFIX)

    def load(self) -> dict[str, ChannelAllocation]:
        """Read the allocations; migrate a U1 file once (backup, then format 2)."""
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
        if isinstance(document, dict) and "format_version" not in document:
            allocations = self._parse(document, U1_VERSION)
            self._migrate(raw, allocations)
            return self.load()
        return self._parse(document, FORMAT_VERSION)

    def _problem(self, detail: str) -> ChannelStoreError:
        return ChannelStoreError(
            f"{self.path}: unexpected content; the file is not overwritten ({detail})"
        )

    def _parse(self, document: object, version: int) -> dict[str, ChannelAllocation]:
        key = "format_version" if version == FORMAT_VERSION else "version"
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

    def _migrate(self, raw: bytes, allocations: Mapping[str, ChannelAllocation]) -> None:
        numbered = {
            device_id: replace(allocations[device_id], subdevice_id=number)
            for device_id, number in _positions(allocations).items()
        }
        try:
            write_atomic(self.backup_path, raw)
        except OSError as error:
            raise ChannelStoreError(
                f"{self.backup_path}: cannot be written ({error.strerror}); "
                f"{self.path} is not migrated"
            ) from None
        self.save(numbered)
        LOG.info(
            "channel ranges migrated to format %d file=%s backup=%s devices=%d",
            FORMAT_VERSION,
            self.path,
            self.backup_path,
            len(numbered),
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
    }


def _parse_entry(entry: object, version: int) -> ChannelAllocation | None:
    if not isinstance(entry, dict):
        return None
    try:
        reason = entry.get("reserved_reason") if version == FORMAT_VERSION else None
        allocation = ChannelAllocation(
            device_id=str(entry["device_id"]),
            first_channel=entry["first_channel"],
            range_size=entry["range_size"],
            status=AllocationStatus(entry["status"]),
            allocated_at=str(entry["allocated_at"]),
            subdevice_id=entry["subdevice_id"] if version == FORMAT_VERSION else None,
            reserved_reason=ReservedReason(reason) if reason is not None else None,
        )
    except (KeyError, ValueError):
        return None
    numbers: list[object] = [allocation.first_channel, allocation.range_size]
    if version == FORMAT_VERSION:
        numbers.append(allocation.subdevice_id)
    if not all(type(number) is int for number in numbers):
        return None
    if allocation.first_channel < 0 or allocation.range_size < 1:
        return None
    if allocation.subdevice_id is not None and allocation.subdevice_id < 1:
        return None
    return allocation


def _consistency_problem(allocations: Sequence[ChannelAllocation], version: int) -> str | None:
    ordered = sorted(allocations, key=lambda item: item.first_channel)
    if any(left.end > right.first_channel for left, right in itertools.pairwise(ordered)):
        return "overlapping ranges"
    if any(item.end > CHANNEL_LIMIT for item in ordered):
        return f"a range ends after channel {CHANNEL_LIMIT - 1}"
    numbers = [item.subdevice_id for item in ordered]
    if version == FORMAT_VERSION and len(set(numbers)) != len(numbers):
        return "duplicate subdevice_id"
    return None


def _positions(allocations: Mapping[str, ChannelAllocation]) -> dict[str, int]:
    """U1 numbering: position of the range by first channel, from 1 (ADR 0001 point 3)."""
    ordered = sorted(allocations.values(), key=lambda item: item.first_channel)
    return {allocation.device_id: index for index, allocation in enumerate(ordered, start=1)}


def subdevice_ids(allocations: Mapping[str, ChannelAllocation]) -> dict[str, int]:
    """SUPLA SubDeviceId per device id, as written in each allocation (BR1.2, BR1.12)."""
    return {
        device_id: allocation.subdevice_id
        for device_id, allocation in allocations.items()
        if allocation.subdevice_id is not None
    }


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
