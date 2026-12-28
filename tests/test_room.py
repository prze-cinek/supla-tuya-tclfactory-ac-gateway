"""The room thermometer: checked settings, the advice with hysteresis, no control."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from gateway.room import (
    COOL,
    HEAT,
    WAIT,
    RoomBook,
    RoomSensor,
    RoomSensorError,
    decide,
    sensor_from,
)

SENSOR = RoomSensor(1234, "server", "heat", 19.0, 22.0)
SETTING = {"channel_id": 1234, "via": "server", "mode": "heat", "start_at": 19, "stop_at": 22}
NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


def reading(temperature: float | None, access: str = "authorized", age_s: int = 30) -> Any:
    known = temperature is not None
    return {"access": access, "temperature": temperature, "age_s": age_s if known else None}


def test_a_setting_is_checked_field_by_field() -> None:
    assert sensor_from(SETTING) == SENSOR
    assert sensor_from(SENSOR.to_dict()) == SENSOR
    for change, field in (
        ({"channel_id": 0}, "channel_id"),
        ({"channel_id": True}, "channel_id"),
        ({"channel_id": None}, "channel_id"),
        ({"channel_id": 2**31}, "channel_id"),
        ({"via": "mqtt"}, "via"),
        ({"mode": "auto"}, "mode"),
        ({"mode": "cool"}, "stop_at"),
        ({"start_at": 4.5}, "start_at"),
        ({"mode": "heat", "start_at": 19.3}, "start_at"),
        ({"start_at": "19"}, "start_at"),
        ({"start_at": float("nan")}, "start_at"),
        ({"stop_at": 35.5}, "stop_at"),
        ({"stop_at": 19}, "stop_at"),
        ({"stop_at": False}, "stop_at"),
    ):
        with pytest.raises(RoomSensorError) as caught:
            sensor_from({**SETTING, **change})
        assert caught.value.field == field, change
    assert sensor_from({**SETTING, "stop_at": 19.5}).stop_at == 19.5


def test_the_advice_has_hysteresis() -> None:
    assert decide(SENSOR, 18.9, None) == HEAT
    assert decide(SENSOR, 19.0, None) is None
    assert decide(SENSOR, 21.9, HEAT) == HEAT
    assert decide(SENSOR, 22.0, HEAT) == WAIT
    assert decide(SENSOR, 19.0, WAIT) == WAIT


def test_cooling_is_the_mirror_image() -> None:
    cool = sensor_from({**SETTING, "mode": "cool", "start_at": 26, "stop_at": 24})
    assert decide(cool, 26.0, None) is None
    assert decide(cool, 26.1, None) == COOL
    assert decide(cool, 24.1, COOL) == COOL
    assert decide(cool, 24.0, COOL) == WAIT
    assert decide(cool, 26.0, WAIT) == WAIT


def test_another_mode_starts_without_the_old_advice() -> None:
    book = RoomBook()
    book.report("test-ac-1", SENSOR, reading(18.0), NOW)
    cool = RoomSensor(1234, "server", "cool", 19.0, 17.0)
    assert not book.review("test-ac-1", cool)
    assert book.view("test-ac-1", cool)["advice"] is None


def test_the_book_tells_only_about_changes_of_the_advice() -> None:
    book = RoomBook()
    assert book.view("test-ac-1", SENSOR) == {
        **SENSOR.to_dict(),
        "access": "waiting",
        "temperature": None,
        "at": None,
        "advice": None,
    }
    assert not book.review("test-ac-1", SENSOR)
    assert not book.report("test-ac-1", SENSOR, reading(None, "pending_approval"), NOW)
    assert book.view("test-ac-1", SENSOR)["access"] == "pending_approval"
    changes = [
        book.report("test-ac-1", SENSOR, reading(value), NOW)
        for value in (20.0, 18.5, 20.0, 22.5, 20.0, 18.9)
    ]
    assert changes == [False, True, False, True, False, True]
    view = book.view("test-ac-1", SENSOR)
    assert (view["advice"], view["temperature"]) == (HEAT, 18.9)
    assert view["at"] == "2026-01-10T11:59:30+00:00"
    # New thresholds are used for the reading that is already here.
    assert book.review("test-ac-1", RoomSensor(1234, "server", "heat", 15.0, 18.0))
    assert book.view("test-ac-1", SENSOR)["advice"] == WAIT
    book.forget("test-ac-1")
    assert book.view("test-ac-1", SENSOR)["access"] == "waiting"


@pytest.mark.parametrize("value", [-0.5, 45.5, 85.0, None])
def test_an_impossible_or_missing_reading_gives_no_advice(value: float | None) -> None:
    book = RoomBook()
    book.report("test-ac-1", SENSOR, reading(18.0), NOW)
    assert not book.report("test-ac-1", SENSOR, reading(value), NOW)
    assert book.view("test-ac-1", SENSOR)["advice"] is None
    # The last advice is still known when a good reading comes between the thresholds.
    assert not book.report("test-ac-1", SENSOR, reading(20.0), NOW)
    assert book.view("test-ac-1", SENSOR)["advice"] == HEAT
