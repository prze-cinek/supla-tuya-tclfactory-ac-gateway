"""gateway/history.py: a failed flush rolls back, and a prune of an empty store over its size.

A failed transaction leaves no half-written device or sample behind, keeps
nothing of the failed batch in memory and lets the next flush work again.
Every device id is a test value.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from gateway.history import HistorySettings, HistoryStore, JournalEvent, sample_from_state

DEVICE = "test-ac-1"
OTHER = "test-ac-2"
START = 1_797_500_000 // 3600 * 3600
STATE = {"current_temperature": 21.5, "target_temperature": 22, "power": True, "mode": "heat"}


def _open(tmp_path: Path, **settings: int) -> HistoryStore:
    store = HistoryStore(tmp_path / "history.sqlite3", HistorySettings(**settings))
    store.open()
    return store


def _device_names(store: HistoryStore) -> set[str]:
    assert store._db is not None
    return {row[0] for row in store._db.execute("SELECT name FROM devices")}


def test_flush_writes_samples_and_events(tmp_path: Path) -> None:
    store = _open(tmp_path)
    store.add(sample_from_state(DEVICE, START, STATE))
    store.add_event(JournalEvent(DEVICE, START * 1000, "state", {"power": True}))
    assert store.flush() == 2
    assert store.flush() == 0  # nothing kept any more
    assert _device_names(store) == {DEVICE}
    store.close()


def test_a_failed_flush_rolls_back_and_the_next_one_works(tmp_path: Path) -> None:
    store = _open(tmp_path)
    store.add(sample_from_state(DEVICE, START, STATE))
    store.flush()
    assert store._db is not None
    store._db.execute("ALTER TABLE events RENAME TO events_moved")  # INSERT INTO events fails
    store.add(sample_from_state(OTHER, START, STATE))
    store.add_event(JournalEvent(OTHER, START * 1000, "state", {"power": True}))
    with pytest.raises(sqlite3.OperationalError):
        store.flush()
    assert not store._db.in_transaction
    assert _device_names(store) == {DEVICE}  # the new device row was rolled back
    assert store._ids == {}  # cached ids dropped, read again on the next write
    count = store._db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
    assert count == 1
    assert store.flush() == 0  # the failed batch is not kept

    store._db.execute("ALTER TABLE events_moved RENAME TO events")
    store.add(sample_from_state(OTHER, START + 60, STATE))
    assert store.flush() == 1
    assert _device_names(store) == {DEVICE, OTHER}
    store.close()


def test_flush_of_a_closed_store_writes_nothing(tmp_path: Path) -> None:
    store = _open(tmp_path)
    store.close()
    store.add(sample_from_state(DEVICE, START, STATE))
    assert store.flush() == 0


def test_prune_of_an_empty_store_over_its_size_stops(tmp_path: Path) -> None:
    store = _open(tmp_path, days=1, max_bytes=1)  # every file is over one byte
    assert store.size_bytes() > 1
    assert store.prune(START) == 0  # no samples to drop: the loop ends
    store.close()


def test_prune_over_the_size_drops_the_oldest_day_first(tmp_path: Path) -> None:
    store = _open(tmp_path, days=365, max_bytes=1)
    for day in range(3):
        store.add(sample_from_state(DEVICE, START + day * 86400, STATE))
    store.flush()
    removed = store.prune(START + 3 * 86400)
    assert removed == 3  # still over one byte after every day, until nothing is left
    assert store.query(DEVICE, START, START + 3 * 86400)["points"] == []
    store.close()
