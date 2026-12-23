"""gateway/history.py: the SQLite history of temperature, humidity, power and mode."""

from __future__ import annotations

import itertools
import math
from pathlib import Path

import pytest

import gateway.history as history
from gateway.history import (
    EnergySample,
    HistorySettings,
    HistoryStore,
    sample_from_state,
    step_for,
)

DEVICE = "test-ac-1"
START = 1_797_500_000 // 3600 * 3600  # a round hour
STATE = {"current_temperature": 21.5, "target_temperature": 22, "power": True, "mode": "heat"}


def open_store(tmp_path: Path, **settings: int) -> HistoryStore:
    store = HistoryStore(tmp_path / "history.sqlite3", HistorySettings(**settings))
    store.open()
    return store


def fill(store: HistoryStore, minutes: int, start: int = START, **changes: object) -> None:
    for minute in range(minutes):
        store.add(sample_from_state(DEVICE, start + minute * 60, {**STATE, **changes}))
    store.flush()


# --- settings and samples -------------------------------------------------------------


def test_settings_default_to_90_days_and_100_mb() -> None:
    settings, problems = HistorySettings.from_environment({})
    assert settings == HistorySettings(90, 100 * 1024 * 1024) and settings.enabled
    assert problems == []
    off, _ = HistorySettings.from_environment({"GATEWAY_HISTORY_DAYS": "0"})
    assert not off.enabled
    custom, _ = HistorySettings.from_environment(
        {"GATEWAY_HISTORY_DAYS": " 30 ", "GATEWAY_HISTORY_MAX_MB": "5"}
    )
    assert custom == HistorySettings(30, 5 * 1024 * 1024)


@pytest.mark.parametrize("value", ["abc", "-1", "400", "1.5"])
def test_a_wrong_setting_keeps_the_default_and_is_a_problem(value: str) -> None:
    settings, problems = HistorySettings.from_environment({"GATEWAY_HISTORY_DAYS": value})
    assert settings.days == 90
    assert problems == ["GATEWAY_HISTORY_DAYS must be a whole number 0-365; using 90"]


def test_a_sample_takes_only_reported_values() -> None:
    nested = sample_from_state(DEVICE, 60, {**STATE, "features": {"humidity_current": 45}})
    assert (nested.current, nested.target, nested.humidity) == (21.5, 22.0, 45.0)
    assert (nested.power, nested.mode) == (True, "heat")
    flat = sample_from_state(DEVICE, 60, {"features.humidity_current": 50})
    assert flat.humidity == 50.0 and flat.current is None
    odd = sample_from_state(
        DEVICE, 60, {"current_temperature": math.nan, "target_temperature": True, "power": 1}
    )
    assert odd.is_empty()


def test_the_bucket_grows_with_the_window() -> None:
    assert step_for(3600) == 60
    assert step_for(86400) == 300
    assert step_for(7 * 86400) == 3600
    assert step_for(90 * 86400) == 43200
    assert step_for(10 * 365 * 86400) == 86400


# --- writing and reading --------------------------------------------------------------


