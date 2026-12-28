"""A room thermometer of another SUPLA device (SupLAN) and its advice.

The panel may give a device the channel of a thermometer in its room and two
thresholds. With the mode ``heat`` it would heat below ``start_at`` and stop
at ``stop_at``; ``cool`` is the mirror image: cool above ``start_at``, stop at
``stop_at``. The SUPLA process reads the channel (C3 ``room_sensors`` and
``room_reading``) and the core says what it would do now, the **advice**:

- the mode (``heat`` or ``cool``) past ``start_at``, ``wait`` once the room
  has reached ``stop_at``;
- between the two the last advice stays (hysteresis); without one there is
  none until a threshold is crossed;
- a reading outside 0-45 °C is a broken sensor: no advice, the last one is
  kept for the next good reading.

Nothing here sends a command to the air conditioner: with ``control`` in the
setting ``gateway.thermostat`` follows the advice, without it the panel only
shows it. The readings and the advice are kept in memory only: the SUPLA
process sends them again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

HEAT = "heat"
COOL = "cool"
MODES = (HEAT, COOL)
WAIT = "wait"
WAITING = "waiting"
"""``access`` before the SUPLA process said anything (C3 ``RoomAccess``)."""
VIA = ("server", "lan")
CHANNEL_MAX = 2**31 - 1
THRESHOLD_MIN_C = 5.0
THRESHOLD_MAX_C = 35.0
STEP_C = 0.5
"""Step of the thresholds and the smallest gap between them."""
READING_MIN_C = 0.0
READING_MAX_C = 45.0


class RoomSensorError(ValueError):
    """A setting that cannot be used; ``field`` is the one to correct."""

    def __init__(self, field: str, expected: str) -> None:
        super().__init__(f"{field}: {expected}")
        self.field = field
        self.expected = expected


@dataclass(frozen=True)
class RoomSensor:
    """The panel setting of one device."""

    channel_id: int
    via: str
    mode: str
    start_at: float
    stop_at: float
    control: bool = False
    """The gateway turns the unit on and off itself (``gateway.thermostat``)."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "via": self.via,
            "mode": self.mode,
            "start_at": self.start_at,
            "stop_at": self.stop_at,
            "control": self.control,
        }


def _threshold(data: Mapping[str, Any], field: str) -> float:
    value = data.get(field)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not THRESHOLD_MIN_C <= value <= THRESHOLD_MAX_C
        or value % STEP_C != 0
    ):
        raise RoomSensorError(
            field, f"{THRESHOLD_MIN_C:g}-{THRESHOLD_MAX_C:g} °C in steps of {STEP_C:g}"
        )
    return float(value)


def sensor_from(data: Mapping[str, Any]) -> RoomSensor:
    """A checked setting; raises ``RoomSensorError`` with the first wrong field."""
    channel_id = data.get("channel_id")
    if (
        isinstance(channel_id, bool)
        or not isinstance(channel_id, int)
        or not 1 <= channel_id <= CHANNEL_MAX
    ):
        raise RoomSensorError("channel_id", "the id of a channel in SUPLA Cloud")
    via = data.get("via")
    if via not in VIA:
        raise RoomSensorError("via", " or ".join(VIA))
    mode = data.get("mode")
    if mode not in MODES:
        raise RoomSensorError("mode", " or ".join(MODES))
    start_at = _threshold(data, "start_at")
    stop_at = _threshold(data, "stop_at")
    gap = stop_at - start_at if mode == HEAT else start_at - stop_at
    if gap < STEP_C:
        side = "above" if mode == HEAT else "below"
        raise RoomSensorError("stop_at", f"at least {STEP_C:g} °C {side} start_at")
    control = data.get("control", False)
    if not isinstance(control, bool):
        raise RoomSensorError("control", "true or false")
    return RoomSensor(channel_id, str(via), str(mode), start_at, stop_at, control)


def plausible(temperature: float | None) -> bool:
    return temperature is not None and READING_MIN_C <= temperature <= READING_MAX_C


def decide(sensor: RoomSensor, temperature: float, last: str | None) -> str | None:
    """The advice for a plausible reading; ``last`` is the previous advice."""
    sign = 1 if sensor.mode == HEAT else -1
    if temperature * sign < sensor.start_at * sign:
        return sensor.mode
    if temperature * sign >= sensor.stop_at * sign:
        return WAIT
    return last


@dataclass
class _Record:
    access: str = WAITING
    temperature: float | None = None
    at: datetime | None = None
    decision: str | None = None
    mode: str | None = None
    """The mode of ``decision``: another mode starts without one."""


class RoomBook:
    """device_id -> the last reading and advice."""

    def __init__(self) -> None:
        self._records: dict[str, _Record] = {}

    def report(
        self, device_id: str, sensor: RoomSensor, reading: Mapping[str, Any], now: datetime
    ) -> bool:
        """Keep a ``room_reading`` message; ``True`` when the advice changed."""
        record = self._records.setdefault(device_id, _Record())
        record.access = str(reading["access"])
        temperature = reading["temperature"]
        record.temperature = None if temperature is None else float(temperature)
        record.at = (
            None if temperature is None else now - timedelta(seconds=int(reading["age_s"] or 0))
        )
        return self.review(device_id, sensor)

    def review(self, device_id: str, sensor: RoomSensor) -> bool:
        """The advice for the last reading (also after new thresholds); ``True`` when it changed."""
        record = self._records.get(device_id)
        if record is None:
            return False
        if record.mode != sensor.mode:
            record.mode, record.decision = sensor.mode, None
        if record.temperature is None or not plausible(record.temperature):
            return False
        decision = decide(sensor, record.temperature, record.decision)
        changed = decision != record.decision
        record.decision = decision
        return changed

    def seen(self, device_id: str) -> tuple[str | None, bool, datetime | None]:
        """The last advice, whether the thermometer gives a possible value, and its time."""
        record = self._records.get(device_id) or _Record()
        return record.decision, plausible(record.temperature), record.at

    def forget(self, device_id: str) -> None:
        self._records.pop(device_id, None)

    def view(self, device_id: str, sensor: RoomSensor) -> dict[str, Any]:
        """The setting with the reading, for the panel."""
        record = self._records.get(device_id) or _Record()
        return {
            **sensor.to_dict(),
            "access": record.access,
            "temperature": record.temperature,
            "at": record.at.isoformat(timespec="seconds") if record.at is not None else None,
            "advice": record.decision if plausible(record.temperature) else None,
        }
