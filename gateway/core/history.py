"""Temperature, energy and event history of the devices (``data/history.sqlite3``)."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any

from gateway.core.base import LOG, CoreBase
from gateway.history import (
    FLUSH_S,
    HISTORY_FILE,
    SAMPLE_S,
    HistorySettings,
    HistoryStore,
    availability,
    sample_from_state,
)
from gateway.journal import JournalRecorder
from gateway.state.model import (
    ConnectionState,
    SubscriptionOverflowError,
)

HISTORY_SOURCE = "history"


class HistoryPart(CoreBase):
    """Temperature, energy and event history of the devices (``data/history.sqlite3``)."""

    def _start_history(self, store: HistoryStore) -> None:
        recorder = JournalRecorder(store, self._now_ms)
        self._sync().command_observer = recorder.on_command
        self._journal_task = asyncio.create_task(self._record_journal(recorder))
        self._history_task = asyncio.create_task(self._record_history())

    async def _retry_history(self, store: HistoryStore) -> None:
        await self.clock.sleep(FLUSH_S)
        while not await self._try_history(store):
            await self.clock.sleep(FLUSH_S)
        LOG.info("history available again")
        self._start_history(store)

    async def _open_history(self) -> None:
        settings, problems = HistorySettings.from_environment(self.environ)
        for problem in problems:
            LOG.warning("history setting ignored %s", problem)
        self.report_problem(HISTORY_SOURCE, "; ".join(problems) or None)
        if not settings.enabled:
            LOG.info("history off (%s=0)", "GATEWAY_HISTORY_DAYS")
            return
        store = HistoryStore(self.paths.data_dir / HISTORY_FILE, settings)
        if not await self._try_history(store):
            self._history_waiting = store

    async def _try_history(self, store: HistoryStore) -> bool:
        try:
            await self.writer.run(store.open)
        except (OSError, sqlite3.Error) as error:
            LOG.error("history unavailable error=%s", error, extra={"error_kind": "storage"})
            self.report_problem(HISTORY_SOURCE, f"history unavailable: {error}")
            return False
        if store.problem is not None or self._history_waiting is not None:
            self.report_problem(HISTORY_SOURCE, store.problem)
        self.history = store
        return True

    def record_history_sample(self) -> int:
        """One sample of every online device (kept in memory until the next flush)."""
        store = self.history
        if store is None or self.sync is None:
            return 0
        ts = int(self.clock.now().timestamp()) // SAMPLE_S * SAMPLE_S
        count = 0
        for view in self.snapshot():
            if view.diagnostic_only or view.connection_state is not ConnectionState.ONLINE:
                continue
            store.add(sample_from_state(view.device_id, ts, view.state))
            count += 1
        return count

    async def flush_history(self, prune: bool = False) -> None:
        """Write the kept samples (and drop the old ones); a failure is only a problem."""
        store = self.history
        if store is None:
            return
        now_ts = int(self.clock.now().timestamp())
        try:
            await self.writer.run(store.flush)
            if prune:
                await self.writer.run(lambda: store.prune(now_ts))
        except (OSError, sqlite3.Error) as error:
            LOG.warning("history not saved error=%s", error)
            self.report_problem(HISTORY_SOURCE, f"history not saved: {error}")
            return
        self.report_problem(HISTORY_SOURCE, store.problem)

    async def _record_history(self) -> None:
        samples = 0
        per_flush = max(1, FLUSH_S // SAMPLE_S)
        per_prune = max(1, 3600 // SAMPLE_S)
        while True:
            await asyncio.sleep(SAMPLE_S)
            self.record_history_sample()
            samples += 1
            if samples % per_flush == 0:
                await self.flush_history(prune=samples % per_prune == 0)

    def _now_ms(self) -> int:
        return int(self.clock.now().timestamp() * 1000)

    async def _record_journal(self, recorder: JournalRecorder) -> None:
        """Every core event into the journal; a new subscription after an overflow."""
        sync = self._sync()
        while True:
            subscription = sync.subscribe(raw=True)
            try:
                async for event in subscription:
                    recorder.on_event(event)
            except SubscriptionOverflowError:
                LOG.warning("journal fell behind the events, subscribing again")
            finally:
                subscription.close()

    async def device_journal(
        self, device_id: str, start_ms: int, end_ms: int, kinds: tuple[str, ...]
    ) -> list[dict[str, Any]] | None:
        """Journal entries of the window, newest first; ``None`` when the history is off."""
        self._sync().device_state(device_id)
        store = self.history
        if store is None:
            return None
        return await asyncio.to_thread(store.events, device_id, start_ms, end_ms, kinds)

    async def connection_quality(self, device_id: str, hours: int) -> dict[str, Any]:
        """Call times, failures, reconnections and the availability of the last ``hours``."""
        sync = self._sync()
        state = sync.device_state(device_id)
        now_ms = self._now_ms()
        start_ms = now_ms - hours * 3_600_000
        result: dict[str, Any] = {
            "connection_state": state.connection_state.value,
            "protocol_version": state.protocol_version,
            "last_read_at": state.last_read_at,
            "error_kind": state.error_kind.value if state.error_kind is not None else None,
            "hint": state.hint,
            "calls": sync.call_stats(device_id),
            "hours": hours,
            "from": start_ms,
            "to": now_ms,
            "availability": None,
            "online_share": None,
            "disconnects": None,
        }
        store = self.history
        if store is None:
            return result
        events, first = await asyncio.to_thread(
            lambda: (
                store.events(device_id, start_ms, now_ms, ("connection",)),
                store.last_event(device_id, "connection", start_ms),
            )
        )
        stretches = availability(events, first, start_ms, now_ms)
        known = sum(end - begin for begin, end, _ in stretches)
        online = sum(end - begin for begin, end, value in stretches if value == "online")
        result["availability"] = stretches
        result["online_share"] = round(online / known, 4) if known else None
        result["disconnects"] = sum(1 for event in events if event["data"].get("state") != "online")
        return result

    async def device_history(self, device_id: str, start: int, end: int) -> dict[str, Any] | None:
        """Averaged points of the window, or ``None`` when the history is off."""
        store = self.history
        if store is None:
            return None
        return await asyncio.to_thread(store.query, device_id, start, end)

    async def history_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]:
        """Raw samples for the CSV export; empty when the history is off."""
        store = self.history
        if store is None:
            return []
        return await asyncio.to_thread(store.export_batch, device_id, after, end)

    async def energy_batch(self, device_id: str, after: int, end: int) -> list[tuple[Any, ...]]:
        """Measuring windows of the energy meter for the CSV export."""
        store = self.history
        if store is None:
            return []
        return await asyncio.to_thread(store.energy_batch, device_id, after, end)

    async def _forget_history(self, device_id: str) -> None:
        store = self.history
        if store is None:
            return
        try:
            await self.writer.run(lambda: store.forget(device_id))
        except (OSError, sqlite3.Error) as error:
            LOG.warning("removed device history not deleted device=%s error=%s", device_id, error)
