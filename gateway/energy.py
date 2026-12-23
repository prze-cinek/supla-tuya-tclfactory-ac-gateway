"""Energy use per day, summed from the measuring windows an air conditioner reports.

A profile with ``profile.energy`` names three DPs: the energy of the current
window and the start and end of that window (unix time). The unit reports a
new window every few minutes (120 s on family A), so the gateway adds the
windows up; it keeps no total of its own. Rules, per device:

- the first window ever seen only marks where counting starts;
- a window whose end was already seen adds nothing (every poll repeats it);
- a later end with the same start is the same window grown: the difference
  is added; with another start it is a new window: all of it is added;
- an end far in the past means the unit's clock started again (a power cut),
  so counting goes on from there;
- a value no air conditioner can use in that time is left out.

What the unit used while the gateway was stopped or offline is not known and
not counted, nor is a window that no poll saw (a poll interval above the
length of a window). Days are days of the container's local time (``TZ``).

``data/energy.json`` (0600, written atomically) keeps the last window and the
days in Wh for ``KEEP_DAYS`` days. A file that cannot be read is moved aside
and counting starts again. ``load`` and ``write`` block (call them through the
volume writer); the rest works in memory.
"""

from __future__ import annotations

import contextlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from gateway.profiles.library import EnergyMeter
from gateway.registry.storage import write_atomic

LOG = logging.getLogger("gateway.energy")

ENERGY_FILE = "energy.json"
FORMAT = 1
KEEP_DAYS = 400
SUMMARY_DAYS = 30
CLOCK_RESET_S = 3600
MAX_POWER_W = 20_000


@dataclass(frozen=True)
class Measured:
    """A window not seen before: its length and the energy added for it."""

    seconds: int
    wh: int | None
    """``None``: the window was not added (the first one, an impossible value)."""

    @property
    def watts(self) -> int | None:
        """The mean power of the window."""
        return None if self.wh is None else round(self.wh * 3600 / max(self.seconds, 1))


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataclass
class _Account:
    since: str
    """The day counting started (ISO)."""
    start: int
    end: int
    counted: int
    """Wh of the last window already added."""
    days: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "since": self.since,
            "window": [self.start, self.end, self.counted],
            "days_wh": dict(sorted(self.days.items())),
        }

    @classmethod
    def from_dict(cls, data: Any) -> _Account:
        if not isinstance(data, dict):
            raise ValueError("not an object")
        window = [_whole(item) for item in data["window"]]
        days = {
            date.fromisoformat(day).isoformat(): _whole(wh) for day, wh in data["days_wh"].items()
        }
        if len(window) != 3 or None in window or None in days.values():
            raise ValueError("not a whole number")
        start, end, counted = (int(item or 0) for item in window)
        since = date.fromisoformat(data["since"]).isoformat()
        return cls(since, start, end, counted, {day: int(wh or 0) for day, wh in days.items()})


class EnergyStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / ENERGY_FILE
        self.problem: str | None = None
        self._devices: dict[str, _Account] = {}

    def load(self) -> None:
        self._devices = {}
        if not self.path.exists():
            return
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != FORMAT:
                raise ValueError("unknown format")
            self._devices = {
                str(device_id): _Account.from_dict(entry)
                for device_id, entry in document["devices"].items()
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            aside = self.path.with_name(f"{ENERGY_FILE}.broken")
            LOG.warning("energy file unusable, moved aside error=%s", error)
            self.problem = f"energy file unusable and moved to {aside.name}"
            with contextlib.suppress(OSError):
                self.path.replace(aside)

    def observe(
        self, device_id: str, meter: EnergyMeter, dps: Mapping[str, Any], today: date
    ) -> Measured | None:
        """One status read; the window it holds, or ``None`` when that was seen before."""
        raw, start, end = (_whole(dps.get(dp)) for dp in (meter.dp, meter.start_dp, meter.end_dp))
        if raw is None or start is None or end is None or raw < 0 or not 0 < start < end:
            return None
        energy = round(raw * 1000 / 10**meter.scale)
        account = self._devices.get(device_id)
        if account is None:
            self._devices[device_id] = _Account(today.isoformat(), start, end, energy)
            return Measured(end - start, None)
        if account.end - CLOCK_RESET_S <= end <= account.end:
            return None
        added, seconds = energy, end - start
        if start == account.start:
            added = max(0, energy - account.counted)
            seconds = max(1, end - account.end)
        account.start, account.end, account.counted = start, end, energy
        if added * 3600 > MAX_POWER_W * max(end - start, 120):
            LOG.warning("energy window left out device=%s wh=%d", device_id, added)
            return Measured(seconds, None)
        day = today.isoformat()
        account.days[day] = account.days.get(day, 0) + added
        oldest = (today - timedelta(days=KEEP_DAYS)).isoformat()
        account.days = {key: wh for key, wh in account.days.items() if key > oldest}
        return Measured(seconds, added)

    def summary(self, device_id: str, today: date) -> dict[str, Any] | None:
        """kWh of today, yesterday and the last 30 days; ``None`` before the first window."""
        account = self._devices.get(device_id)
        if account is None:
            return None
        yesterday = (today - timedelta(days=1)).isoformat()
        first = (today - timedelta(days=SUMMARY_DAYS - 1)).isoformat()
        return {
            "since": account.since,
            "today_kwh": account.days.get(today.isoformat(), 0) / 1000,
            "yesterday_kwh": (
                account.days.get(yesterday, 0) / 1000 if account.since <= yesterday else None
            ),
            "last_30_days_kwh": sum(wh for day, wh in account.days.items() if day >= first) / 1000,
        }

    def forget(self, device_id: str) -> bool:
        return self._devices.pop(device_id, None) is not None

    def dump(self) -> bytes:
        """The file's content now (in the loop, before ``write`` runs elsewhere)."""
        devices = {key: item.to_dict() for key, item in sorted(self._devices.items())}
        document = {"format": FORMAT, "devices": devices}
        return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"

    def write(self, content: bytes) -> None:
        write_atomic(self.path, content)
