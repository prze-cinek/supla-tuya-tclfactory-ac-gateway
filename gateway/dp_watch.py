"""A changed set of DPs or protocol of a device (a firmware update, a reset).

A single status read is not the device's whole DP set: a read right after
the connection can carry one DP, and some DPs come only in some modes. So
the gateway learns the *baseline*, per device, as the union of the DP ids of
its first ``BASELINE_READS`` reads, with the protocol version. After that:

- a baseline DP absent from ``MISSING_READS`` reads in a row is *missing*
  (about an hour at the default poll of 60 s); reads of a unit that is off
  count neither way unless they carry the DP, because after a power cut a
  unit that is off can leave out what only its outdoor part knows;
- the protocol differing in ``PROTOCOL_READS`` reads in a row has *changed*;
- a new DP seen in ``ADDED_READS`` reads joins the baseline quietly when a
  read carries it with every baseline DP; otherwise it waits and is listed
  as *added* once a change is shown.

Missing DPs or another protocol make the *change* the panel shows; when the
DPs come back and the protocol is the old one again, it clears by itself.
``accept`` makes the device as it is now the new baseline.

``data/device-dps.json`` (0600, written atomically) keeps the baseline and
the change; the read counters live in memory and start again after a
restart (a stored change keeps its counters full, so it stays). A file that
cannot be read is moved aside and the baselines are learned again. Methods
that write block (call them through the volume writer); ``observe`` only
works in memory and says whether the file must be written.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.dp_watch")

DPS_FILE = "device-dps.json"
FORMAT = 2
BASELINE_READS = 10
MISSING_READS = 60
PROTOCOL_READS = 3
ADDED_READS = 3
SAFE_ID = re.compile(r"^[a-z0-9-]{1,64}$")
DP_ID = re.compile(r"^[0-9]{1,4}$")


def _dp_order(dp: str) -> int:
    return int(dp)


def _sorted(dps: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(set(dps), key=_dp_order))


def _dp_list(value: Any, name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(
        isinstance(dp, str) and DP_ID.match(dp) for dp in value
    ):
        raise ValueError(f"bad {name}")
    return _sorted(value)


def _text(value: Any, name: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise ValueError(f"bad {name}")
    return value


@dataclass(frozen=True)
class Baseline:
    protocol_version: str | None
    dps: tuple[str, ...]
    """DP ids in numeric order: the union of the reads that made the baseline."""
    since: str
    reads: int = BASELINE_READS
    """Reads in the union; below ``BASELINE_READS`` the baseline is still learned."""

    @property
    def complete(self) -> bool:
        return self.reads >= BASELINE_READS

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": self.protocol_version,
            "dps": list(self.dps),
            "since": self.since,
            "reads": self.reads,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Baseline:
        if not isinstance(data, dict):
            raise ValueError("not an object")
        reads = data.get("reads", BASELINE_READS)
        if not isinstance(reads, int) or reads < 1:
            raise ValueError("bad reads")
        return cls(
            _text(data.get("protocol_version"), "protocol_version", optional=True),
            _dp_list(data.get("dps"), "dps"),
            str(_text(data.get("since"), "since")),
            reads,
        )


@dataclass(frozen=True)
class DpChange:
    """The device now differs from its baseline: DPs missing or another protocol."""

    baseline: Baseline
    protocol_version: str | None
    missing: tuple[str, ...]
    added: tuple[str, ...]
    since: str

    @property
    def protocol_changed(self) -> bool:
        return self.protocol_version != self.baseline.protocol_version

    def same(self, other: DpChange | None) -> bool:
        return other is not None and (
            self.protocol_version,
            self.missing,
            self.added,
        ) == (other.protocol_version, other.missing, other.added)

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": self.protocol_version,
            "missing": list(self.missing),
            "added": list(self.added),
            "since": self.since,
        }

    @classmethod
    def from_dict(cls, baseline: Baseline, data: Any) -> DpChange:
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return cls(
            baseline,
            _text(data.get("protocol_version"), "protocol_version", optional=True),
            _dp_list(data.get("missing"), "missing"),
            _dp_list(data.get("added"), "added"),
            str(_text(data.get("since"), "since")),
        )


@dataclass
class _Watch:
    baseline: Baseline
    change: DpChange | None = None
    absent: dict[str, int] = field(default_factory=dict)
    """Reads in a row without each baseline DP (reads of a unit that is off left out)."""
    seen: dict[str, int] = field(default_factory=dict)
    """Reads with each DP that is not in the baseline."""
    protocol: str | None = None
    protocol_reads: int = 0
    """Reads in a row with ``protocol``, another protocol than the baseline's."""

    def restore_counters(self) -> None:
        """A stored change stays after a restart until the device shows otherwise."""
        change = self.change
        if change is None:
            return
        self.absent = dict.fromkeys(change.missing, MISSING_READS)
        self.seen = dict.fromkeys(change.added, ADDED_READS)
        if change.protocol_changed:
            self.protocol, self.protocol_reads = change.protocol_version, PROTOCOL_READS


