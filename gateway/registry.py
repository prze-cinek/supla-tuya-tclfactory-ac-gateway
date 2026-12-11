"""Device registry: stable SUPLA channel ranges per device id (BR1.1-BR1.4, NFR8.4).

``channels.json`` on the data volume keeps one ``ChannelAllocation`` per
device id. A range depends only on the id, never on the position of the
entry in ``gateway.yaml``. A new id gets the next free range of the
configured size; a range, once written, never changes or moves to another
id. A disabled or removed device keeps its range as ``reserved``.

The file is written atomically (temporary file in the same directory,
``fsync``, ``rename``, ``fsync`` of the directory) with mode 0600. A file
that cannot be parsed is never overwritten.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from gateway.config import DeviceConfig, GatewayConfig
from gateway.validation import ValidationIssue

CHANNEL_LIMIT = 128
CHANNELS_FILE = "channels.json"
FILE_VERSION = 1

LOG = logging.getLogger("gateway.registry")


class AllocationStatus(StrEnum):
    ACTIVE = "active"
    RESERVED = "reserved"


@dataclass(frozen=True)
class ChannelAllocation:
    """A fixed channel range of one device id (entities.md)."""

    device_id: str
    first_channel: int
    range_size: int
    status: AllocationStatus
    allocated_at: str

    @property
    def end(self) -> int:
        return self.first_channel + self.range_size


class ChannelStoreError(Exception):
    """``channels.json`` cannot be read or written; the message names the file."""


def write_atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Write ``data`` to ``path`` atomically with ``mode`` (NFR8.4)."""
    directory = path.parent
    temporary = directory / f".{path.name}.tmp-{os.getpid()}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    directory_fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


