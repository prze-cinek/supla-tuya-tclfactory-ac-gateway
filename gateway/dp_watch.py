"""A changed set of DPs or protocol of a device (a firmware update, a reset).

The gateway keeps, per device, the *baseline*: the protocol version and the
DP ids of a full read. ``data/device-dps.json`` (0600, written atomically)
holds it and, when the device has changed, the *change*: the new set, what
was added and what is missing, and since when. A set must be the same in
``STABLE_READS`` full reads in a row before it counts, so a DP that comes
and goes once does not raise an alarm; a device that goes back to its
baseline the same way clears the change by itself. ``accept`` makes the new
set the baseline (the panel's "Accept the change").

A file that cannot be read is moved aside and the watch starts again: the
next full reads give a new baseline. Methods that write block (call them
through the volume writer); ``observe`` only works in memory and says
whether the file must be written.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.dp_watch")

DPS_FILE = "device-dps.json"
FORMAT = 1
STABLE_READS = 3
SAFE_ID = re.compile(r"^[a-z0-9-]{1,64}$")
DP_ID = re.compile(r"^[0-9]{1,4}$")


def _dp_order(dp: str) -> tuple[int, str]:
    return (int(dp), dp) if dp.isdigit() else (1_000_000, dp)


@dataclass(frozen=True)
class Fingerprint:
    protocol_version: str | None
    dps: tuple[str, ...]
    """DP ids of a full read, in numeric order."""
    since: str

    @classmethod
    def of(cls, dps: Iterable[str], protocol_version: str | None, since: str) -> Fingerprint:
        return cls(protocol_version, tuple(sorted(set(dps), key=_dp_order)), since)

    def same(self, other: Fingerprint) -> bool:
        return (self.protocol_version, self.dps) == (other.protocol_version, other.dps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": self.protocol_version,
            "dps": list(self.dps),
            "since": self.since,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Fingerprint:
        if not isinstance(data, dict):
            raise ValueError("not an object")
        dps = data.get("dps")
        protocol = data.get("protocol_version")
        since = data.get("since")
        if not isinstance(dps, list) or not all(
            isinstance(dp, str) and DP_ID.match(dp) for dp in dps
        ):
            raise ValueError("bad dps")
        if protocol is not None and not isinstance(protocol, str):
            raise ValueError("bad protocol_version")
        if not isinstance(since, str):
            raise ValueError("bad since")
        return cls.of(dps, protocol, since)


@dataclass(frozen=True)
class DpChange:
    """The device's set now differs from its baseline."""

    baseline: Fingerprint
    now: Fingerprint

    @property
    def added(self) -> tuple[str, ...]:
        return tuple(dp for dp in self.now.dps if dp not in self.baseline.dps)

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(dp for dp in self.baseline.dps if dp not in self.now.dps)

    @property
    def protocol_changed(self) -> bool:
        return self.baseline.protocol_version != self.now.protocol_version


@dataclass
class _Watch:
    baseline: Fingerprint | None = None
    change: Fingerprint | None = None
    candidate: Fingerprint | None = None
    seen: int = 0


@dataclass
class DpWatchStore:
    data_dir: Path
    stable_reads: int = STABLE_READS
    problem: str | None = None
    _devices: dict[str, _Watch] = field(default_factory=dict)

    @property
    def path(self) -> Path:
        return self.data_dir / DPS_FILE

    # --- reading ---------------------------------------------------------------------

    def load(self) -> None:
        self._devices = {}
        if not self.path.exists():
            return
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != FORMAT:
                raise ValueError("unknown format")
            devices = document.get("devices", {})
            if not isinstance(devices, dict):
                raise ValueError("devices is not an object")
            for device_id, entry in devices.items():
                if not SAFE_ID.match(str(device_id)) or not isinstance(entry, dict):
                    continue
                with contextlib.suppress(ValueError):
                    baseline = Fingerprint.from_dict(entry.get("baseline"))
                    change = entry.get("change")
                    self._devices[device_id] = _Watch(
                        baseline, Fingerprint.from_dict(change) if change is not None else None
                    )
        except (OSError, ValueError) as error:
            aside = self.path.with_name(f"{DPS_FILE}.broken")
            LOG.warning("device DP watch unusable, moved aside error=%s", error)
            self.problem = f"device DP watch unusable and moved to {aside.name}"
            self._devices = {}
            with contextlib.suppress(OSError):
                self.path.replace(aside)

    def baseline(self, device_id: str) -> Fingerprint | None:
        watch = self._devices.get(device_id)
        return watch.baseline if watch else None

    def change(self, device_id: str) -> DpChange | None:
        watch = self._devices.get(device_id)
        if watch is None or watch.baseline is None or watch.change is None:
            return None
        return DpChange(watch.baseline, watch.change)

    # --- observing -------------------------------------------------------------------

    def observe(
        self, device_id: str, dps: Iterable[str], protocol_version: str | None, at: str
    ) -> bool:
        """One full read; ``True`` when the baseline or the change is new (save the file)."""
        if not SAFE_ID.match(device_id):
            return False
        seen = Fingerprint.of((dp for dp in dps if DP_ID.match(dp)), protocol_version, at)
        if not seen.dps:
            return False
        watch = self._devices.setdefault(device_id, _Watch())
        if watch.baseline is None:
            watch.baseline = seen
            LOG.info("device DP baseline device=%s dps=%d", device_id, len(seen.dps))
            return True
        reference = watch.change or watch.baseline
        if seen.same(reference):
            watch.candidate, watch.seen = None, 0
            return False
        if watch.candidate is not None and seen.same(watch.candidate):
            watch.seen += 1
        else:
            watch.candidate, watch.seen = seen, 1
        if watch.seen < self.stable_reads:
            return False
        stable = watch.candidate
        watch.candidate, watch.seen = None, 0
        if stable.same(watch.baseline):
            watch.change = None
            LOG.info("device DP set back to its baseline device=%s", device_id)
            return True
        watch.change = stable
        change = DpChange(watch.baseline, stable)
        LOG.warning(
            "device DP set changed device=%s added=%s missing=%s protocol=%s->%s",
            device_id,
            ",".join(change.added) or "-",
            ",".join(change.missing) or "-",
            change.baseline.protocol_version or "?",
            change.now.protocol_version or "?",
        )
        return True

    # --- writing ---------------------------------------------------------------------

    def accept(self, device_id: str) -> bool:
        """The changed set becomes the baseline; ``False`` without a change."""
        watch = self._devices.get(device_id)
        if watch is None or watch.change is None:
            return False
        previous = (watch.baseline, watch.change)
        watch.baseline, watch.change = watch.change, None
        try:
            self.save()
        except OSError:
            watch.baseline, watch.change = previous
            raise
        return True

    def forget(self, device_id: str) -> None:
        if self._devices.pop(device_id, None) is not None:
            self.save()

    def save(self) -> None:
        devices: dict[str, dict[str, Any]] = {}
        for device_id, watch in sorted(self._devices.items()):
            if watch.baseline is None:
                continue
            entry: dict[str, Any] = {"baseline": watch.baseline.to_dict()}
            if watch.change is not None:
                entry["change"] = watch.change.to_dict()
            devices[device_id] = entry
        document = {"format": FORMAT, "devices": devices}
        data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        write_atomic(self.path, data)
