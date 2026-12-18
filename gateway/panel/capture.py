"""``PanelCaptureDriver`` (asyncio driver of the capture engine E8) and ``CaptureRegistry`` (S17).

The engine (``gateway/diagnostics/capture_engine.py``) is the session model
shared with ``gateway capture``; this driver feeds it on the panel's loop:

- snapshots through C7 ``read_dps`` and raw events through
  ``subscribe(raw=True)`` filtered by device; the only write is the
  gateway source of the verify mode (``write: true`` in the start
  request, the user's choice in the panel): the normal command path
  (``submit_command`` with source ``panel``, so a function without
  write evidence is refused there) and ``wait_result`` when the window ends;
  the user then confirms what the unit did (``confirm``);
- modes: ``discover`` (the guided script), ``verify`` (the script from the
  device's profile, ``capture_verify.py``) and ``energy`` (off and load
  windows with meter readings; the finished session has an ``energy``
  report from ``energy.py``);
- ``proposal``: a finished session compared with the device's profile
  (``propose-profile --base`` on this one session): the findings and the
  merged profile as YAML for review; nothing is written to the profiles;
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from gateway.clock import Clock
from gateway.diagnostics.capture_engine import (
    BASELINE,
    COLLECTING,
    CONFIRM_ANSWERS,
    CONFIRMING,
    WAITING,
    Action,
    CaptureEngine,
    CaptureOptions,
    Confirm,
    Done,
    FinishFunction,
    InvalidStepActionError,
    Next,
    Skip,
)
from gateway.diagnostics.capture_script import (
    DEFAULT_ENERGY_LOAD_S,
    DEFAULT_ENERGY_OFF_S,
    DEFAULT_SOURCES,
    DISCOVER,
    ENERGY,
    GATEWAY,
    MODES,
    SOURCE_CHOICES,
    STEPS,
    VERIFY,
    energy_items,
)
from gateway.diagnostics.capture_verify import verify_items
from gateway.diagnostics.energy import analyze
from gateway.diagnostics.errors import DeviceError
from gateway.diagnostics.proposal import (
    ProposalBuilder,
    compare_with_base,
    evidence_from,
    render_yaml,
)
from gateway.diagnostics.snapshots import Snapshot, new_file, utc_text, write_document
from gateway.diagnostics.validate import profile_issues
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
ACTIONS = frozenset({"done", "skip", "finish_function", "confirm", "abort", "resume"})
RESULT_WAIT_S = 5.0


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
    command: dict[str, Any] | None = None
    """The gateway write of the current verify item: ``command_id`` or the refusal."""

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


def source_choice(value: Any) -> tuple[str, ...]:
    """``source`` of the start request: ``smart_life`` (default), ``remote`` or ``both``."""
    if value is None:
        return DEFAULT_SOURCES
    if not isinstance(value, str) or value not in SOURCE_CHOICES:
        raise ApiError(422, "validation_error", "source")
    return SOURCE_CHOICES[value]


MAX_FUNCTIONS = 64


def function_choice(value: Any, mode: str) -> tuple[str, ...] | None:
    """``functions`` of the start request: function names (verify) or step names (discover)."""
    if value is None:
        return None
    if (
        mode not in (VERIFY, DISCOVER)
        or not isinstance(value, list)
        or not value
        or len(value) > MAX_FUNCTIONS
        or not all(isinstance(item, str) and 0 < len(item) <= 64 for item in value)
    ):
        raise ApiError(422, "validation_error", "functions")
    return tuple(value)


def mode_choice(value: Any) -> str:
    """``mode`` of the start request: ``discover`` (default), ``verify`` or ``energy``."""
    if value is None:
        return DISCOVER
    if not isinstance(value, str) or value not in MODES:
        raise ApiError(422, "validation_error", "mode")
    return value


def _action(name: str, value: Any) -> Action:
    if name == "skip":
        return Skip()
    if name == "finish_function":
        return FinishFunction()
    if name == "confirm":
        if value not in CONFIRM_ANSWERS:
            raise ApiError(422, "validation_error", "value")
        return Confirm(str(value))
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
        sources: tuple[str, ...] = DEFAULT_SOURCES,
        window_s: float | None = None,
        baseline_s: float | None = None,
        mode: str = DISCOVER,
        write: bool = False,
        energy_s: tuple[float, float] = (DEFAULT_ENERGY_OFF_S, DEFAULT_ENERGY_LOAD_S),
        functions: tuple[str, ...] | None = None,
    ) -> CaptureHandle:
        states = self.core.connection_states()
        if device_id not in states:
            raise ApiError(404, "not_found")
        if device_id in self._starting or self.registry.active_for(device_id) is not None:
            raise ApiError(409, "capture_active")
        if states[device_id] != ConnectionState.ONLINE.value:
            raise ApiError(409, "device_offline")
        options = self.options(device_id, steps, sources, mode, write, energy_s, functions)
        if window_s is not None or baseline_s is not None:
            options = replace(
                options,
                window_s=window_s or options.window_s,
                baseline_s=baseline_s or options.baseline_s,
            )
        self._starting.add(device_id)
        try:
            return await self._start_reserved(device_id, language, options)
        finally:
            self._starting.discard(device_id)

    def profile_id(self, device_id: str) -> str | None:
        """The profile of a configured device whose profile the library has."""
        library = self.core.library
        entry = next((d for d in self.core.list_devices() if d.device_id == device_id), None)
        if library is None or entry is None:
            return None
        try:
            library.get(entry.profile_id)
        except Exception:  # an unknown or rejected profile
            return None
        return entry.profile_id

    def options(
        self,
        device_id: str,
        steps: tuple[str, ...],
        sources: tuple[str, ...],
        mode: str,
        write: bool,
        energy_s: tuple[float, float],
        functions: tuple[str, ...] | None = None,
    ) -> CaptureOptions:
        """The session options of one mode; verify needs a profile (422 ``no_profile``).

        ``functions`` (verify only) limits the script; 422 ``functions`` when a
        name is not in the profile or nothing settable is left.
        """
        if mode == ENERGY:
            items = energy_items(*energy_s)
            return CaptureOptions(
                device_id, steps, sources=("smart_life",), mode=ENERGY, items=items
            )
        if mode == VERIFY:
            profile_id = self.profile_id(device_id)
            if profile_id is None or self.core.library is None:
                raise ApiError(422, "validation_error", "no_profile")
            chosen = (*sources, GATEWAY) if write else sources
            if not chosen:
                raise ApiError(422, "validation_error", "source")
            try:
                items = verify_items(self.core.library.get(profile_id), chosen, functions)
            except ValueError as error:
                raise ApiError(422, "validation_error", "functions") from error
            return CaptureOptions(
                device_id, steps, sources=chosen, mode=VERIFY, items=items, profile_id=profile_id
            )
        if functions is not None:
            # discover: only these steps of the script (e.g. the hypotheses of the profile)
            unknown = set(functions).difference(STEPS)
            if unknown:
                raise ApiError(422, "validation_error", "functions")
            steps = tuple(step for step in STEPS if step in functions)
        return CaptureOptions(device_id, steps, sources=sources)

    async def _start_reserved(
        self, device_id: str, language: str, options: CaptureOptions
    ) -> CaptureHandle:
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
                action = _action(name, value)
                try:
                    step = handle.engine.answer(action)
                except InvalidStepActionError:
                    raise ApiError(409, "invalid_step_action") from None
                await self._advance(handle, step)
        self._progress(handle)
        return handle

    def proposal(self, capture_id: str) -> dict[str, Any]:
        """The finished session against the device's profile (``propose-profile --base``)."""
        handle = self.registry.get(capture_id)
        if not handle.finished:
            raise ApiError(409, "invalid_step_action")
        evidence = evidence_from([("session", handle.engine.document())])
        proposal = ProposalBuilder(evidence, {}).build()
        library = self.core.library
        profile_id = self.profile_id(handle.device_id)
        base = None
        if library is not None and profile_id is not None:
            profile = library.get(profile_id)
            base = None if profile.diagnostic_only else profile.document
        terms = library.forbidden_terms if library is not None else ()
        source = handle.result_path.name
        if base is not None:
            comparison, text = compare_with_base(base, evidence, proposal, [source])
            findings = [finding.to_dict() for finding in comparison.ordered()]
            name = str(base["profile"]["id"])
        else:
            name = "proposal-" + re.sub(r"[^A-Za-z0-9-]", "-", handle.device_id)
            text = render_yaml({"id": name}, proposal, [source])
            findings = [
                {"kind": "new_function", "function": key, "values": [], "detail": ""}
                for key, entry in proposal.datapoints.items()
                if entry.get("dp") or entry.get("dps")
            ]
        _, issues = profile_issues(yaml.safe_load(text), None, terms)
        return {
            "capture_id": capture_id,
            "base_profile_id": name if base is not None else None,
            "profile_id": name,
            "findings": findings,
            "issues": [issue.render() for issue in issues],
            "yaml": self.redaction.redact(text),
        }

    def evidence_for(self, device_id: str) -> dict[str, dict[str, Any]]:
        """Functions seen in the finished sessions of a device (the new-device checklist).

        ``function`` -> ``{"confidence", "dps", "capture_id"}`` with the best
        confidence over the sessions; a later session wins a tie. In memory
        only: the registry keeps the last 32 finished sessions.
        """
        order = ("device_confirmed_change", "device_schema", "device_read")
        found: dict[str, dict[str, Any]] = {}
        for handle in self.registry.sessions.values():
            if handle.device_id != device_id or not handle.finished:
                continue
            evidence = evidence_from([("session", handle.engine.document())])
            proposal = ProposalBuilder(evidence, {}).build()
            for name, entry in proposal.datapoints.items():
                dps = [str(dp) for dp in entry.get("dps") or [entry.get("dp")] if dp is not None]
                if not dps:
                    continue
                confidence = str(entry.get("confidence", "unverified"))
                rank = order.index(confidence) if confidence in order else len(order)
                known = found.get(name)
                if known is not None and known["rank"] < rank:
                    continue
                found[name] = {
                    "confidence": confidence,
                    "dps": dps,
                    "capture_id": handle.capture_id,
                    "rank": rank,
                }
        return {
            name: {key: value for key, value in item.items() if key != "rank"}
            for name, item in found.items()
        }

    def finished_for(self, device_id: str) -> list[dict[str, Any]]:
        """The finished sessions of a device, the newest first."""
        return [
            {
                "capture_id": handle.capture_id,
                "mode": handle.engine.options.mode,
                "status": handle.status,
                "complete": handle.engine.complete,
            }
            for handle in reversed(self.registry.sessions.values())
            if handle.device_id == device_id and handle.finished
        ]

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
        total = len(engine.items)
        if prompt is not None:
            step = prompt.step
        elif handle.finished and engine.complete:
            step = total
        else:
            step = 0
        current = None
        if prompt is not None and handle.status in (WAITING, COLLECTING, CONFIRMING, PAUSED):
            current = {
                "function": prompt.function,
                "source": prompt.source,
                "value_index": prompt.value_index,
                "kind": prompt.kind,
                "target": prompt.target,
                "instruction": prompt.instruction,
                "restore": prompt.restore,
                "write": prompt.write,
                "wait_s": prompt.wait_s or engine.options.window_s,
                "command_status": (handle.command or {}).get("status"),
                "before_at": handle.before_at,
            }
        return {
            "capture_id": handle.capture_id,
            "device_id": handle.device_id,
            "status": handle.status,
            "mode": engine.options.mode,
            "profile_id": engine.options.profile_id,
            "sources": list(engine.options.sources),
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
                    "target": item.get("target_value"),
                    "verdict": item.get("verdict"),
                    "user_confirmed": item.get("user_confirmed"),
                }
                for item in engine.steps
            ],
            "energy": self._energy(handle),
            "file": str(handle.result_path) if handle.saved else None,
        }

    @staticmethod
    def _energy(handle: CaptureHandle) -> dict[str, Any] | None:
        if handle.engine.options.mode != ENERGY or not handle.finished:
            return None
        report = analyze(handle.engine.steps)
        return None if report is None else report.to_dict()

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
                if step.write is not None:
                    handle.command = await self._send(handle, *step.write)
                seconds = step.wait_s or engine.options.window_s
                self._wait(handle, seconds, self._window_done, collect=True)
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

    async def _send(self, handle: CaptureHandle, function: str, value: Any) -> dict[str, Any]:
        """The gateway write of a verify item; a refusal is a result, not a failure."""
        try:
            command_id = await self.core.submit_command(
                handle.device_id, {function: value}, "panel"
            )
        except CoreError as error:
            code = error.code
            LOG.info("capture write refused capture_id=%s code=%s", handle.capture_id, code)
            return {"status": "rejected", "reason": code}
        LOG.warning(
            "capture write sent capture_id=%s function=%s source=panel", handle.capture_id, function
        )
        return {"command_id": command_id, "status": "sent"}

    async def _command_result(self, handle: CaptureHandle) -> dict[str, Any] | None:
        command, handle.command = handle.command, None
        if command is None or "command_id" not in command:
            return command
        try:
            result = await self.core.wait_result(command["command_id"], RESULT_WAIT_S)
        except CoreError:
            return {**command, "status": "timeout"}
        return {**command, "status": result.status.value, "reason": result.reason}

    async def _window_done(self, handle: CaptureHandle, events: list[dict[str, Any]]) -> None:
        command = await self._command_result(handle)
        if command is not None:
            handle.command = command
        after = await self._snapshot_or_pause(handle)
        if after is not None:
            await self._advance(handle, handle.engine.window_done(events, after, command))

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
