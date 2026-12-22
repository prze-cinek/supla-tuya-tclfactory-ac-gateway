"""gateway/history.py: a failed flush rolls back, and a prune of an empty store over its size.

A failed transaction leaves no half-written device or sample behind and lets
the next flush work again. Its batch is kept only when the volume failed (a
full disk), never for an error in the data itself.
Every device id is a test value.
"""

from __future__ import annotations

import sqlite3
import threading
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


def _full_disk(store: HistoryStore, full: bool) -> None:
    """``max_page_count`` gives the very error of a full disk (SQLITE_FULL)."""
    assert store._db is not None
    pages = store._db.execute("PRAGMA page_count").fetchone()[0]
    store._db.execute(f"PRAGMA max_page_count = {pages if full else 1_000_000}")


def test_samples_wait_while_the_disk_is_full(tmp_path: Path) -> None:
    store = _open(tmp_path)
    store.add(sample_from_state(DEVICE, START, STATE))
    store.flush()
    _full_disk(store, True)
    for minute in range(1, 2001):
        store.add(sample_from_state(DEVICE, START + minute * 60, STATE))
    store.add_event(JournalEvent(DEVICE, START * 1000, "state", {"power": True}))
    with pytest.raises(sqlite3.OperationalError, match="full"):
        store.flush()
    _full_disk(store, False)
    store.add(sample_from_state(DEVICE, START + 2001 * 60, STATE))
    assert store.flush() == 2002
    assert store.query(DEVICE, START, START + 2001 * 60)["first"] == START
    store.close()
    assert not (tmp_path / "history.sqlite3.broken").exists()


def test_what_waits_in_memory_has_a_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("gateway.history.SAMPLES_PENDING_MAX", 3)
    store = _open(tmp_path)
    for minute in range(5):
        store.add(sample_from_state(DEVICE, START + minute * 60, STATE))
    assert [item.ts for item in store._pending] == [START + 120, START + 180, START + 240]
    store.close()


@pytest.mark.parametrize("code", [sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR])
def test_a_volume_failure_at_the_start_keeps_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    store = _open(tmp_path)
    store.add(sample_from_state(DEVICE, START, STATE))
    store.close()

    def failing(self: HistoryStore) -> sqlite3.Connection:
        error = sqlite3.OperationalError("database or disk is full")
        error.sqlite_errorcode = code
        raise error

    again = HistoryStore(tmp_path / "history.sqlite3", HistorySettings())
    with monkeypatch.context() as patch:
        patch.setattr(HistoryStore, "_connect", failing)
        with pytest.raises(sqlite3.OperationalError):
            again.open()
    assert not (tmp_path / "history.sqlite3.broken").exists()
    again.open()
    assert again.query(DEVICE, START, START + 60)["first"] == START
    again.close()


def test_damage_inside_the_file_is_found_and_moved_aside(tmp_path: Path) -> None:
    store = _open(tmp_path)
    for minute in range(5000):
        store.add(sample_from_state(DEVICE, START + minute * 60, STATE))
    store.close()
    path = tmp_path / "history.sqlite3"
    data = bytearray(path.read_bytes())
    middle = len(data) // 2 // 4096 * 4096
    data[middle + 7] = 9  # a wrong count of free bytes: only quick_check reports it
    path.write_bytes(bytes(data))
    again = HistoryStore(path, HistorySettings())
    again.open()
    assert again.problem is not None and "moved aside" in again.problem
    assert (tmp_path / "history.sqlite3.broken").exists()
    again.close()


def test_adding_a_sample_never_waits_for_the_database(tmp_path: Path) -> None:
    store = _open(tmp_path)
    with store._lock:  # a long query or write in another thread
        worker = threading.Thread(
            target=store.add, args=(sample_from_state(DEVICE, START, STATE),), daemon=True
        )
        worker.start()
        worker.join(2)
        assert not worker.is_alive()
    assert store.flush() == 1
    store.close()


def test_a_clock_in_the_future_deletes_at_most_one_day_per_run(tmp_path: Path) -> None:
    store = _open(tmp_path, days=90)
    for day in range(5):
        store.add(sample_from_state(DEVICE, START + day * 86400, STATE))
        store.add_event(JournalEvent(DEVICE, (START + day * 86400) * 1000, "state", {}))
    store.flush()
    future = START + 10 * 365 * 86400
    assert store.prune(future) == 2  # one sample and one event
    assert store.query(DEVICE, START, START + 5 * 86400)["first"] == START + 86400
    for _ in range(4):
        store.prune(future)
    assert store.query(DEVICE, START, START + 5 * 86400)["first"] is None
    store.close()