class ChannelStore:
    """Reads and writes ``<data dir>/channels.json``."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / CHANNELS_FILE

    def load(self) -> dict[str, ChannelAllocation]:
        if not self.path.exists():
            return {}
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ChannelStoreError(
                f"{self.path}: invalid JSON (line {error.lineno}, column {error.colno}); "
                "the file is not overwritten, restore it from a backup"
            ) from None
        except (OSError, UnicodeDecodeError) as error:
            raise ChannelStoreError(f"{self.path}: cannot be read ({error})") from None
        return self._parse(document)

    def _parse(self, document: object) -> dict[str, ChannelAllocation]:
        problem = f"{self.path}: unexpected content; the file is not overwritten"
        if not isinstance(document, dict) or document.get("version") != FILE_VERSION:
            raise ChannelStoreError(f"{problem} (expected version {FILE_VERSION})")
        entries = document.get("allocations")
        if not isinstance(entries, list):
            raise ChannelStoreError(f"{problem} (expected a list 'allocations')")
        allocations: dict[str, ChannelAllocation] = {}
        for index, entry in enumerate(entries):
            allocation = _parse_entry(entry)
            if allocation is None or allocation.device_id in allocations:
                raise ChannelStoreError(f"{problem} (allocations[{index}])")
            allocations[allocation.device_id] = allocation
        if _overlapping(list(allocations.values())):
            raise ChannelStoreError(f"{problem} (overlapping ranges)")
        return allocations

    def save(self, allocations: Mapping[str, ChannelAllocation]) -> None:
        ordered = sorted(allocations.values(), key=lambda item: item.first_channel)
        document = {
            "version": FILE_VERSION,
            "allocations": [_entry(allocation) for allocation in ordered],
        }
        data = (json.dumps(document, indent=2) + "\n").encode("utf-8")
        try:
            write_atomic(self.path, data)
        except OSError as error:
            raise ChannelStoreError(f"{self.path}: cannot be written ({error.strerror})") from None


def _entry(allocation: ChannelAllocation) -> dict[str, Any]:
    entry = asdict(allocation)
    entry["status"] = allocation.status.value
    return entry


def _parse_entry(entry: object) -> ChannelAllocation | None:
    if not isinstance(entry, dict):
        return None
    try:
        allocation = ChannelAllocation(
            device_id=str(entry["device_id"]),
            first_channel=entry["first_channel"],
            range_size=entry["range_size"],
            status=AllocationStatus(entry["status"]),
            allocated_at=str(entry["allocated_at"]),
        )
    except (KeyError, ValueError):
        return None
    numbers = (allocation.first_channel, allocation.range_size)
    if not all(type(number) is int for number in numbers):
        return None
    if allocation.first_channel < 0 or allocation.range_size < 1:
        return None
    return allocation


def _overlapping(allocations: Sequence[ChannelAllocation]) -> bool:
    ordered = sorted(allocations, key=lambda item: item.first_channel)
    return any(left.end > right.first_channel for left, right in itertools.pairwise(ordered))


def subdevice_ids(allocations: Mapping[str, ChannelAllocation]) -> dict[str, int]:
    """SUPLA SubDeviceId per device id: position of its range by first channel, from 1 (ADR 0001).

    Every allocation counts, active and reserved, so a device that is
    disabled, has a configuration error or was removed from ``gateway.yaml``
    keeps its number and never shifts the numbers of the other devices.
    """
    ordered = sorted(allocations.values(), key=lambda item: item.first_channel)
    return {allocation.device_id: index for index, allocation in enumerate(ordered, start=1)}


@dataclass(frozen=True)
class RegisteredDevice:
    """A valid device entry with its allocation, or the issue that blocks it."""

    config: DeviceConfig
    allocation: ChannelAllocation | None
    issue: ValidationIssue | None = None
    subdevice_id: int | None = None


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def assign_ranges(
    existing: Mapping[str, ChannelAllocation],
    devices: Sequence[DeviceConfig],
    range_size: int,
    now: Callable[[], str] = _utc_now,
) -> tuple[dict[str, ChannelAllocation], dict[str, ValidationIssue]]:
    """Keep existing ranges, add ranges for new ids in YAML order, set statuses (BR1.2, BR1.4)."""
    allocations = dict(existing)
    issues: dict[str, ValidationIssue] = {}
    enabled = {device.device_id for device in devices if device.enabled}
    for device in devices:
        if device.device_id in allocations:
            continue
        first = max((item.end for item in allocations.values()), default=0)
        if first + range_size > CHANNEL_LIMIT:
            issues[device.device_id] = ValidationIssue(
                f"devices.{device.device_id}",
                f"a free channel range of {range_size} (limit {CHANNEL_LIMIT} channels reached)",
            )
            continue
        allocations[device.device_id] = ChannelAllocation(
            device_id=device.device_id,
            first_channel=first,
            range_size=range_size,
            status=AllocationStatus.ACTIVE,
            allocated_at=now(),
        )
    for device_id, allocation in allocations.items():
        status = AllocationStatus.ACTIVE if device_id in enabled else AllocationStatus.RESERVED
        if allocation.status is not status:
            allocations[device_id] = replace(allocation, status=status)
    return allocations, issues


class DeviceRegistry:
    """Combines the configuration with ``channels.json`` at start (WF3 step 3)."""

    def __init__(self, store: ChannelStore) -> None:
        self.store = store

    def register(self, config: GatewayConfig) -> list[RegisteredDevice]:
        """Return every valid device with its range; persist new or changed ranges.

        Raises ``ChannelStoreError`` when the file is unreadable or cannot be
        written; the caller then starts no devices (BR1.3).
        """
        existing = self.store.load()
        self._warn_size_change(existing, config.channel_range_size)
        allocations, issues = assign_ranges(existing, config.devices, config.channel_range_size)
        if allocations != existing:
            self.store.save(allocations)
            LOG.info("channel ranges saved file=%s devices=%d", self.store.path, len(allocations))
        numbers = subdevice_ids(allocations)
        return [
            RegisteredDevice(
                config=device,
                allocation=allocations.get(device.device_id),
                issue=issues.get(device.device_id),
                subdevice_id=numbers.get(device.device_id),
            )
            for device in config.devices
        ]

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
