"""The thermostat of a room: turns the unit on and off by a room thermometer.

One ``Thermostat`` per device whose ``RoomSensor`` has ``control``. It is pure
logic: the core calls ``step`` every few seconds with what it sees and sends
the returned changes as a command with the source ``room``.

- ``running``: the unit is on in the mode of the setting with a target past
  ``stop_at`` (its own sensor hangs in warmer air and would stop too early);
  when the unit's sensor comes close to the target, the target moves on;
- ``idle``: the unit is off; both phases last at least ``MIN_PHASE``, which
  spares the compressor;
- ``paused``: somebody changed the power, the mode or the temperature another
  way (the panel, SUPLA, the remote), the unit does not answer or refuses. The
  thermostat never argues: only the user starts it again;
- no phase before the first decision: the unit is left as it is.

Without a good reading for ``STALE`` nothing starts, and a running unit gets
the target ``stop_at``, so that its own sensor ends the work.

``data/thermostat.json`` (0600) keeps the phases over a restart; a backup
leaves it out. A file that cannot be read is dropped: the next reading decides
again. ``ThermostatStore`` is blocking (call it through the volume writer).
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from gateway.registry.storage import write_atomic
from gateway.room import HEAT, WAIT, RoomSensor

LOG = logging.getLogger("gateway.thermostat")

THERMOSTAT_FILE = "thermostat.json"
FORMAT = 1

RUNNING = "running"
IDLE = "idle"
PAUSED = "paused"
PHASES = (RUNNING, IDLE, PAUSED)

MANUAL = "manual"
NO_ANSWER = "no_answer"
REFUSED = "refused"

POWER = "power"
MODE = "mode"
TARGET = "target_temperature"
FIELDS = frozenset({POWER, MODE, TARGET})
"""What the thermostat sets; a change of one of them by somebody else pauses it."""

MARGIN_C = 4.0
"""How far past ``stop_at`` the target of a running unit goes."""
NEAR_C = 1.0
AHEAD_C = 2.0
"""The unit's sensor within ``NEAR_C`` of the target: the target goes ``AHEAD_C`` past it."""
MIN_PHASE = timedelta(minutes=10)
STALE = timedelta(minutes=15)
FROZEN = timedelta(minutes=60)
"""A reading this old is not believed even when the thermometer seems online."""
LONG_RUN = timedelta(hours=3)
RETRY = timedelta(seconds=60)
TRIES = 3
SETTLE = timedelta(seconds=30)
"""After a command the unit may report other values for a moment (its memory of a mode)."""


@dataclass(frozen=True)
class Limits:
    """The target temperatures the unit takes."""

    minimum: float = 16.0
    maximum: float = 31.0
    step: float = 1.0


@dataclass(frozen=True)
class Seen:
    """What the core knows at one moment."""

    now: datetime
    advice: str | None
    available: bool
    """The thermometer is online and gives a possible temperature."""
    read_at: datetime | None
    state: Mapping[str, Any] | None
    """The confirmed state of the unit; ``None`` while it is offline."""


