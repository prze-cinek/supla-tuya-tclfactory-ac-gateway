"""History of the room temperature, the target, the humidity, power and mode.

One small SQLite file (``data/history.sqlite3``, Python's own ``sqlite3``, no
extra package). One sample per device per minute from the confirmed state
(``CoreRuntime.snapshot``) of online devices; the samples wait in memory and
go to the disk in one transaction every few minutes (a NAS or an SD card
sees few writes). The table is ``WITHOUT ROWID`` with the primary key
``(device, ts)``: the rows of one device lie sorted by time, so a time range
reads only its own part of the file.

Kept for ``GATEWAY_HISTORY_DAYS`` days (default 90, 0: no history) and at
most ``GATEWAY_HISTORY_MAX_MB`` megabytes (default 100; over it the oldest
days go first). Temperatures are stored as tenths of a degree (integers).

Units with an energy meter (``gateway.energy``) also have the table ``energy``:
one row per measuring window (120 s) with its length and Wh.

The panel reads it through ``query`` (averaged buckets, about 300 points
for any window, so a zoomed-in chart gets finer data) and ``export_rows``
(the raw samples, for CSV). Only the panel's device id is stored, never a
Tuya ``device_id`` or a key. A file SQLite cannot open is moved aside and a
new one is started; the problem is reported, the core never stops for it. A
full disk or another failure of the volume is not damage: the file stays, the
samples wait in memory and are written once the volume works again.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

LOG = logging.getLogger("gateway.history")

HISTORY_FILE = "history.sqlite3"
DAYS_ENV = "GATEWAY_HISTORY_DAYS"
MAX_MB_ENV = "GATEWAY_HISTORY_MAX_MB"
DEFAULT_DAYS = 90
MAX_DAYS = 365
DEFAULT_MAX_MB = 100
SAMPLE_S = 60
FLUSH_S = 300
TARGET_POINTS = 300
# The bucket of a query: the smallest step that gives at most about
# TARGET_POINTS points (one minute is the finest, one day the coarsest).
STEPS_S = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
# Two samples further apart than this are a gap (the device was offline or
# the gateway was stopped): no line and no band across it.
GAP_S = 5 * SAMPLE_S
EXPORT_BATCH = 2000
# The unit counts in steps of 0.01 kWh (300 W over a window of 2 minutes), so
# the power is averaged over at least 10 minutes; the use is per hour in a
# window up to about two days, else per local day.
POWER_STEP_S = 600
HOUR_BARS_MAX_S = 60 * 3600
SCALE = 10
# The device journal (diagnostics): DP changes, state changes, commands and
# connection changes, in milliseconds, kept JOURNAL_DAYS days.
JOURNAL_DAYS = 7
JOURNAL_KINDS = ("dp", "state", "command", "connection", "room")
JOURNAL_PENDING_MAX = 20_000
JOURNAL_LIMIT = 2000
SAMPLES_PENDING_MAX = 20_000
# SQLite's primary result codes: the file itself is damaged ...
DAMAGED = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
# ... or the volume does not take the write now.
VOLUME = frozenset(
    {
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
        sqlite3.SQLITE_READONLY,
        sqlite3.SQLITE_IOERR,
        sqlite3.SQLITE_FULL,
        sqlite3.SQLITE_CANTOPEN,
    }
)

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS devices (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)",
    "CREATE TABLE IF NOT EXISTS samples ("
    " device INTEGER NOT NULL, ts INTEGER NOT NULL,"
    " current INTEGER, target INTEGER, humidity INTEGER, power INTEGER, mode TEXT,"
    " PRIMARY KEY (device, ts)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS energy ("
    " device INTEGER NOT NULL, ts INTEGER NOT NULL, seconds INTEGER NOT NULL, wh INTEGER NOT NULL,"
    " PRIMARY KEY (device, ts)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS events ("
    " device INTEGER NOT NULL, ts INTEGER NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS events_by_time ON events (device, ts)",
)


class HistoryDamagedError(sqlite3.DatabaseError):
    """``PRAGMA quick_check`` found damage."""


def _primary_code(error: sqlite3.Error) -> int:
    """The primary result code; 0 when the error does not come from SQLite itself."""
    return int(getattr(error, "sqlite_errorcode", 0)) & 0xFF


@dataclass(frozen=True)
class HistorySettings:
    days: int = DEFAULT_DAYS
    max_bytes: int = DEFAULT_MAX_MB * 1024 * 1024

    @property
    def enabled(self) -> bool:
        return self.days > 0

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> tuple[HistorySettings, list[str]]:
        """The settings and the problems of values that could not be used (the default is kept)."""
        problems: list[str] = []
        days = _whole(environ, DAYS_ENV, DEFAULT_DAYS, 0, MAX_DAYS, problems)
        max_mb = _whole(environ, MAX_MB_ENV, DEFAULT_MAX_MB, 1, 10_000, problems)
        return cls(days, max_mb * 1024 * 1024), problems


def _whole(
    environ: Mapping[str, str], name: str, default: int, low: int, high: int, problems: list[str]
) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = low - 1
    if low <= value <= high:
        return value
    problems.append(f"{name} must be a whole number {low}-{high}; using {default}")
    return default


@dataclass(frozen=True)
class Sample:
    device_id: str
    ts: int
    current: float | None
    target: float | None
    humidity: float | None
    power: bool | None
    mode: str | None

    def is_empty(self) -> bool:
        return all(
            value is None for value in (self.current, self.target, self.humidity, self.power)
        )


@dataclass(frozen=True)
class EnergySample:
    device_id: str
    ts: int
    """The start of the window."""
    seconds: int
    wh: int


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def sample_from_state(device_id: str, ts: int, state: Mapping[str, Any]) -> Sample:
    """A sample of the confirmed state (C3 ``HvacState`` shape, nested or flat features)."""
    features = state.get("features")
    humidity = (
        features.get("humidity_current")
        if isinstance(features, Mapping)
        else state.get("features.humidity_current")
    )
    power = state.get("power")
    mode = state.get("mode")
    return Sample(
        device_id,
        ts,
        _number(state.get("current_temperature")),
        _number(state.get("target_temperature")),
        _number(humidity),
        power if isinstance(power, bool) else None,
        mode if isinstance(mode, str) else None,
    )


def _bar_start(ts: int, by_day: bool) -> int:
    """The start of the hour or of the local day (``TZ``) of ``ts``."""
    if not by_day:
        return ts - ts % 3600
    day = datetime.fromtimestamp(ts).astimezone().date()
    return int(datetime(day.year, day.month, day.day).astimezone().timestamp())


def _bar_end(start: int, by_day: bool) -> int:
    if not by_day:
        return start + 3600
    day = datetime.fromtimestamp(start).astimezone().date() + timedelta(days=1)
    return int(datetime(day.year, day.month, day.day).astimezone().timestamp())


def _tenths(value: float | None) -> int | None:
    return None if value is None else round(value * SCALE)


def _degrees(value: float | None) -> float | None:
    return None if value is None else round(value / SCALE, 2)


def step_for(span_s: int) -> int:
    """The bucket of a window of ``span_s`` seconds."""
    for step in STEPS_S:
        if span_s / step <= TARGET_POINTS:
            return step
    return STEPS_S[-1]


class HistoryStore:
    """The SQLite file; every method is blocking (call it off the event loop)."""

    def __init__(self, path: Path, settings: HistorySettings) -> None:
        self.path = path
        self.settings = settings
        self._lock = threading.Lock()  # the database
        self._memory = threading.Lock()  # the lists below; held only for a moment
        self._db: sqlite3.Connection | None = None
        self._ids: dict[str, int] = {}
        self._pending: list[Sample] = []
        self._energy: list[EnergySample] = []
        self._events: list[JournalEvent] = []
        self.dropped_events = 0
        self.problem: str | None = None

    # --- open / close ---------------------------------------------------------------

    def open(self) -> None:
        with self._lock:
            try:
                self._db = self._connect()
            except sqlite3.DatabaseError as error:
                if not isinstance(error, HistoryDamagedError) and (
                    _primary_code(error) not in DAMAGED
                ):
                    raise
                LOG.warning("history file unusable, starting a new one error=%s", error)
                self._move_aside()
                self._db = self._connect()
                self.problem = "history file was unusable and was moved aside; a new one started"

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        try:
            db.execute("PRAGMA auto_vacuum = INCREMENTAL")
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
            for statement in SCHEMA:
                db.execute(statement)
            checked = db.execute("PRAGMA quick_check(1)").fetchone()
            if checked is None or checked[0] != "ok":
                raise HistoryDamagedError(f"quick_check: {checked[0] if checked else 'no answer'}")
            self._ids = dict(db.execute("SELECT name, id FROM devices").fetchall())
        except sqlite3.DatabaseError:
            db.close()
            raise
        self.path.chmod(0o600)
        return db

    def _move_aside(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            part = Path(f"{self.path}{suffix}")
            if part.exists():
                part.replace(Path(f"{self.path}.broken{suffix}"))

    def close(self) -> None:
        self.flush()
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            raise RuntimeError("history is not open")
        return self._db

    # --- writing --------------------------------------------------------------------

    def add(self, sample: Sample) -> None:
        """Keep a sample in memory until the next ``flush`` (cheap, any thread)."""
        if not sample.is_empty():
            with self._memory:
                self._pending.append(sample)
                del self._pending[:-SAMPLES_PENDING_MAX]

    def add_energy(self, sample: EnergySample) -> None:
        with self._memory:
            self._energy.append(sample)
            del self._energy[:-SAMPLES_PENDING_MAX]

    def add_event(self, event: JournalEvent) -> None:
        """Keep a journal event in memory until the next ``flush``; the oldest go over the cap."""
        with self._memory:
            self._events.append(event)
            self._cap_events()

    def _cap_events(self) -> None:
        over = len(self._events) - JOURNAL_PENDING_MAX
        if over > 0:
            del self._events[:over]
            self.dropped_events += over

    def _keep_again(
        self, pending: list[Sample], events: list[JournalEvent], energy: list[EnergySample]
    ) -> None:
        """Put a batch the volume did not take back before the newer entries."""
        with self._memory:
            self._pending = [*pending, *self._pending][-SAMPLES_PENDING_MAX:]
            self._energy = [*energy, *self._energy][-SAMPLES_PENDING_MAX:]
            self._events = [*events, *self._events]
            self._cap_events()

    def _device_key(self, db: sqlite3.Connection, device_id: str) -> int:
        key = self._ids.get(device_id)
        if key is None:
            db.execute("INSERT OR IGNORE INTO devices (name) VALUES (?)", (device_id,))
            row = db.execute("SELECT id FROM devices WHERE name = ?", (device_id,)).fetchone()
            key = int(row[0])
            self._ids[device_id] = key
        return key

    def flush(self) -> int:
        """Write the samples kept in memory in one transaction; how many were written."""
        with self._lock:
            if self._db is None:
                return 0
            with self._memory:
                pending, self._pending = self._pending, []
                events, self._events = self._events, []
                energy, self._energy = self._energy, []
            if not (pending or events or energy):
                return 0
            db = self._db
            try:
                db.execute("BEGIN")
                rows = [
                    (
                        self._device_key(db, item.device_id),
                        item.ts,
                        _tenths(item.current),
                        _tenths(item.target),
                        _tenths(item.humidity),
                        None if item.power is None else int(item.power),
                        item.mode,
                    )
                    for item in pending
                ]
                db.executemany("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
                db.executemany(
                    "INSERT INTO events VALUES (?, ?, ?, ?)",
                    [
                        (
                            self._device_key(db, item.device_id),
                            item.ts_ms,
                            item.kind,
                            json.dumps(item.data, ensure_ascii=False, separators=(",", ":")),
                        )
                        for item in events
                    ],
                )
                db.executemany(
                    "INSERT OR REPLACE INTO energy VALUES (?, ?, ?, ?)",
                    [
                        (self._device_key(db, item.device_id), item.ts, item.seconds, item.wh)
                        for item in energy
                    ],
                )
                db.execute("COMMIT")
            except sqlite3.Error as error:
                if _primary_code(error) in VOLUME:
                    self._keep_again(pending, events, energy)
                if db.in_transaction:
                    db.execute("ROLLBACK")
                self._ids = {}
                raise
            return len(rows) + len(events) + len(energy)

    def size_bytes(self) -> int:
        with self._lock:
            db = self._conn()
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            size = db.execute("PRAGMA page_size").fetchone()[0]
            return int((pages - free) * size)

    def prune(self, now_ts: int) -> int:
        """Drop samples older than the retention, then the oldest days while over the size.

        One run (they come every hour) drops at most one day past the
        retention: a clock that is wrong for a while cannot delete the whole
        history.
        """
        removed = 0
        cutoff = now_ts - self.settings.days * 86400
        with self._lock:
            db = self._conn()
            removed += self._drop_oldest(db, "samples", cutoff, 86400)
            removed += self._drop_oldest(db, "energy", cutoff, 86400)
            journal_cutoff = (now_ts - JOURNAL_DAYS * 86400) * 1000
            removed += self._drop_oldest(db, "events", journal_cutoff, 86_400_000)
        while self.size_bytes() > self.settings.max_bytes:
            with self._lock:
                db = self._conn()
                oldest = db.execute("SELECT MIN(ts) FROM samples").fetchone()[0]
                if oldest is None:
                    break
                count = db.execute("DELETE FROM samples WHERE ts < ?", (oldest + 86400,)).rowcount
                db.execute("DELETE FROM energy WHERE ts < ?", (oldest + 86400,))
                removed += count
                db.execute("PRAGMA incremental_vacuum")
                LOG.info("history over its size, oldest day removed samples=%d", count)
        if removed:
            with self._lock:
                self._conn().execute("PRAGMA incremental_vacuum")
        return removed

    @staticmethod
    def _drop_oldest(db: sqlite3.Connection, table: str, cutoff: int, day: int) -> int:
        oldest = db.execute(f"SELECT MIN(ts) FROM {table}").fetchone()[0]  # noqa: S608
        if oldest is None or oldest >= cutoff:
            return 0
        limit = min(cutoff, oldest + day)
        return db.execute(f"DELETE FROM {table} WHERE ts < ?", (limit,)).rowcount  # noqa: S608

    def forget(self, device_id: str) -> None:
        """Delete the history of a removed device."""
        with self._lock:
            with self._memory:
                self._pending = [item for item in self._pending if item.device_id != device_id]
                self._energy = [item for item in self._energy if item.device_id != device_id]
                self._events = [item for item in self._events if item.device_id != device_id]
            db = self._conn()
            row = db.execute("SELECT id FROM devices WHERE name = ?", (device_id,)).fetchone()
            if row is not None:
                db.execute("BEGIN")
                db.execute("DELETE FROM samples WHERE device = ?", (row[0],))
                db.execute("DELETE FROM energy WHERE device = ?", (row[0],))
                db.execute("DELETE FROM events WHERE device = ?", (row[0],))
                db.execute("DELETE FROM devices WHERE id = ?", (row[0],))
                db.execute("COMMIT")
            self._ids.pop(device_id, None)

    # --- reading --------------------------------------------------------------------

    def query(self, device_id: str, start: int, end: int) -> dict[str, Any]:
        """Averaged points and the periods of work in ``[start, end]`` (seconds, UTC)."""
        step = step_for(max(end - start, 60))
        result: dict[str, Any] = {
            "from": start,
            "to": end,
            "step_s": step,
            "retention_days": self.settings.days,
            "first": None,
            "points": [],
            "periods": [],
            "energy": None,
        }
        with self._lock:
            db = self._conn()
            row = db.execute("SELECT id FROM devices WHERE name = ?", (device_id,)).fetchone()
            if row is None:
                return result
            key = row[0]
            result["first"] = db.execute(
                "SELECT MIN(ts) FROM samples WHERE device = ?", (key,)
            ).fetchone()[0]
            buckets = db.execute(
                "SELECT (ts - :start) / :step, MIN(ts), AVG(current), MIN(current), MAX(current),"
                " AVG(target), AVG(humidity) FROM samples"
                " WHERE device = :key AND ts BETWEEN :start AND :end GROUP BY 1 ORDER BY 1",
                {"start": start, "end": end, "step": step, "key": key},
            ).fetchall()
            changes = db.execute(
                "SELECT ts, power, mode, ts - previous_ts FROM ("
                " SELECT ts, power, mode,"
                " LAG(ts) OVER w AS previous_ts, LAG(power) OVER w AS previous_power,"
                " LAG(mode) OVER w AS previous_mode"
                " FROM samples WHERE device = ? AND ts BETWEEN ? AND ? WINDOW w AS (ORDER BY ts))"
                " WHERE previous_ts IS NULL OR ts - previous_ts > ?"
                " OR previous_power IS NOT power OR previous_mode IS NOT mode"
                " ORDER BY ts",
                (key, start, end, GAP_S),
            ).fetchall()
            last = db.execute(
                "SELECT MAX(ts) FROM samples WHERE device = ? AND ts BETWEEN ? AND ?",
                (key, start, end),
            ).fetchone()[0]
            result["energy"] = self._energy_of(db, key, start, end, step)
        result["points"] = [
            [
                start + int(index) * step,
                _degrees(current),
                _degrees(low),
                _degrees(high),
                _degrees(target),
                _degrees(humidity),
            ]
            for index, _first, current, low, high, target, humidity in buckets
        ]
        result["periods"] = _periods(changes, last)
        return result

    @staticmethod
    def _energy_of(
        db: sqlite3.Connection, key: int, start: int, end: int, step: int
    ) -> dict[str, Any] | None:
        """Mean power and the use per hour or local day; ``None`` without a measurement."""
        step = max(step, POWER_STEP_S)
        by_day = end - start > HOUR_BARS_MAX_S
        begin = _bar_start(start, by_day)
        hours = db.execute(
            "SELECT ts / 3600, SUM(wh) FROM energy"
            " WHERE device = ? AND ts BETWEEN ? AND ? GROUP BY 1 ORDER BY 1",
            (key, begin, end),
        ).fetchall()
        if not hours:
            return None
        power = db.execute(
            "SELECT (ts - :start) / :step, SUM(wh), SUM(seconds) FROM energy"
            " WHERE device = :key AND ts BETWEEN :start AND :end GROUP BY 1 ORDER BY 1",
            {"start": start, "end": end, "step": step, "key": key},
        ).fetchall()
        bars: dict[int, int] = {}
        for hour, wh in hours:
            bar = _bar_start(hour * 3600, by_day)
            bars[bar] = bars.get(bar, 0) + wh
        return {
            "step_s": step,
            "power": [
                [start + int(index) * step, round(wh * 3600 / max(seconds, 1)), wh]
                for index, wh, seconds in power
            ],
            "bars": [[bar, _bar_end(bar, by_day), wh] for bar, wh in bars.items()],
        }

    def events(
        self,
        device_id: str,
        start_ms: int,
        end_ms: int,
        kinds: Iterable[str] = JOURNAL_KINDS,
        limit: int = JOURNAL_LIMIT,
    ) -> list[dict[str, Any]]:
        """Journal events of ``[start_ms, end_ms]``, the newest first (disk and memory)."""
        wanted = tuple(kind for kind in JOURNAL_KINDS if kind in set(kinds))
        if not wanted:
            return []
        # Always one placeholder per kind (the kinds repeated), so the SQL text is fixed.
        padded = (wanted * len(JOURNAL_KINDS))[: len(JOURNAL_KINDS)]
        with self._lock:
            db = self._conn()
            rows = db.execute(
                "SELECT e.ts, e.kind, e.data FROM events e JOIN devices d ON d.id = e.device"
                " WHERE d.name = ? AND e.ts BETWEEN ? AND ? AND e.kind IN (?, ?, ?, ?, ?)"
                " ORDER BY e.ts DESC LIMIT ?",
                (device_id, start_ms, end_ms, *padded, limit),
            ).fetchall()
            with self._memory:
                kept = list(self._events)
            memory = [
                (item.ts_ms, item.kind, item.data)
                for item in kept
                if item.device_id == device_id
                and start_ms <= item.ts_ms <= end_ms
                and item.kind in wanted
            ]
        found = [(ts, kind, json.loads(data)) for ts, kind, data in rows] + memory
        found.sort(key=lambda item: item[0], reverse=True)
        return [{"ts": ts, "kind": kind, "data": data} for ts, kind, data in found[:limit]]

    def last_event(self, device_id: str, kind: str, before_ms: int) -> dict[str, Any] | None:
        """The newest event of ``kind`` before ``before_ms`` (the state at a window start)."""
        found = self.events(device_id, 0, before_ms - 1, (kind,), 1)
        return found[0] if found else None

    def export_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]:
        """Up to ``EXPORT_BATCH`` raw samples with ``after < ts <= end``, oldest first."""
        with self._lock:
            db = self._conn()
            rows = db.execute(
                "SELECT s.ts, s.current, s.target, s.humidity, s.power, s.mode"
                " FROM samples s JOIN devices d ON d.id = s.device"
                " WHERE d.name = ? AND s.ts > ? AND s.ts <= ? ORDER BY s.ts LIMIT ?",
                (device_id, after, end, EXPORT_BATCH),
            ).fetchall()
        return [
            (
                ts,
                _degrees(current),
                _degrees(target),
                _degrees(humidity),
                None if power is None else bool(power),
                mode,
            )
            for ts, current, target, humidity, power, mode in rows
        ]

    def energy_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]:
        """Up to ``EXPORT_BATCH`` measuring windows ``(ts, seconds, Wh)``, oldest first."""
        with self._lock:
            return (
                self._conn()
                .execute(
                    "SELECT e.ts, e.seconds, e.wh FROM energy e JOIN devices d ON d.id = e.device"
                    " WHERE d.name = ? AND e.ts > ? AND e.ts <= ? ORDER BY e.ts LIMIT ?",
                    (device_id, after, end, EXPORT_BATCH),
                )
                .fetchall()
            )

    def export_rows(self, device_id: str, start: int, end: int) -> Iterator[tuple[Any, ...]]:
        """The raw samples of the window, oldest first, read in batches."""
        after = start - 1
        while rows := self.export_batch(device_id, after, end):
            yield from rows
            after = rows[-1][0]


@dataclass(frozen=True)
class JournalEvent:
    """One journal entry: ``kind`` is ``dp``, ``state``, ``command``, ``connection`` or ``room``."""

    device_id: str
    ts_ms: int
    kind: str
    data: Mapping[str, Any]


def availability(
    events: list[dict[str, Any]], first: dict[str, Any] | None, start_ms: int, end_ms: int
) -> list[list[Any]]:
    """``[start, end, state]`` stretches of the connection state over the window.

    ``events`` are ``connection`` journal events (any order); ``first`` is the
    last one before the window (``None``: the state at the start is unknown).
    """
    stretches: list[list[Any]] = []
    state = first["data"].get("state") if first is not None else None
    at = start_ms
    for event in sorted(events, key=lambda item: item["ts"]):
        new = event["data"].get("state")
        if new == state:
            continue
        if event["ts"] > at:
            stretches.append([at, event["ts"], state])
        at = max(at, event["ts"])
        state = new
    if end_ms > at:
        stretches.append([at, end_ms, state])
    return [item for item in stretches if item[2] is not None]


def _periods(changes: list[tuple[Any, ...]], last: int | None) -> list[list[Any]]:
    """``[start, end, mode]`` of each stretch the device was on, cut at the gaps."""
    periods: list[list[Any]] = []
    open_start: int | None = None
    open_mode: str | None = None
    for ts, power, mode, gap in changes:
        if open_start is not None:
            # After a gap the stretch ends at the last sample before it.
            end = ts - gap if gap is not None and gap > GAP_S else ts
            periods.append([open_start, end, open_mode])
            open_start = None
        if power == 1:
            open_start, open_mode = ts, mode
    if open_start is not None and last is not None:
        periods.append([open_start, last, open_mode])
    return [period for period in periods if period[1] > period[0]]
