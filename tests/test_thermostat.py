"""The thermostat of a room: when it starts, stops, waits, gives way and gives up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from gateway.room import RoomSensor, decide
from gateway.thermostat import (
    IDLE,
    MANUAL,
    NO_ANSWER,
    PAUSED,
    RUNNING,
    THERMOSTAT_FILE,
    Limits,
    Seen,
    Thermostat,
    ThermostatStore,
)

HEATING = RoomSensor(1234, "server", "heat", 19.0, 22.0, True)
COOLING = RoomSensor(1234, "server", "cool", 26.0, 24.0, True)
START = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


class Room:
    """A unit that does what it is told and a thermometer."""

    def __init__(self, sensor: RoomSensor = HEATING, thermostat: Thermostat | None = None) -> None:
        self.sensor = sensor
        self.thermostat = thermostat or Thermostat()
        self.now = START
        self.advice: str | None = None
        self.unit: dict[str, Any] = {
            "power": False,
            "mode": "cool",
            "target_temperature": 23,
            "current_temperature": 20,
        }
        self.online = True
        self.obeys = True
        self.read_at: datetime | None = START
        self.sent: list[dict[str, Any]] = []

    def step(self, room: float | None, minutes: float = 0) -> dict[str, Any] | None:
        self.now += timedelta(minutes=minutes)
        if room is not None:
            self.advice = decide(self.sensor, room, self.advice)
            self.read_at = self.now
        seen = Seen(
            self.now,
            self.advice,
            room is not None,
            self.read_at,
            self.unit if self.online else None,
        )
        changes = self.thermostat.step(self.sensor, seen, Limits())
        if changes is not None:
            self.sent.append(changes)
            if self.obeys:
                self.unit.update(changes)
        return changes

    def view(self) -> dict[str, Any]:
        return self.thermostat.view(self.sensor, self.advice, self.now)


def test_heating_runs_from_the_lower_threshold_to_the_upper_one() -> None:
    room = Room()
    assert room.step(20.0) is None  # between the thresholds: the unit is left as it is
    assert room.thermostat.phase is None
    on = {"power": True, "mode": "heat", "target_temperature": 26}
    assert room.step(18.9, 1) == on
    assert room.step(20.0, 11) is None
    assert room.step(21.9, 30) is None
    assert room.step(22.0, 1) == {"power": False}
    assert room.step(19.0, 60) is None
    assert room.step(18.5, 1) == on
    assert room.view()["sent_target"] == 26


def test_cooling_is_the_mirror_image() -> None:
    room = Room(COOLING)
    room.unit["current_temperature"] = 27
    assert room.step(26.5) == {"power": True, "mode": "cool", "target_temperature": 20}
    assert room.step(25.0, 20) is None
    assert room.step(24.0, 1) == {"power": False}


def test_each_phase_lasts_ten_minutes() -> None:
    room = Room()
    room.step(18.0)
    assert room.step(22.5, 5) is None
    assert room.view()["resting"] is True
    assert room.step(22.5, 5) == {"power": False}
    assert room.view()["resting"] is False
    assert room.step(18.0, 9) is None
    assert room.step(18.0, 1) is not None


def test_a_warm_ceiling_moves_the_target_on_and_not_back() -> None:
    room = Room()
    room.step(18.0)
    room.unit["current_temperature"] = 25
    assert room.step(19.0, 5) == {"target_temperature": 27}
    room.unit["current_temperature"] = 22
    assert room.step(19.0, 5) is None
    room.unit["current_temperature"] = 40
    assert room.step(19.0, 5) == {"target_temperature": 31}  # the unit's limit


@pytest.mark.parametrize("change", [{"power": False}, {"mode": "cool"}, {"target_temperature": 21}])
def test_a_change_with_the_remote_pauses_until_the_user_resumes(change: dict[str, Any]) -> None:
    room = Room()
    room.step(18.0)
    room.step(18.0, 1)
    room.unit.update(change)
    assert room.step(18.0, 1) is None
    assert (room.thermostat.phase, room.thermostat.reason) == (PAUSED, MANUAL)
    assert room.step(15.0, 60) is None
    room.thermostat.resume()
    assert room.step(18.0, 1) is not None
    assert room.thermostat.phase == RUNNING


def test_turning_the_waiting_unit_on_pauses_too() -> None:
    room = Room()
    assert room.step(23.0) is None  # it is off already
    assert room.thermostat.phase == IDLE
    room.unit["power"] = True
    room.step(23.0, 1)
    assert room.thermostat.phase == PAUSED


def test_a_value_the_unit_remembers_for_a_mode_is_corrected() -> None:
    room = Room()
    room.step(18.0)
    room.step(18.0, 0.1)
    room.unit["target_temperature"] = 24
    assert room.step(18.0, 0.1) is None
    assert room.step(18.0, 1) == {"target_temperature": 26}
    assert room.thermostat.phase == RUNNING


def test_other_commands_disturb_only_with_another_value() -> None:
    room = Room()
    room.step(18.0)
    assert not room.thermostat.disturbed_by({"fan_speed": "low"})
    assert not room.thermostat.disturbed_by({"power": True, "target_temperature": 26})
    assert room.thermostat.disturbed_by({"target_temperature": 21})
    room.thermostat.pause(MANUAL, room.now)
    assert not room.thermostat.disturbed_by({"power": False})


def test_a_unit_that_does_not_answer_is_asked_three_times() -> None:
    room = Room()
    room.obeys = False
    for _ in range(6):
        room.step(18.0, 1)
    assert len(room.sent) == 3
    assert (room.thermostat.phase, room.thermostat.reason) == (PAUSED, NO_ANSWER)


def test_an_offline_unit_gets_nothing_and_is_not_counted() -> None:
    room = Room()
    room.online = False
    for _ in range(10):
        assert room.step(18.0, 1) is None
    room.online = True
    assert room.step(18.0, 1) is not None


def test_without_readings_nothing_starts_and_the_unit_ends_the_heating() -> None:
    room = Room()
    room.step(18.0)
    assert room.step(None, 14) is None
    assert room.step(None, 2) == {"target_temperature": 22}
    assert room.view()["stale"] is True
    assert room.step(None, 60) is None
    assert room.step(20.0, 1) == {"target_temperature": 26}
    assert room.step(22.0, 1) == {"power": False}
    assert room.step(18.0, 5) is None  # too early, then the thermometer is gone
    assert room.step(None, 20) is None
    assert room.thermostat.phase == IDLE


def test_a_reading_that_never_changes_is_not_believed_after_an_hour() -> None:
    room = Room()
    room.step(18.0)
    room.now += timedelta(minutes=61)
    seen = Seen(room.now, room.advice, True, room.read_at, room.unit)
    assert room.thermostat.step(HEATING, seen, Limits()) == {"target_temperature": 22}


def test_a_long_run_is_told() -> None:
    room = Room()
    room.step(18.0)
    room.step(18.5, 179)
    assert room.view()["long_run"] is False
    room.step(18.5, 2)
    assert room.view()["long_run"] is True


def test_another_mode_ends_the_old_one_at_once() -> None:
    room = Room()
    room.step(18.0)
    room.step(18.0, 1)
    room.sensor, room.advice = COOLING, None
    room.thermostat.resume()
    assert room.step(25.0, 1) == {"power": False}


def test_a_target_stays_in_the_range_of_the_unit() -> None:
    room = Room(RoomSensor(1234, "server", "heat", 6.0, 8.0, True))
    room.unit["current_temperature"] = 5
    changes = room.step(5.0)
    assert changes is not None
    assert changes["target_temperature"] == 16


def test_the_phase_outlives_a_restart_and_a_broken_file_is_dropped(tmp_path: Path) -> None:
    store = ThermostatStore(tmp_path)
    assert store.load() == {}
    room = Room()
    room.step(18.0)
    room.step(18.0, 1)
    store.save({"test-ac-1": room.thermostat.to_dict()})
    loaded = store.load()["test-ac-1"]
    assert (loaded.phase, loaded.since, loaded.sent) == (RUNNING, START, room.thermostat.sent)
    again = Room(thermostat=loaded)
    again.unit = {**room.unit, "power": False}  # turned off while the gateway was down
    assert again.step(20.0, 5) is None
    assert again.thermostat.phase == PAUSED
    for text in ("{", "[]", '{"format": 1, "devices": {"test-ac-1": {"phase": "x"}}}'):
        (tmp_path / THERMOSTAT_FILE).write_text(text, encoding="utf-8")
        assert store.load() == {}
    store.save({})
    assert not (tmp_path / THERMOSTAT_FILE).exists()