@dataclass
class Thermostat:
    phase: str | None = None
    since: datetime | None = None
    sent: dict[str, Any] = field(default_factory=dict)
    """The values the unit should have now."""
    reason: str | None = None
    """Why it is paused."""
    settled: set[str] = field(default_factory=set)
    """The fields of ``sent`` the unit has already confirmed."""
    tries: int = 0
    tried_at: datetime | None = None
    good_at: datetime | None = None
    stale: bool = False
    goal: float | None = None

    # --- the user --------------------------------------------------------------------

    def pause(self, reason: str, now: datetime) -> None:
        self.phase, self.since, self.reason = PAUSED, now, reason
        self._sending({})

    def resume(self) -> None:
        """The setting was saved: start again after a pause; new thresholds, new target."""
        self.goal = None
        if self.phase == PAUSED:
            self.phase = self.since = self.reason = None

    def disturbed_by(self, changes: Mapping[str, Any]) -> bool:
        """Whether a command of somebody else takes the unit over."""
        return self.phase != PAUSED and any(
            name in FIELDS and self.sent.get(name) != value for name, value in changes.items()
        )

    # --- the loop --------------------------------------------------------------------

    def step(self, sensor: RoomSensor, seen: Seen, limits: Limits) -> dict[str, Any] | None:
        """The changes to send now, or ``None``."""
        self._judge_reading(seen)
        if self.phase == PAUSED or seen.state is None:
            return None
        if self._changed_by_somebody(seen.state, seen.now):
            self.pause(MANUAL, seen.now)
            return None
        phase = self._wanted(sensor, seen)
        if phase is None:
            return None
        if phase != self.phase:
            self.phase, self.since, self.goal = phase, seen.now, None
        values: dict[str, Any] = {POWER: False}
        if phase == RUNNING:
            target = self._target(sensor, seen.state, limits)
            values = {POWER: True, MODE: sensor.mode, TARGET: target}
        if values != self.sent:
            self._sending(values)
        return self._to_send(seen.state, seen.now)

    def _judge_reading(self, seen: Seen) -> None:
        if self.good_at is None:
            self.good_at = seen.now  # just started: the first reading needs a moment
        frozen = seen.read_at is not None and seen.now - seen.read_at > FROZEN
        if seen.available and not frozen:
            self.good_at = seen.now
        self.stale = frozen or seen.now - self.good_at > STALE

    def _changed_by_somebody(self, state: Mapping[str, Any], now: datetime) -> bool:
        lost = {name for name in self.settled if state.get(name) != self.sent[name]}
        if lost and self.tried_at is not None and now - self.tried_at < SETTLE:
            self.settled -= lost
            return False
        return bool(lost)

    def _wanted(self, sensor: RoomSensor, seen: Seen) -> str | None:
        if self.phase == RUNNING and self.sent.get(MODE) != sensor.mode:
            # Heating was changed to cooling or back: the old mode ends at once.
            return RUNNING if seen.advice == sensor.mode and not self.stale else IDLE
        if self.stale or seen.advice is None:
            return self.phase
        phase = IDLE if seen.advice == WAIT else RUNNING
        if phase != self.phase and self.phase is not None and self._too_early(seen.now):
            return self.phase
        return phase

    def _too_early(self, now: datetime) -> bool:
        return self.since is not None and now - self.since < MIN_PHASE

    def _target(self, sensor: RoomSensor, state: Mapping[str, Any], limits: Limits) -> float | int:
        sign = 1 if sensor.mode == HEAT else -1
        if self.stale:
            self.goal = None
            return _on_grid(sensor.stop_at, -sign, limits)
        goal = sensor.stop_at + sign * MARGIN_C if self.goal is None else self.goal
        unit = state.get("current_temperature")
        if isinstance(unit, int | float) and (goal - unit) * sign <= NEAR_C:
            goal = unit + sign * AHEAD_C
        self.goal = goal
        return _on_grid(goal, sign, limits)

    def _sending(self, values: dict[str, Any]) -> None:
        self.settled = {
            name for name in self.settled if name in values and values[name] == self.sent.get(name)
        }
        self.sent, self.tries, self.tried_at = values, 0, None

    def _to_send(self, state: Mapping[str, Any], now: datetime) -> dict[str, Any] | None:
        self.settled |= {name for name, value in self.sent.items() if state.get(name) == value}
        missing = {name: value for name, value in self.sent.items() if name not in self.settled}
        if not missing or (self.tried_at is not None and now - self.tried_at < RETRY):
            return None
        if self.tries >= TRIES:
            self.pause(NO_ANSWER, now)
            return None
        self.tries += 1
        self.tried_at = now
        # Turning on names everything, so no setting held for the unit slips in; a unit
        # that is on gets no power again: the remote may have just turned it off.
        return dict(self.sent) if POWER in missing else missing

    # --- views and the file ------------------------------------------------------------

    def view(self, sensor: RoomSensor, advice: str | None, now: datetime) -> dict[str, Any]:
        due = {WAIT: IDLE, sensor.mode: RUNNING}.get(advice or "", self.phase)
        return {
            "phase": self.phase,
            "paused_by": self.reason,
            "sent_target": self.sent.get(TARGET),
            "stale": self.stale,
            "resting": self.phase in (RUNNING, IDLE) and due != self.phase and not self.stale,
            "long_run": self.phase == RUNNING
            and self.since is not None
            and now - self.since > LONG_RUN,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "since": self.since.isoformat() if self.since is not None else None,
            "sent": dict(self.sent),
            "settled": sorted(self.settled),
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Thermostat:
        phase = data["phase"]
        if phase not in PHASES:
            raise ValueError("unknown phase")
        sent = {name: value for name, value in data["sent"].items() if name in FIELDS}
        settled = {name for name in data["settled"] if name in sent}
        since = datetime.fromisoformat(data["since"])
        if since.tzinfo is None:
            raise ValueError("no time zone")
        return cls(phase, since, sent, data["reason"], settled)


def _on_grid(value: float, sign: int, limits: Limits) -> float | int:
    """The next value of the unit's grid up (``sign`` 1) or down, within its range."""
    step = limits.step if limits.step > 0 else 1.0
    steps = (value - limits.minimum) / step
    rounded = math.ceil(steps - 1e-6) if sign > 0 else math.floor(steps + 1e-6)
    result = min(limits.maximum, max(limits.minimum, limits.minimum + rounded * step))
    return int(result) if float(result).is_integer() else result


class ThermostatStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / THERMOSTAT_FILE

    def load(self) -> dict[str, Thermostat]:
        if not self.path.exists():
            return {}
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != FORMAT:
                raise ValueError("unknown format")
            return {
                str(device_id): Thermostat.from_dict(entry)
                for device_id, entry in document["devices"].items()
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            LOG.warning("thermostat file unusable, dropped error=%s", error)
            return {}

    def save(self, devices: Mapping[str, Mapping[str, Any]]) -> None:
        """``devices``: the ``to_dict`` of each thermostat that has a phase."""
        if not devices:
            self.path.unlink(missing_ok=True)
            return
        document = {"format": FORMAT, "devices": dict(sorted(devices.items()))}
        data = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        write_atomic(self.path, data)