def test_samples_are_written_once_flushed_and_averaged_per_bucket(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    store.add(sample_from_state(DEVICE, START, STATE))
    assert store.query(DEVICE, START - 60, START + 60)["points"] == []  # only in memory
    assert store.flush() == 1
    assert store.flush() == 0
    fill(store, 10, START + 60, current_temperature=22.5)
    result = store.query(DEVICE, START, START + 3600)
    assert result["step_s"] == 60 and result["first"] == START
    assert result["points"][0] == [START, 21.5, 21.5, 21.5, 22.0, None]
    day = store.query(DEVICE, START, START + 86400)
    assert day["step_s"] == 300
    assert day["points"][0] == [START, 22.3, 21.5, 22.5, 22.0, None]
    assert store.query("other", START, START + 60)["points"] == []
    store.close()
    reopened = open_store(tmp_path)
    assert len(reopened.query(DEVICE, START, START + 3600)["points"]) == 11


def test_periods_follow_power_and_mode_and_stop_at_gaps(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    fill(store, 30)  # heat 0-29 min
    fill(store, 30, START + 30 * 60, mode="cool")  # cool 30-59 min
    fill(store, 20, START + 60 * 60, power=False)  # off 60-79 min
    fill(store, 10, START + 120 * 60)  # on again after a 40 min gap
    periods = store.query(DEVICE, START, START + 3 * 3600)["periods"]
    assert periods == [
        [START, START + 30 * 60, "heat"],
        [START + 30 * 60, START + 60 * 60, "cool"],
        [START + 120 * 60, START + 129 * 60, "heat"],
    ]
    fill(store, 10, START + 140 * 60)  # 11 min after the last sample: a gap
    periods = store.query(DEVICE, START + 7200, START + 3 * 3600)["periods"]
    assert periods == [
        [START + 7200, START + 129 * 60, "heat"],
        [START + 140 * 60, START + 149 * 60, "heat"],
    ]


def test_the_export_reads_all_samples_in_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "EXPORT_BATCH", 7)
    store = open_store(tmp_path)
    fill(store, 20, features={"humidity_current": 44})
    rows = list(store.export_rows(DEVICE, START + 60, START + 15 * 60))
    assert [row[0] for row in rows] == [START + minute * 60 for minute in range(1, 16)]
    assert rows[0] == (START + 60, 21.5, 22.0, 44.0, True, "heat")
    assert list(store.export_rows("other", START, START + 3600)) == []


# --- limits ---------------------------------------------------------------------------


def test_old_samples_go_after_the_retention(tmp_path: Path) -> None:
    store = open_store(tmp_path, days=2)
    fill(store, 5)
    fill(store, 5, START + 3 * 86400)
    assert store.prune(START + 3 * 86400) == 5
    assert store.query(DEVICE, START, START + 4 * 86400)["first"] == START + 3 * 86400
    assert store.prune(START + 3 * 86400) == 0


def test_over_the_size_the_oldest_days_go_first(tmp_path: Path) -> None:
    store = open_store(tmp_path, max_bytes=10**9)
    for day in range(3):
        fill(store, 1440, START + day * 86400)
    full = store.size_bytes()
    store.settings = HistorySettings(days=90, max_bytes=full // 2)
    store.prune(START + 3 * 86400)
    assert store.size_bytes() <= full // 2
    first = store.query(DEVICE, START, START + 3 * 86400)["first"]
    assert first is not None and first >= START + 86400
    # The newest day is kept.
    assert store.query(DEVICE, START + 2 * 86400, START + 3 * 86400)["points"]


def test_a_removed_device_loses_its_history(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    fill(store, 3)
    store.add(sample_from_state(DEVICE, START + 600, STATE))
    store.forget(DEVICE)
    store.forget(DEVICE)  # twice is fine
    assert store.flush() == 0
    assert store.query(DEVICE, START, START + 3600)["first"] is None
    fill(store, 1)  # the same id later starts a new history
    assert store.query(DEVICE, START, START + 3600)["first"] == START


def test_a_broken_file_is_moved_aside_and_a_new_one_started(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite3"
    path.write_bytes(b"this is not a database" * 100)
    store = HistoryStore(path, HistorySettings())
    store.open()
    assert store.problem is not None and "moved aside" in store.problem
    assert (tmp_path / "history.sqlite3.broken").read_bytes().startswith(b"this is not")
    fill(store, 2)
    assert len(store.query(DEVICE, START, START + 600)["points"]) == 2
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_a_closed_store_refuses_to_read(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    store.close()
    store.close()
    with pytest.raises(RuntimeError, match="not open"):
        store.query(DEVICE, START, START + 60)
    assert store.flush() == 0  # nothing kept, nothing written


# --- energy ---------------------------------------------------------------------------


def fill_energy(store: HistoryStore, windows: int, wh: int = 20, start: int = START) -> None:
    for number in range(windows):
        store.add_energy(EnergySample(DEVICE, start + number * 120, 120, wh))
    store.flush()


def test_energy_has_mean_power_and_use_per_hour(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    assert store.query(DEVICE, START, START + 7200)["energy"] is None  # unknown device
    fill(store, 1)
    assert store.query(DEVICE, START, START + 7200)["energy"] is None  # no meter
    fill_energy(store, 45)  # an hour and a half at 600 W
    energy = store.query(DEVICE, START, START + 7200)["energy"]
    assert energy["step_s"] == 600
    assert energy["power"] == [[START + n * 600, 600, 100] for n in range(9)]
    assert energy["bars"] == [[START, START + 3600, 600], [START + 3600, START + 7200, 300]]
    # The first bar is whole, although the window starts inside it.
    inside = store.query(DEVICE, START + 1800, START + 7200)["energy"]
    assert inside["bars"][0] == [START, START + 3600, 600]


def test_energy_is_per_local_day_in_a_long_window(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    fill_energy(store, 3 * 720, wh=10)  # three days from START
    energy = store.query(DEVICE, START - 86400, START + 4 * 86400)["energy"]
    bars = energy["bars"]
    assert sum(bar[2] for bar in bars) == 3 * 720 * 10
    assert 3 <= len(bars) <= 4 and all(82800 <= end - start <= 90000 for start, end, _ in bars)
    assert all(a[1] == b[0] for a, b in itertools.pairwise(bars))
    assert {watts for _, watts, _ in energy["power"]} == {300}


def test_energy_is_exported_and_goes_with_age_and_the_device(tmp_path: Path) -> None:
    store = open_store(tmp_path, days=1)
    fill_energy(store, 2)
    assert store.energy_batch(DEVICE, START - 1, START + 500) == [
        (START, 120, 20),
        (START + 120, 120, 20),
    ]
    assert store.energy_batch(DEVICE, START, START + 500) == [(START + 120, 120, 20)]
    store.prune(START + 60 + 86400)
    assert store.energy_batch(DEVICE, 0, START + 500) == [(START + 120, 120, 20)]
    store.add_energy(EnergySample(DEVICE, START + 240, 120, 20))  # not written yet
    store.forget(DEVICE)
    store.flush()
    assert store.energy_batch(DEVICE, 0, START + 500) == []