@dataclass
class DpWatchStore:
    data_dir: Path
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
            if not isinstance(document, dict) or document.get("format") not in (1, FORMAT):
                raise ValueError("unknown format")
            devices = document.get("devices", {})
            if not isinstance(devices, dict):
                raise ValueError("devices is not an object")
            for device_id, entry in devices.items():
                if not SAFE_ID.match(str(device_id)) or not isinstance(entry, dict):
                    continue
                with contextlib.suppress(ValueError):
                    watch = _Watch(Baseline.from_dict(entry.get("baseline")))
                    change = entry.get("change")
                    if change is not None and document["format"] == FORMAT:
                        watch.change = DpChange.from_dict(watch.baseline, change)
                        watch.restore_counters()
                    self._devices[device_id] = watch
        except (OSError, ValueError) as error:
            aside = self.path.with_name(f"{DPS_FILE}.broken")
            LOG.warning("device DP watch unusable, moved aside error=%s", error)
            self.problem = f"device DP watch unusable and moved to {aside.name}"
            self._devices = {}
            with contextlib.suppress(OSError):
                self.path.replace(aside)

    def baseline(self, device_id: str) -> Baseline | None:
        watch = self._devices.get(device_id)
        return watch.baseline if watch else None

    def change(self, device_id: str) -> DpChange | None:
        watch = self._devices.get(device_id)
        return watch.change if watch else None

    # --- observing -------------------------------------------------------------------

    def observe(
        self,
        device_id: str,
        dps: Iterable[str],
        protocol_version: str | None,
        at: str,
        *,
        off: bool = False,
    ) -> bool:
        """One status read; ``True`` when the baseline or the change is new (save the file).

        ``off``: the read says the unit is off, so an absent DP is not counted.
        """
        if not SAFE_ID.match(device_id):
            return False
        read = {dp for dp in dps if DP_ID.match(dp)}
        if not read:
            return False
        watch = self._devices.get(device_id)
        if watch is None:
            self._devices[device_id] = _Watch(Baseline(protocol_version, _sorted(read), at, 1))
            return True
        base = watch.baseline
        if not base.complete:
            watch.baseline = replace(
                base,
                dps=_sorted({*base.dps, *read}),
                protocol_version=base.protocol_version or protocol_version,
                reads=base.reads + 1,
            )
            if watch.baseline.complete:
                LOG.info("device DP baseline device=%s dps=%d", device_id, len(watch.baseline.dps))
                return True
            return False
        return self._compare(device_id, watch, read, protocol_version, at, off)

    def _compare(
        self,
        device_id: str,
        watch: _Watch,
        read: set[str],
        protocol: str | None,
        at: str,
        off: bool,
    ) -> bool:
        base = watch.baseline
        for dp in base.dps:
            if dp in read:
                watch.absent[dp] = 0
            elif not off:
                watch.absent[dp] = watch.absent.get(dp, 0) + 1
        for dp in read.difference(base.dps):
            watch.seen[dp] = watch.seen.get(dp, 0) + 1
        if protocol and base.protocol_version and protocol != base.protocol_version:
            if protocol == watch.protocol:
                watch.protocol_reads += 1
            else:
                watch.protocol, watch.protocol_reads = protocol, 1
        elif protocol:
            watch.protocol, watch.protocol_reads = None, 0
        changed = False
        if base.protocol_version is None and protocol:
            watch.baseline = base = replace(base, protocol_version=protocol)
            changed = True
        missing = _sorted(dp for dp in base.dps if watch.absent.get(dp, 0) >= MISSING_READS)
        added = _sorted(dp for dp, count in watch.seen.items() if count >= ADDED_READS)
        now_protocol = (
            watch.protocol if watch.protocol_reads >= PROTOCOL_READS else base.protocol_version
        )
        if not missing and now_protocol == base.protocol_version:
            if added and all(dp in read for dp in base.dps):
                # new DPs in a read with every old one: the device just shows more
                watch.baseline = replace(base, dps=_sorted({*base.dps, *added}))
                for dp in added:
                    watch.seen.pop(dp, None)
                LOG.info("device DP set grew device=%s added=%s", device_id, ",".join(added))
                changed = True
            if watch.change is not None:
                watch.change = None
                LOG.info("device DP set back to its baseline device=%s", device_id)
                changed = True
            return changed
        found = DpChange(base, now_protocol, missing, added, at)
        if found.same(watch.change):
            return changed
        watch.change = found
        LOG.warning(
            "device DP set changed device=%s missing=%s added=%s protocol=%s->%s",
            device_id,
            ",".join(missing) or "-",
            ",".join(added) or "-",
            base.protocol_version or "?",
            now_protocol or "?",
        )
        return True

    # --- writing ---------------------------------------------------------------------

    def accept(self, device_id: str, at: str) -> bool:
        """The device as it is now becomes the baseline; ``False`` without a change."""
        watch = self._devices.get(device_id)
        if watch is None or watch.change is None:
            return False
        previous = watch
        change = watch.change
        dps = _sorted({*watch.baseline.dps, *change.added}.difference(change.missing))
        self._devices[device_id] = _Watch(Baseline(change.protocol_version, dps, at))
        try:
            self.save()
        except OSError:
            self._devices[device_id] = previous
            raise
        return True

    def forget(self, device_id: str) -> None:
        if self._devices.pop(device_id, None) is not None:
            self.save()

    def save(self) -> None:
        devices: dict[str, dict[str, Any]] = {}
        for device_id, watch in sorted(self._devices.items()):
            entry: dict[str, Any] = {"baseline": watch.baseline.to_dict()}
            if watch.change is not None:
                entry["change"] = watch.change.to_dict()
            devices[device_id] = entry
        document = {"format": FORMAT, "devices": devices}
        data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        write_atomic(self.path, data)
