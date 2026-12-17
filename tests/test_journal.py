"""The device journal (gateway/journal.py, the events of gateway/history.py) and call stats."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import gateway.history as history
from gateway.history import HistorySettings, HistoryStore, JournalEvent, availability
from gateway.journal import JournalRecorder
from gateway.state.model import (
    ChangeSource,
    Command,
    CommandSource,
    CommandStatus,
    ConnectionEvent,
    ConnectionState,
    DeviceRemovedEvent,
    ErrorKind,
    RawDpsEvent,
    SnapshotEvent,
    StateUpdateEvent,
)
from gateway.state.supervisor import CALL_SAMPLES, CallStats

DEVICE = "test-ac-1"
OTHER = "test-ac-2"
NOW_MS = 1_797_500_000_000


def open_store(tmp_path: Path) -> HistoryStore:
    store = HistoryStore(tmp_path / "history.sqlite3", HistorySettings())
    store.open()
    return store


class Clock:
    def __init__(self) -> None:
        self.ms = NOW_MS

    def __call__(self) -> int:
        self.ms += 1
        return self.ms


def recorder(store: HistoryStore) -> JournalRecorder:
    return JournalRecorder(store, Clock())


def state_event(
    state: dict[str, object], source: ChangeSource = ChangeSource.SUPLA
) -> StateUpdateEvent:
    return StateUpdateEvent(DEVICE, state, ConnectionState.ONLINE, 1, source)


def command(status: CommandStatus, **extra: str) -> Command:
    return Command(
        "c-1",
        DEVICE,
        CommandSource.SUPLA,
        {"power": True},
        "2026-12-17T10:00:00Z",
        0.0,
        status=status,
        **extra,  # type: ignore[arg-type]
    )


# --- storage --------------------------------------------------------------------------


def test_events_are_kept_in_memory_then_written_and_read_newest_first(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    store.add_event(JournalEvent(DEVICE, NOW_MS, "dp", {"changed": {"1": True}}))
    store.add_event(JournalEvent(DEVICE, NOW_MS + 5, "command", {"status": "confirmed"}))
    store.add_event(JournalEvent(OTHER, NOW_MS + 6, "dp", {"changed": {"2": 22}}))
    before = store.events(DEVICE, NOW_MS, NOW_MS + 10)
    assert [event["kind"] for event in before] == ["command", "dp"]  # read from memory
    assert store.flush() == 3
    after = store.events(DEVICE, NOW_MS, NOW_MS + 10)
    assert after == before
    assert store.events(DEVICE, NOW_MS, NOW_MS + 10, ("dp",)) == [before[1]]
    assert store.events(DEVICE, NOW_MS, NOW_MS + 10, ("nothing",)) == []
    assert store.last_event(DEVICE, "dp", NOW_MS + 5) == before[1]
    assert store.last_event(DEVICE, "connection", NOW_MS + 5) is None
    assert store.events(DEVICE, NOW_MS, NOW_MS + 10, limit=1) == [before[0]]


def test_old_events_go_after_seven_days_and_with_their_device(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    old = NOW_MS - (history.JOURNAL_DAYS * 86400 + 60) * 1000
    store.add_event(JournalEvent(DEVICE, old, "dp", {"changed": {"1": True}}))
    store.add_event(JournalEvent(DEVICE, NOW_MS, "dp", {"changed": {"1": False}}))
    store.add_event(JournalEvent(OTHER, NOW_MS, "dp", {"changed": {"1": False}}))
    store.flush()
    assert store.prune(NOW_MS // 1000) == 1
    assert len(store.events(DEVICE, 0, NOW_MS)) == 1
    store.forget(DEVICE)
    assert store.events(DEVICE, 0, NOW_MS) == []
    assert len(store.events(OTHER, 0, NOW_MS)) == 1


def test_the_memory_queue_drops_the_oldest_over_its_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "JOURNAL_PENDING_MAX", 2)
    store = open_store(tmp_path)
    for offset in range(3):
        store.add_event(JournalEvent(DEVICE, NOW_MS + offset, "dp", {"n": offset}))
    assert store.dropped_events == 1
    assert [event["data"]["n"] for event in store.events(DEVICE, 0, NOW_MS + 9)] == [2, 1]


# --- availability ---------------------------------------------------------------------


def _connection(ts: int, state: str) -> dict[str, object]:
    return {"ts": ts, "kind": "connection", "data": {"state": state}}


def test_availability_cuts_the_window_into_stretches() -> None:
    events = [_connection(300, "online"), _connection(100, "offline"), _connection(200, "offline")]
    first = _connection(0, "online")
    assert availability(events, first, 50, 400) == [
        [50, 100, "online"],
        [100, 300, "offline"],
        [300, 400, "online"],
    ]


def test_availability_without_a_known_start_skips_the_unknown_part() -> None:
    assert availability([_connection(100, "online")], None, 0, 200) == [[100, 200, "online"]]
    assert availability([], None, 0, 200) == []
    assert availability([], _connection(0, "auth_error"), 10, 20) == [[10, 20, "auth_error"]]


# --- the recorder ---------------------------------------------------------------------


def test_the_recorder_keeps_changed_fields_commands_and_connection_changes(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    journal = recorder(store)
    journal.on_event(SnapshotEvent(()))
    journal.on_event(state_event({"power": False, "mode": "cool"}))
    journal.on_event(state_event({"power": True, "mode": "cool"}, ChangeSource.EXTERNAL))
    journal.on_event(state_event({"power": True, "mode": "cool"}))  # nothing changed
    journal.on_event(RawDpsEvent(DEVICE, {"1": True}, {"1": True, "2": 24}, "2026-12-17T10:00:00Z"))
    journal.on_event(RawDpsEvent(DEVICE, {}, {"1": True}, "2026-12-17T10:00:01Z"))
    journal.on_event(
        ConnectionEvent(DEVICE, ConnectionState.AUTH_ERROR, ErrorKind.AUTH, "check the key", None)
    )
    journal.on_event(
        ConnectionEvent(DEVICE, ConnectionState.AUTH_ERROR, ErrorKind.AUTH, None, None)
    )
    journal.on_command(command(CommandStatus.TIMEOUT, reason="no answer"), 10_000)
    events = list(reversed(store.events(DEVICE, 0, NOW_MS * 2)))
    kinds = [event["kind"] for event in events]
    assert kinds == ["state", "connection", "state", "dp", "connection", "command"]
    assert events[2]["data"] == {"source": "external", "changed": {"power": True}}
    assert events[4]["data"] == {
        "state": "auth_error",
        "error_kind": "auth",
        "hint": "check the key",
    }
    assert events[5]["data"]["status"] == "timeout" and events[5]["data"]["reason"] == "no answer"
    assert events[5]["data"]["duration_ms"] == 10_000
    store.flush()
    json.dumps(store.events(DEVICE, 0, NOW_MS * 2))  # everything is JSON


def test_a_removed_device_starts_from_scratch(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    journal = recorder(store)
    journal.on_event(state_event({"power": True}))
    journal.on_event(DeviceRemovedEvent(DEVICE, reserved=False))
    journal.on_event(state_event({"power": True}))
    states = [event for event in store.events(DEVICE, 0, NOW_MS * 2) if event["kind"] == "state"]
    assert len(states) == 2  # after the removal the same state is new again


# --- call statistics ------------------------------------------------------------------


def test_call_stats_keep_the_last_calls_and_count_failures() -> None:
    stats = CallStats()
    assert stats.to_dict()["median_ms"] is None
    for duration in range(CALL_SAMPLES + 10):
        stats.call(float(duration), ok=True)
    stats.call(5000.0, ok=False)
    stats.failed("timeout")
    stats.failed("timeout")
    stats.failed("auth")
    data = stats.to_dict()
    assert data["calls"] == CALL_SAMPLES + 11
    assert data["samples"] == CALL_SAMPLES  # a failed call has no time
    assert (data["last_ms"], data["max_ms"]) == (CALL_SAMPLES + 9, CALL_SAMPLES + 9)
    assert data["median_ms"] == 10 + CALL_SAMPLES // 2
    assert data["failures"] == {"auth": 1, "timeout": 2}
