"""Energy analysis of a capture session in the energy mode (``capture_script.energy_items``).

The session has two observation windows: the unit off (``energy_off``) and
the unit under load (``energy_load``), and optional readings of a plug-in
energy meter in kWh before, between and after them. For every numeric DP
(``int`` or ``float``, not ``bool``) the analysis takes its values in order
(the before snapshot, the raw events, the after snapshot) in each window and
classifies it:

- ``energy_counter``: never goes down, rises in the load window and rises
  at least twice as fast there as in the off window (a cumulative energy
  counter);
- ``power``: goes up and down, and its mean in the load window is clearly
  above the mean in the off window (a power reading; it may be refreshed
  only every few minutes, as DP 116 of the unit in
  ``docs/research/dps-evidence-table.md``, every 2 minutes);
- ``none`` otherwise (clocks, counters of time, settings).

With meter readings the scale is guessed: the counter rise divided by the
kWh of the meter gives a power of ten (1 = kWh, 100 = 0.01 kWh, 1000 = Wh);
for ``power`` the mean value divided by the mean watts from the meter. The
meter kWh come from the readings after the off window and after the load
window (``meter_window`` ``load``); without the middle reading, from the
readings at the start and after the load (``off_load``: both windows
together). A guess is a hypothesis until a second session gives the same
number.
DPs listed in ``ignore`` (the functions of the profile, the target
temperature set for the load) are left out.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from gateway.diagnostics.capture_engine import dp_key

OFF = "energy_off"
LOAD = "energy_load"
METERS = ("energy_meter_start", "energy_meter_off", "energy_meter_load")
COUNTER = "energy_counter"
POWER = "power"
NONE = "none"


@dataclass(frozen=True)
class Window:
    """The values of one DP in one observation window."""

    values: tuple[float, ...]
    seconds: float

    @property
    def rise(self) -> float:
        return self.values[-1] - self.values[0] if self.values else 0.0

    @property
    def mean(self) -> float:
        return sum(self.values) / len(self.values) if self.values else 0.0

    @property
    def falls(self) -> bool:
        return any(b < a for a, b in zip(self.values, self.values[1:], strict=False))


@dataclass(frozen=True)
class Candidate:
    """One DP and what it did in the two windows."""

    dp: str
    kind: str
    off: Window
    load: Window
    scale: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "dp": self.dp,
            "kind": self.kind,
            "off": {
                "first": _first(self.off),
                "last": _last(self.off),
                "rise": self.off.rise,
                "values": list(self.off.values),
            },
            "load": {
                "first": _first(self.load),
                "last": _last(self.load),
                "rise": self.load.rise,
                "mean": round(self.load.mean, 3),
                "values": list(self.load.values),
            },
            "scale": self.scale,
        }


@dataclass(frozen=True)
class EnergyReport:
    """Every numeric DP of the session, the meter kWh and the verdict.

    ``meter_window`` says which windows the meter kWh cover: ``load`` or
    ``off_load`` (module docstring); ``None`` without usable readings.
    """

    candidates: tuple[Candidate, ...]
    meter_kwh: float | None
    load_s: float
    meter_window: str | None = None

    @property
    def counter(self) -> Candidate | None:
        return next((c for c in self.candidates if c.kind == COUNTER), None)

    @property
    def power(self) -> Candidate | None:
        return next((c for c in self.candidates if c.kind == POWER), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "meter_kwh": self.meter_kwh,
            "meter_window": self.meter_window,
            "load_s": self.load_s,
            "candidates": [c.to_dict() for c in self.candidates if c.kind != NONE],
        }


def _first(window: Window) -> float | None:
    return window.values[0] if window.values else None


def _last(window: Window) -> float | None:
    return window.values[-1] if window.values else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _series(step: Mapping[str, Any], dp: str) -> tuple[float, ...]:
    values: list[float] = []
    sources: list[Mapping[str, Any]] = []
    before = step.get("before") or {}
    sources.append(before.get("dps", {}) if isinstance(before, Mapping) else {})
    sources.extend(dict(e.get("changed", {})) for e in step.get("events", []))
    after = step.get("after") or {}
    sources.append(after.get("dps", {}) if isinstance(after, Mapping) else {})
    for dps in sources:
        number = _number(dps.get(dp)) if isinstance(dps, Mapping) else None
        if number is not None and (not values or values[-1] != number):
            values.append(number)
    return tuple(values)


def _numeric_dps(steps: Iterable[Mapping[str, Any]]) -> set[str]:
    found: set[str] = set()
    for step in steps:
        for part in ("before", "after"):
            snapshot = step.get(part) or {}
            dps = snapshot.get("dps", {}) if isinstance(snapshot, Mapping) else {}
            found |= {str(dp) for dp, value in dps.items() if _number(value) is not None}
        for event in step.get("events", []):
            changed = dict(event.get("changed", {}))
            found |= {str(dp) for dp, value in changed.items() if _number(value) is not None}
    return found


def _power_of_ten(ratio: float) -> int | None:
    if ratio <= 0 or not math.isfinite(ratio):
        return None
    exponent = round(math.log10(ratio))
    # Accept only a ratio near a power of ten (within a factor of 2).
    return exponent if abs(math.log10(ratio) - exponent) < math.log10(2) else None


def _both(off: Window, load: Window) -> Window:
    """The two windows as one, for the meter readings at the start and after the load."""
    values = off.values + (load.values[1:] if off.values[-1:] == load.values[:1] else load.values)
    return Window(values, off.seconds + load.seconds)


def classify(
    dp: str,
    off: Window,
    load: Window,
    meter_kwh: float | None,
    meter_window: str = "load",
) -> Candidate:
    """The kind of one DP from its two windows (module docstring)."""
    falls = off.falls or load.falls
    off_rate = off.rise / off.seconds if off.seconds else 0.0
    load_rate = load.rise / load.seconds if load.seconds else 0.0
    measured = _both(off, load) if meter_window == "off_load" else load
    if not falls and load.rise > 0 and load_rate >= 2 * max(off_rate, 0.0):
        scale = _power_of_ten(measured.rise / meter_kwh) if meter_kwh else None
        return Candidate(dp, COUNTER, off, load, scale)
    if falls and len(set(load.values)) >= 2 and load.mean > 2 * max(off.mean, 0.0) + 1:
        scale = None
        if meter_kwh and measured.seconds:
            watts = meter_kwh * 1000 / (measured.seconds / 3600)
            scale = _power_of_ten(measured.mean / watts) if watts else None
        return Candidate(dp, POWER, off, load, scale)
    return Candidate(dp, NONE, off, load)


def _meter(readings: Sequence[float | None]) -> tuple[float | None, str | None]:
    """The meter kWh and the windows they cover (module docstring)."""
    start, after_off, after_load = readings
    if after_off is not None and after_load is not None:
        kwh, window = after_load - after_off, "load"
    elif start is not None and after_load is not None:
        kwh, window = after_load - start, "off_load"
    else:
        return None, None
    return (kwh, window) if kwh > 0 else (None, None)


def analyze(steps: Sequence[Mapping[str, Any]], ignore: Iterable[str] = ()) -> EnergyReport | None:
    """The energy report of a session; ``None`` when it has no energy windows."""
    by_instruction = {step.get("instruction"): step for step in steps}
    off_step, load_step = by_instruction.get(OFF), by_instruction.get(LOAD)
    if off_step is None or load_step is None:
        return None
    if off_step.get("status") == "skipped" or load_step.get("status") == "skipped":
        return None
    readings = [_number(by_instruction.get(key, {}).get("target_value")) for key in METERS]
    meter, window = _meter(readings)
    off_s = float(off_step.get("window_s") or 0)
    load_s = float(load_step.get("window_s") or 0)
    skip = set(ignore)
    candidates = []
    for dp in sorted(_numeric_dps((off_step, load_step)) - skip, key=dp_key):
        off = Window(_series(off_step, dp), off_s)
        load = Window(_series(load_step, dp), load_s)
        candidates.append(classify(dp, off, load, meter, window or "load"))
    rank = {COUNTER: 0, POWER: 1, NONE: 2}
    ordered = sorted(candidates, key=lambda c: (rank[c.kind], dp_key(c.dp)))
    return EnergyReport(tuple(ordered), meter, load_s, window)
