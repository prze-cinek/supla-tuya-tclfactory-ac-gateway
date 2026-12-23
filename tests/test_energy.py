"""Energy use per day from the measuring windows of a unit (``gateway.energy``)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from gateway.energy import ENERGY_FILE, KEEP_DAYS, EnergyStore, Measured
from gateway.profiles import EnergyMeter, ProfileLibrary

DEVICE = "test-ac-1"
METER = EnergyMeter("127", "128", "129", 2, False)
DAY = date(2026, 12, 23)
T0 = 1_800_000_000


def window(number: int, value: int, length: int = 120) -> dict[str, Any]:
    start = T0 + number * 120
    return {"1": True, "127": value, "128": start, "129": start + length}


def store(tmp_path: Path) -> EnergyStore:
    energy = EnergyStore(tmp_path)
    energy.load()
    return energy


def today(energy: EnergyStore, day: date = DAY) -> float:
    found = energy.summary(DEVICE, day)
    assert found is not None
    return float(found["today_kwh"])


def test_each_window_is_added_once_and_the_first_only_starts_the_count(tmp_path: Path) -> None:
    energy = store(tmp_path)
    assert energy.summary(DEVICE, DAY) is None
    assert energy.observe(DEVICE, METER, window(0, 5), DAY) is not None
    assert energy.summary(DEVICE, DAY) == {
        "since": "2026-12-23",
        "today_kwh": 0.0,
        "yesterday_kwh": None,
        "last_30_days_kwh": 0.0,
    }
    assert energy.observe(DEVICE, METER, window(0, 5), DAY) is None
    for number, value in ((1, 2), (2, 0), (3, 3)):
        assert energy.observe(DEVICE, METER, window(number, value), DAY) is not None
        assert energy.observe(DEVICE, METER, window(number, value), DAY) is None  # every poll
    assert energy.observe(DEVICE, METER, window(2, 9), DAY) is None  # an older one again
    assert today(energy) == pytest.approx(0.05)


def test_a_window_that_grows_adds_only_the_difference(tmp_path: Path) -> None:
    energy = store(tmp_path)
    energy.observe(DEVICE, METER, window(0, 1), DAY)
    energy.observe(DEVICE, METER, window(1, 2), DAY)
    energy.observe(DEVICE, METER, window(1, 5, length=240), DAY)
    assert today(energy) == pytest.approx(0.05)
    energy.observe(DEVICE, METER, window(1, 4, length=360), DAY)  # never takes back
    assert today(energy) == pytest.approx(0.05)


def test_the_mean_power_of_a_window(tmp_path: Path) -> None:
    energy = store(tmp_path)
    assert energy.observe(DEVICE, METER, window(0, 4), DAY) == Measured(120, None)
    measured = energy.observe(DEVICE, METER, window(1, 2), DAY)
    assert measured == Measured(120, 20) and measured.watts == 600
    grown = energy.observe(DEVICE, METER, window(1, 5, length=240), DAY)
    assert grown == Measured(120, 30) and grown.watts == 900
    assert Measured(120, None).watts is None


def test_a_restarted_clock_and_impossible_values(tmp_path: Path) -> None:
    energy = store(tmp_path)
    energy.observe(DEVICE, METER, window(0, 1), DAY)
    reset = {"127": 3, "128": 1000, "129": 1120}  # after a power cut
    assert energy.observe(DEVICE, METER, reset, DAY) is not None
    assert energy.observe(DEVICE, METER, window(5, 2), DAY) is not None  # the right time again
    assert today(energy) == pytest.approx(0.05)
    assert energy.observe(DEVICE, METER, window(6, 100), DAY) is not None  # 1 kWh in 2 minutes
    assert today(energy) == pytest.approx(0.05)
    for bad in (
        {"1": True},
        {**window(9, 1), "127": True},
        {**window(9, 1), "127": -1},
        {**window(9, 1), "128": "x"},
        {**window(9, 1), "128": 0},
        {**window(9, 1), "129": T0},
    ):
        assert energy.observe(DEVICE, METER, bad, DAY) is None


def test_days_and_the_sum_of_30_days(tmp_path: Path) -> None:
    energy = store(tmp_path)
    first = DAY - timedelta(days=KEEP_DAYS + 5)
    energy.observe(DEVICE, METER, window(0, 1), first)
    days = [first, DAY - timedelta(days=30), DAY - timedelta(days=29), DAY - timedelta(days=1), DAY]
    for number, day in enumerate(days, start=1):
        energy.observe(DEVICE, METER, window(number, number), day)
    assert energy.summary(DEVICE, DAY) == {
        "since": first.isoformat(),
        "today_kwh": 0.05,
        "yesterday_kwh": 0.04,
        "last_30_days_kwh": pytest.approx(0.12),
    }
    assert energy.summary(DEVICE, DAY + timedelta(days=1))["today_kwh"] == 0.0  # type: ignore[index]
    assert first.isoformat() not in json.loads(energy.dump())["devices"][DEVICE]["days_wh"]


def test_the_sums_survive_a_restart_and_a_bad_file_is_moved_aside(tmp_path: Path) -> None:
    energy = store(tmp_path)
    energy.observe(DEVICE, METER, window(0, 1), DAY)
    energy.observe(DEVICE, METER, window(1, 2), DAY)
    energy.write(energy.dump())
    assert (tmp_path / ENERGY_FILE).stat().st_mode & 0o777 == 0o600
    again = store(tmp_path)
    assert again.observe(DEVICE, METER, window(1, 2), DAY) is None
    again.observe(DEVICE, METER, window(2, 1), DAY)
    assert today(again) == pytest.approx(0.03)
    assert again.forget(DEVICE) is True and again.forget(DEVICE) is False
    good = json.loads(energy.dump())
    entry = good["devices"][DEVICE]
    for bad in (
        "{no",
        json.dumps({"format": 9, "devices": {}}),
        json.dumps({"format": 1, "devices": {DEVICE: []}}),
        json.dumps({"format": 1, "devices": {DEVICE: {**entry, "window": [1, 2]}}}),
        json.dumps({"format": 1, "devices": {DEVICE: {**entry, "days_wh": {"x": 1}}}}),
    ):
        (tmp_path / ENERGY_FILE).write_text(bad, encoding="utf-8")
        broken = store(tmp_path)
        assert broken.problem is not None and broken.summary(DEVICE, DAY) is None
        assert not (tmp_path / ENERGY_FILE).exists()


def test_only_teta_has_a_meter() -> None:
    library = ProfileLibrary()
    assert library.get("AC-like-Teta").energy == METER
    assert library.get("AC-like-Fresh").energy is None
    assert library.get("test-sim-ac").energy is None
