"""gateway/schedules.py: the SUPLA weekly schedule kept for the panel (read only)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from gateway.schedules import (
    ScheduleBook,
    program_at,
    record_from,
    schedule_payload,
)

WORKDAY = "0" * 24 + "1" * 64 + "0" * 8  # program 1 from 6:00 to 22:00
WEEKEND = "0" * 32 + "2" * 56 + "0" * 8  # program 2 from 8:00 to 22:00
MESSAGE = {
    "enabled": True,
    "programs": [
        {"id": 1, "mode": "heat", "heat": 21.0, "cool": None},
        {"id": 2, "mode": "heat", "heat": 22.5, "cool": None},
    ],
    "days": [WORKDAY] * 5 + [WEEKEND] * 2,
}


@pytest.fixture
def utc_local_time(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The container's local time is UTC for these tests."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_a_schedule_message_becomes_a_record_and_back() -> None:
    record = record_from(MESSAGE, "2026-12-17T10:00:00+00:00")
    assert record.enabled is True
    assert record.to_dict() == {**MESSAGE, "received_at": "2026-12-17T10:00:00+00:00"}


@pytest.mark.parametrize(
    "days",
    [[WORKDAY] * 6, [WORKDAY] * 6 + ["1" * 95], []],
    ids=["six days", "short day", "no days"],
)
def test_a_schedule_without_seven_full_days_is_refused(days: list[str]) -> None:
    with pytest.raises(ValueError, match="7 days of 96 quarters"):
        record_from({**MESSAGE, "days": days}, "t")


def test_the_book_reports_a_change_only_when_the_schedule_changed() -> None:
    book = ScheduleBook()
    assert book.report("test-ac-1", record_from(MESSAGE, "t1"))
    # The same schedule sent again (after a reconnect) is not a change.
    assert not book.report("test-ac-1", record_from(MESSAGE, "t2"))
    record = book.get("test-ac-1")
    assert record is not None and record.received_at == "t2"
    assert book.report("test-ac-1", record_from({**MESSAGE, "enabled": False}, "t3"))
    book.forget("test-ac-1")
    book.forget("test-ac-1")  # forgetting twice is fine
    assert book.get("test-ac-1") is None


def test_program_at_reads_the_quarter_of_the_day() -> None:
    record = record_from(MESSAGE, "t")
    assert program_at(record, 0, 5 * 60 + 59) == 0  # Monday 5:59
    assert program_at(record, 0, 6 * 60) == 1  # Monday 6:00
    assert program_at(record, 5, 7 * 60 + 45) == 0  # Saturday 7:45
    assert program_at(record, 6, 8 * 60) == 2  # Sunday 8:00
    assert program_at(record, 6, 1439) == 0  # the last minute of the week
    assert program_at(record, 6, 5000) == 0  # past the day: its last quarter


def test_payload_has_now_and_the_current_program(utc_local_time: None) -> None:
    record = record_from(MESSAGE, "t")
    monday_morning = datetime(2026, 12, 14, 6, 30, tzinfo=UTC)
    payload = schedule_payload(record, monday_morning)
    assert payload["available"] is True
    assert payload["now"] == {"day": 0, "minute": 6 * 60 + 30}
    assert payload["current_program"] == 1
    assert payload["programs"] == MESSAGE["programs"]
    sunday_night = schedule_payload(record, datetime(2026, 12, 20, 23, 50, tzinfo=UTC))
    assert sunday_night["now"] == {"day": 6, "minute": 23 * 60 + 50}
    assert sunday_night["current_program"] == 0


def test_payload_without_a_schedule_says_it_is_not_available(utc_local_time: None) -> None:
    payload = schedule_payload(None, datetime(2026, 12, 17, 12, 0, tzinfo=UTC))
    assert payload == {"available": False, "now": {"day": 3, "minute": 720}}
