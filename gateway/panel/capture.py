"""``PanelCaptureDriver`` (asyncio driver of the capture engine E8) and ``CaptureRegistry`` (S17).

The engine (``gateway/diagnostics/capture_engine.py``) is the session model
shared with ``gateway capture``; this driver feeds it on the panel's loop:

- snapshots through C7 ``read_dps`` and raw events through
  ``subscribe(raw=True)`` filtered by device; nothing here writes to the
  device (BR7.5);
- one ``asyncio.Lock`` per session, held for a whole action, timer or stream
  event and the file write, so the state is checked again after the lock
  and an action that no longer fits gets 409 ``invalid_step_action`` (BR7.6);
- waits through the panel clock; the file is written in ``panel-io``;
- panel additions (BR7.3): ``paused_offline`` when the device is not online,
  ``resume``, and 30 min without an action in ``waiting_for_user`` or
  ``paused_offline`` aborts the session;
- one session per device; a failure in a timer or the stream reader is
  logged and ends the session as ``aborted`` with a last write.

``CaptureRegistry`` holds the sessions by ``capture_id`` (a server-made
UUID4): the active ones and at most 32 finished ones. The result path is
the one ``new_file`` gave at the start, never built from the id (NFR3.24).
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gateway.clock import Clock
from gateway.diagnostics.capture_engine import (
    BASELINE,
    COLLECTING,
    STEPS,
    WAITING,
    Action,
    CaptureEngine,
    CaptureOptions,
    Done,
    FinishFunction,
    InvalidStepActionError,
    Next,
    Skip,
)
from gateway.diagnostics.errors import DeviceError
from gateway.diagnostics.snapshots import Snapshot, new_file, utc_text, write_document
from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import ApiError, PanelCore
from gateway.state.model import (
    ConnectionEvent,
    ConnectionState,
    CoreError,
    RawDpsEvent,
    SubscriptionOverflowError,
)
from gateway.state.statesync import Subscription

LOG = logging.getLogger("gateway.panel")

IoRunner = Callable[..., Awaitable[Any]]

UUID4_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
IDLE_LIMIT_S = 30 * 60.0
FINISHED_KEPT = 32
RESULT_LIMIT = 1024 * 1024
PAUSED = "paused_offline"
LANGUAGES = frozenset({"en", "pl"})
ACTIONS = frozenset({"done", "skip", "finish_function", "abort", "resume"})


async def _inline_io(function: Callable[..., Any], *args: Any) -> Any:
    return function(*args)


@dataclass(eq=False)
class CaptureHandle:
    """One session: the engine, its file and the driver's state."""

    capture_id: str
    device_id: str
    engine: CaptureEngine
    result_path: Path
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    paused: bool = False
    collecting: bool = False
    buffer: list[dict[str, Any]] = field(default_factory=list)
    timer: asyncio.Task[None] | None = None
    reader: asyncio.Task[None] | None = None
    subscription: Subscription | None = None
    before_at: str | None = None
    saved: bool = False

    @property
    def finished(self) -> bool:
        return self.engine.finished

    @property
    def status(self) -> str:
        if self.paused and not self.finished:
            return PAUSED
        return self.engine.state


class CaptureRegistry:
    """``capture_id`` -> session; active sessions and at most 32 finished ones (S17)."""

    def __init__(self, diagnostics_dir: Path, kept: int = FINISHED_KEPT) -> None:
        self.diagnostics_dir = diagnostics_dir
        self.kept = kept
        self.sessions: OrderedDict[str, CaptureHandle] = OrderedDict()

    def add(self, handle: CaptureHandle) -> None:
        self.sessions[handle.capture_id] = handle

    def finished(self, handle: CaptureHandle) -> None:
        self.sessions.move_to_end(handle.capture_id)
        done = [key for key, item in self.sessions.items() if item.finished]
        for key in done[: max(0, len(done) - self.kept)]:
            del self.sessions[key]

    def get(self, capture_id: str) -> CaptureHandle:
        if not UUID4_RE.fullmatch(capture_id):
            raise ApiError(404, "not_found")
        handle = self.sessions.get(capture_id)
        if handle is None:
            raise ApiError(404, "not_found")
        return handle

    def active_for(self, device_id: str) -> CaptureHandle | None:
        for handle in self.sessions.values():
            if handle.device_id == device_id and not handle.finished:
                return handle
        return None

    def result_path(self, capture_id: str) -> Path:
        """The file of a session; 404 for an unknown id or a path outside the directory."""
        handle = self.get(capture_id)
        path = handle.result_path
        if path.parent != self.diagnostics_dir or not handle.saved:
            raise ApiError(404, "not_found")
        return path


