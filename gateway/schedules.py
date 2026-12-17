"""The SUPLA weekly schedules of the devices, read only (panel preview).

SUPLA Cloud sends the weekly schedule of an HVAC channel to the SUPLA
process, which keeps and runs it. The process passes it on with a C3
``schedule`` message after registration and whenever it changes; the core
keeps the last one per device in memory (nothing on disk: the SUPLA process
sends it again after a restart). The panel only shows it; it is changed in
the SUPLA app.

``days[0]`` is Monday; every day has 96 quarters of an hour, one character
each: ``0`` no program (off), ``1``-``4`` the program id. The times are the
local time of the container (``TZ``), the same clock the SUPLA process uses
to run the schedule, so ``now`` is taken from that clock too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

QUARTERS_PER_DAY = 96
DAYS = 7


@dataclass(frozen=True)
class ScheduleRecord:
    """The last weekly schedule a device reported."""

    enabled: bool
    programs: tuple[dict[str, Any], ...]
    days: tuple[str, ...]
    received_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "programs": [dict(program) for program in self.programs],
            "days": list(self.days),
            "received_at": self.received_at,
        }


def record_from(schedule: Mapping[str, Any], received_at: str) -> ScheduleRecord:
    """A record from the fields of a ``schedule`` message (already checked by the schema)."""
    programs = tuple(
        {
            "id": int(program["id"]),
            "mode": str(program["mode"]),
            "heat": program.get("heat"),
            "cool": program.get("cool"),
        }
        for program in schedule.get("programs", [])
    )
    days = tuple(str(day) for day in schedule.get("days", []))
    if len(days) != DAYS or any(len(day) != QUARTERS_PER_DAY for day in days):
        raise ValueError("a schedule has 7 days of 96 quarters")
    return ScheduleRecord(bool(schedule.get("enabled")), programs, days, received_at)


class ScheduleBook:
    """device_id -> the last ``ScheduleRecord``."""

    def __init__(self) -> None:
        self._records: dict[str, ScheduleRecord] = {}

    def report(self, device_id: str, record: ScheduleRecord) -> bool:
        """Keep the record; ``True`` when it differs from the last one (``received_at`` aside)."""
        previous = self._records.get(device_id)
        self._records[device_id] = record
        return previous is None or (previous.enabled, previous.programs, previous.days) != (
            record.enabled,
            record.programs,
            record.days,
        )

    def get(self, device_id: str) -> ScheduleRecord | None:
        return self._records.get(device_id)

    def forget(self, device_id: str) -> None:
        self._records.pop(device_id, None)


def program_at(record: ScheduleRecord, day: int, minute: int) -> int:
    """The program id at a local time (day 0 is Monday, minute of the day); 0 is off."""
    quarter = max(0, min(QUARTERS_PER_DAY - 1, minute // 15))
    return int(record.days[day % DAYS][quarter])


def schedule_payload(record: ScheduleRecord | None, now: datetime) -> dict[str, Any]:
    """The panel answer: ``available``, the schedule and ``now`` in the container's local time."""
    local = now.astimezone()
    current = {"day": local.weekday(), "minute": local.hour * 60 + local.minute}
    if record is None:
        return {"available": False, "now": current}
    return {
        "available": True,
        **record.to_dict(),
        "now": current,
        "current_program": program_at(record, current["day"], current["minute"]),
    }
