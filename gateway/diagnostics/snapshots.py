"""Snapshots, their diff and the diagnostic files (BR5.1, BR5.2, BR2.4; SD-U3-5).

A snapshot is the raw DPS of one device at one moment: ``device`` (the
``dev-`` hash from C5, BR8.5), ``taken_at`` (UTC), ``protocol_version`` and
``dps`` (DP number as text to the value). It never holds a secret.

Files go to ``<GATEWAY_DATA_DIR>/diagnostics/`` (``/data/diagnostics`` in
the container) through ``write_atomic`` with mode 0600. Every file has a
unique name ``<kind>-<dev-hash>-<UTC time>-<4 random characters>.json``, so
one file always has one writer; the gateway never writes there. Every
document goes through ``sanitize`` (anonymisation and redaction) first.
"""

from __future__ import annotations

import json
import os
import secrets
import string
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gateway.diagnostics.anonymize import sanitize
from gateway.diagnostics.errors import DeviceError
from gateway.observability.redaction import RedactionList
from gateway.registry.storage import DIR_MODE, FILE_MODE, write_atomic

DIAGNOSTICS_SUBDIR = "diagnostics"
DEFAULT_DATA_DIR = Path("/data")
UNKNOWN_DEVICE_HASH = "dev-unknown"
SNAPSHOT_KIND = "snapshot"
_SUFFIX_ALPHABET = string.ascii_lowercase + string.digits


def utc_text(moment: datetime) -> str:
    """UTC time as ISO 8601 with seconds and ``Z``."""
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Snapshot:
    """Raw DPS of one device (entities.md ``Snapshot``)."""

    device: str
    taken_at: str
    protocol_version: str | None
    dps: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "device": self.device,
            "taken_at": self.taken_at,
            "protocol_version": self.protocol_version,
            "dps": dict(self.dps),
        }

    @classmethod
    def from_read(cls, data: Mapping[str, Any], now: datetime) -> Snapshot:
        """A snapshot from a C5 ``read_dps`` result."""
        dps = data.get("dps")
        if not isinstance(dps, Mapping):
            raise DeviceError("gateway_bad_answer")
        version = data.get("protocol_version")
        return cls(
            device=str(data.get("device_hash") or UNKNOWN_DEVICE_HASH),
            taken_at=utc_text(now),
            protocol_version=str(version) if version is not None else None,
            dps={str(dp): value for dp, value in dps.items()},
        )

    @classmethod
    def from_dict(cls, document: object, source: str) -> Snapshot:
        """A snapshot from a file document; ``DeviceError`` when it is not one (BR5.2)."""
        if isinstance(document, Mapping) and isinstance(document.get("snapshot"), Mapping):
            document = document["snapshot"]
        if not isinstance(document, Mapping):
            raise DeviceError("not_a_snapshot", path=source)
        dps = document.get("dps")
        device = document.get("device")
        if not isinstance(dps, Mapping) or not isinstance(device, str):
            raise DeviceError("not_a_snapshot", path=source)
        version = document.get("protocol_version")
        return cls(
            device=device,
            taken_at=str(document.get("taken_at", "")),
            protocol_version=str(version) if version is not None else None,
            dps={str(dp): value for dp, value in dps.items()},
        )


def same_dp_value(left: Any, right: Any) -> bool:
    """Equal DP values of the same kind (``True`` is not ``1``)."""
    return isinstance(left, bool) == isinstance(right, bool) and left == right


@dataclass(frozen=True)
class SnapshotDiff:
    """DPs added, removed and changed between two snapshots (entities.md ``SnapshotDiff``)."""

    added: dict[str, Any] = field(default_factory=dict)
    removed: dict[str, Any] = field(default_factory=dict)
    changed: dict[str, tuple[Any, Any]] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.added or self.removed or self.changed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": dict(self.added),
            "removed": dict(self.removed),
            "changed": {dp: {"before": b, "after": a} for dp, (b, a) in self.changed.items()},
        }


def _dp_order(dp: str) -> tuple[int, str]:
    return (int(dp), dp) if dp.isdigit() else (1 << 30, dp)


def diff_dps(before: Mapping[str, Any], after: Mapping[str, Any]) -> SnapshotDiff:
    """Compare by DP number (BR5.2)."""
    added = {dp: after[dp] for dp in sorted(after, key=_dp_order) if dp not in before}
    removed = {dp: before[dp] for dp in sorted(before, key=_dp_order) if dp not in after}
    changed = {
        dp: (before[dp], after[dp])
        for dp in sorted(before, key=_dp_order)
        if dp in after and not same_dp_value(before[dp], after[dp])
    }
    return SnapshotDiff(added, removed, changed)


def diagnostics_dir(environ: Mapping[str, str]) -> Path:
    """``<GATEWAY_DATA_DIR>/diagnostics`` (``/data/diagnostics`` in the container)."""
    return Path(environ.get("GATEWAY_DATA_DIR", str(DEFAULT_DATA_DIR))) / DIAGNOSTICS_SUBDIR


def file_name(kind: str, device: str, now: datetime) -> str:
    """``<kind>-<dev-hash>-<UTC time>-<4 random characters>.json`` (SD-U3-5)."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    suffix = "".join(secrets.choice(_SUFFIX_ALPHABET) for _ in range(4))
    return f"{kind}-{device}-{stamp}-{suffix}.json"


def encode_document(document: Mapping[str, Any], redaction: RedactionList) -> bytes:
    """The sanitised JSON of a diagnostic document."""
    clean = sanitize(dict(document), redaction)
    return (json.dumps(clean, indent=2, ensure_ascii=False, sort_keys=False) + "\n").encode()


def write_document(path: Path, document: Mapping[str, Any], redaction: RedactionList) -> int:
    """Write a sanitised document with mode 0600; return its size in bytes."""
    data = encode_document(document, redaction)
    try:
        path.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        write_atomic(path, data, FILE_MODE)
    except OSError as error:
        raise DeviceError("file_write_failed", path=str(path), error=error.strerror) from error
    return len(data)


def new_file(directory: Path, kind: str, device: str, now: datetime) -> Path:
    """A path with a unique name in ``directory`` that does not exist yet."""
    while True:
        path = directory / file_name(kind, device, now)
        if not os.path.exists(path):
            return path


def load_json(path: Path) -> Any:
    """A JSON file for the file commands; errors name the path and the line only."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise DeviceError("file_unreadable", path=str(path)) from error
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise DeviceError("file_invalid_json", path=str(path), line=error.lineno) from None


def load_snapshot(path: Path) -> Snapshot:
    return Snapshot.from_dict(load_json(path), str(path))