def _action(name: str, value: Any) -> Action:
    if name == "skip":
        return Skip()
    if name == "finish_function":
        return FinishFunction()
    if value is not None and (isinstance(value, bool) or not isinstance(value, str | int | float)):
        raise ApiError(422, "validation_error", "value")
    return Done(value)


def _read_result(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(RESULT_LIMIT + 1)[:RESULT_LIMIT]


class PanelCaptureDriver:
    """Starts sessions, takes actions and runs their timers (BR7.2-BR7.6)."""

    def __init__(
        self,
        core: PanelCore,
        redaction: RedactionList,
        clock: Clock,
        diagnostics_dir: Path,
        *,
        run_io: IoRunner = _inline_io,
        publish: Callable[[dict[str, Any]], None] | None = None,
        idle_limit_s: float = IDLE_LIMIT_S,
    ) -> None:
        self.core = core
        self.redaction = redaction
        self.clock = clock
        self.registry = CaptureRegistry(diagnostics_dir)
        self.run_io = run_io
        self.publish = publish
        self.idle_limit_s = idle_limit_s
        self._failing: set[asyncio.Task[None]] = set()
        # Devices whose capture start is in progress (reserved before the first await).
        self._starting: set[str] = set()

    # --- public ----------------------------------------------------------------------

    async def start(
        self,
        device_id: str,
        language: str = "en",
        steps: tuple[str, ...] = STEPS,
        *,
        window_s: float | None = None,
        baseline_s: float | None = None,
    ) -> CaptureHandle:
        states = self.core.connection_states()
        if device_id not in states:
            raise ApiError(404, "not_found")
        if device_id in self._starting or self.registry.active_for(device_id) is not None:
            raise ApiError(409, "capture_active")
        if states[device_id] != ConnectionState.ONLINE.value:
            raise ApiError(409, "device_offline")
        self._starting.add(device_id)
        try:
            return await self._start_reserved(
                device_id, language, steps, window_s=window_s, baseline_s=baseline_s
            )
        finally:
            self._starting.discard(device_id)

    async def _start_reserved(
        self,
        device_id: str,
        language: str,
        steps: tuple[str, ...],
        *,
        window_s: float | None,
        baseline_s: float | None,
    ) -> CaptureHandle:
        options = CaptureOptions(device_id, steps)
        if window_s is not None or baseline_s is not None:
            options = CaptureOptions(
                device_id,
                steps,
                window_s=window_s or options.window_s,
                baseline_s=baseline_s or options.baseline_s,
            )
        first = await self._snapshot(device_id)
        now = self.clock.now()
        directory = self.registry.diagnostics_dir
        engine = CaptureEngine(
            options,
            first,
            language=language if language in LANGUAGES else "en",
            session_id=uuid.uuid4().hex,
            started_at=utc_text(now),
            redaction=self.redaction,
        )
        handle = CaptureHandle(
            str(uuid.uuid4()), device_id, engine, new_file(directory, "capture", first.device, now)
        )
        self.registry.add(handle)
        handle.subscription = self.core.subscribe(raw=True)
        handle.reader = self._task(handle, self._read(handle))
        async with handle.lock:
            await self._advance(handle, engine.initial())
        LOG.info("capture started capture_id=%s device=%s", handle.capture_id, device_id)
        return handle

    def get(self, capture_id: str) -> CaptureHandle:
        return self.registry.get(capture_id)

    async def act(self, capture_id: str, name: str, value: Any = None) -> CaptureHandle:
        if name not in ACTIONS:
            raise ApiError(422, "validation_error", "action")
        handle = self.registry.get(capture_id)
        async with handle.lock:
            if handle.finished:
                raise ApiError(409, "invalid_step_action")
            if name == "abort":
                await self._advance(handle, handle.engine.abort())
            elif name == "resume":
                await self._resume(handle)
            elif handle.paused:
                raise ApiError(409, "invalid_step_action")
            else:
                try:
                    step = handle.engine.answer(_action(name, value))
                except InvalidStepActionError:
                    raise ApiError(409, "invalid_step_action") from None
                await self._advance(handle, step)
        self._progress(handle)
        return handle

    async def result(self, capture_id: str) -> bytes:
        path = self.registry.result_path(capture_id)
        try:
            data: bytes = await self.run_io(_read_result, path)
        except OSError:
            raise ApiError(404, "not_found") from None
        return data

    async def stop(self) -> None:
        """Abort every active session with a last write (panel stop, L5)."""
        for handle in list(self.registry.sessions.values()):
            if handle.finished:
                continue
            async with handle.lock:
                if not handle.finished:
                    await self._advance(handle, handle.engine.abort())

    def dto(self, handle: CaptureHandle) -> dict[str, Any]:
        engine = handle.engine
        prompt = engine.current
        total = len(engine.pairs)
        if prompt is not None:
            step = prompt.step
        elif handle.finished and engine.complete:
            step = total
        else:
            step = 0
        current = None
        if prompt is not None and handle.status in (WAITING, COLLECTING, PAUSED):
            current = {
                "function": prompt.function,
                "source": prompt.source,
                "value_index": prompt.value_index,
                "kind": prompt.kind,
                "before_at": handle.before_at,
            }
        return {
            "capture_id": handle.capture_id,
            "device_id": handle.device_id,
            "status": handle.status,
            "step": step,
            "total_steps": total,
            "current": current,
            "complete": engine.complete,
            "size_limit_reached": engine.size_limit_reached,
            "background_dps": list(engine.background),
            "results": [
                {
                    "function": item["function"],
                    "source": item["source"],
                    "status": item["status"],
                    "changed_dps": list(item["changed_dps"]),
                }
                for item in engine.steps
            ],
            "file": str(handle.result_path) if handle.saved else None,
        }

    # --- driving the engine (the lock is held) ---------------------------------------

    async def _advance(self, handle: CaptureHandle, step: Next) -> None:
        engine = handle.engine
        while True:
            if step.save:
                await self._write(handle)
            if engine.finished:
                await self._finish(handle)
                return
            if step.state == BASELINE:
                self._wait(handle, engine.options.baseline_s, self._baseline_done, collect=True)
                return
            if step.snapshot_before:
                snapshot = await self._snapshot_or_pause(handle)
                if snapshot is None:
                    return
                handle.before_at = snapshot.taken_at
                step = engine.sub_step_started(snapshot)
                continue
            if step.state == COLLECTING:
                self._wait(handle, engine.options.window_s, self._window_done, collect=True)
                return
            self._wait(handle, self.idle_limit_s, self._idle, collect=False)
            return

    async def _resume(self, handle: CaptureHandle) -> None:
        if not handle.paused:
            raise ApiError(409, "invalid_step_action")
        states = self.core.connection_states()
        if states.get(handle.device_id) != ConnectionState.ONLINE.value:
            raise ApiError(409, "device_offline")
        try:
            snapshot = await self._snapshot(handle.device_id)
        except CoreError:
            raise ApiError(409, "device_offline") from None
        handle.paused = False
        step = handle.engine.restart(snapshot)
        if step.state == WAITING:
            handle.before_at = snapshot.taken_at
        await self._advance(handle, step)

    async def _baseline_done(self, handle: CaptureHandle, events: list[dict[str, Any]]) -> None:
        after = await self._snapshot_or_pause(handle)
        if after is not None:
            await self._advance(handle, handle.engine.baseline_done(events, after))

    async def _window_done(self, handle: CaptureHandle, events: list[dict[str, Any]]) -> None:
        after = await self._snapshot_or_pause(handle)
        if after is not None:
            await self._advance(handle, handle.engine.window_done(events, after))

    async def _idle(self, handle: CaptureHandle, _: list[dict[str, Any]]) -> None:
        LOG.info("capture idle limit capture_id=%s", handle.capture_id)
        await self._advance(handle, handle.engine.abort())

    async def _pause(self, handle: CaptureHandle) -> None:
        if handle.finished or handle.paused:
            return
        handle.paused = True
        handle.collecting = False
        LOG.info("capture paused offline capture_id=%s", handle.capture_id)
        self._wait(handle, self.idle_limit_s, self._idle, collect=False)
        self._progress(handle)

    async def _finish(self, handle: CaptureHandle) -> None:
        handle.engine.finish(utc_text(self.clock.now()))
        await self._write(handle)
        handle.collecting = False
        if handle.subscription is not None:
            handle.subscription.close()
        current = asyncio.current_task()
        for task in (handle.timer, handle.reader):
            if task is not None and task is not current:
                task.cancel()
        self.registry.finished(handle)
        LOG.info("capture finished capture_id=%s status=%s", handle.capture_id, handle.engine.state)
        self._progress(handle)

    # --- I/O -------------------------------------------------------------------------

    async def _snapshot(self, device_id: str) -> Snapshot:
        raw = await self.core.read_dps(device_id)
        data = {
            "dps": dict(raw.dps),
            "device_hash": raw.device_hash,
            "protocol_version": raw.protocol_version,
        }
        return Snapshot.from_read(data, self.clock.now())

    async def _snapshot_or_pause(self, handle: CaptureHandle) -> Snapshot | None:
        try:
            return await self._snapshot(handle.device_id)
        except CoreError:
            await self._pause(handle)
            return None

    async def _write(self, handle: CaptureHandle) -> None:
        document = handle.engine.document()
        try:
            await self.run_io(write_document, handle.result_path, document, self.redaction)
        except DeviceError:
            LOG.error("capture file not written capture_id=%s", handle.capture_id)
            if not handle.engine.finished:
                handle.engine.abort()
            return
        handle.saved = True

    # --- timers and the stream ---------------------------------------------------------

    def _task(self, handle: CaptureHandle, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.ensure_future(work)
        task.add_done_callback(lambda done: self._done(handle, done))
        return task

    def _done(self, handle: CaptureHandle, task: asyncio.Task[None]) -> None:
        if task.cancelled() or task.exception() is None:
            return
        error = task.exception()
        LOG.error(
            "capture session failed capture_id=%s class=%s",
            handle.capture_id,
            type(error).__name__,
        )
        task = asyncio.ensure_future(self._fail(handle))
        self._failing.add(task)
        task.add_done_callback(self._failing.discard)

    async def _fail(self, handle: CaptureHandle) -> None:
        async with handle.lock:
            if not handle.finished:
                await self._advance(handle, handle.engine.abort())

    def _wait(
        self,
        handle: CaptureHandle,
        seconds: float,
        then: Callable[[CaptureHandle, list[dict[str, Any]]], Awaitable[None]],
        *,
        collect: bool,
    ) -> None:
        handle.buffer = []
        handle.collecting = collect
        previous = handle.timer
        timer: asyncio.Task[None] | None = None

        async def run() -> None:
            await self.clock.sleep(seconds)
            async with handle.lock:
                if handle.timer is not timer or handle.finished:
                    return
                if handle.paused and collect:
                    return
                handle.collecting = False
                events, handle.buffer = handle.buffer, []
                await then(handle, events)
            self._progress(handle)

        timer = self._task(handle, run())
        handle.timer = timer
        if previous is not None and previous is not asyncio.current_task():
            previous.cancel()

    async def _read(self, handle: CaptureHandle) -> None:
        while not handle.finished:
            subscription = handle.subscription
            if subscription is None:
                return
            try:
                async for event in subscription:
                    await self._on_event(handle, event)
            except SubscriptionOverflowError:
                LOG.warning("capture stream overflow capture_id=%s", handle.capture_id)
                handle.subscription = self.core.subscribe(raw=True)
                continue
            return

    async def _on_event(self, handle: CaptureHandle, event: object) -> None:
        if isinstance(event, RawDpsEvent) and event.device_id == handle.device_id:
            if handle.collecting:
                handle.buffer.append({"changed": dict(event.changed), "at": event.at})
            return
        if (
            isinstance(event, ConnectionEvent)
            and event.device_id == handle.device_id
            and event.connection_state is not ConnectionState.ONLINE
        ):
            async with handle.lock:
                await self._pause(handle)

    def _progress(self, handle: CaptureHandle) -> None:
        if self.publish is not None:
            self.publish(self.dto(handle))
