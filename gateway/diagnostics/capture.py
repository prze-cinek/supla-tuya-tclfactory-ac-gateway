"""``gateway capture``: the wizard that collects evidence per function (BR4.1-BR4.4).

1. ``baseline``: ``--baseline`` seconds (30 by default) without user action;
   DPs that change by themselves (in the snapshots or in any monitor event)
   go on the ``background`` list and are left out of every step's changes.
2. Steps (``--steps`` picks a subset): power, target_temperature, mode,
   fan_speed, swing, turbo, eco, quiet, i_feel, fresh and fresh_fan, each
   with the sub-steps ``remote`` and ``smart_life``.
3. A sub-step: snapshot before, the prompt, Enter, ``--window`` seconds
   (15 by default) of raw ``monitor`` events, snapshot after, the changed DPs
   without ``background`` and the status ``single_dp``, ``multiple_dps`` or
   ``not_visible_locally``. Multi-value functions (mode, fan_speed, swing,
   fresh_fan) repeat the sub-step for every value: the user types the model
   name of the value set (``targetValue``); an empty name ends the step.
   ``target_temperature`` asks for the number in degrees C; on/off functions
   derive ``on`` or ``off`` from the direction of the change.
4. ``s`` skips a sub-step, ``q`` ends the session. The session file is saved
   after every sub-step; at 1 MB the session ends with what it has
   (NFR10.9).

The session model lives in ``gateway/diagnostics/capture_engine.py`` (U7 E8,
BR7.6), shared with the panel; ``CaptureWizard`` is its CLI driver: it reads
through C5 (``read_dps`` and ``monitor``), asks with ``CliContext.prompt``,
writes the file and prints the texts. It never writes to the device. Time
comes from the injected clock (PD-U3-5), so tests do not wait.
"""

from __future__ import annotations

import uuid
from typing import Any

from gateway.diagnostics.capture_engine import (
    CAPTURE_FORMAT,
    CAPTURE_KIND,
    DEFAULT_BASELINE_S,
    DEFAULT_WINDOW_S,
    MULTI_VALUE,
    SIZE_LIMIT,
    SOURCES,
    STEPS,
    TEMPERATURE,
    Action,
    CaptureEngine,
    CaptureOptions,
    Done,
    FinishFunction,
    Next,
    Prompt,
    Skip,
    changed_dps,
    parse_temperature,
    step_status,
    switch_direction,
)
from gateway.diagnostics.client import ReadOnlyAdminClient
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_DEVICE, EXIT_OK, UsageError
from gateway.diagnostics.snapshots import Snapshot, new_file, utc_text, write_document

__all__ = [
    "CAPTURE_FORMAT",
    "CAPTURE_KIND",
    "DEFAULT_BASELINE_S",
    "DEFAULT_WINDOW_S",
    "MULTI_VALUE",
    "SIZE_LIMIT",
    "SOURCES",
    "STEPS",
    "TEMPERATURE",
    "CaptureOptions",
    "CaptureWizard",
    "SessionEndError",
    "changed_dps",
    "check_duration",
    "parse_steps",
    "parse_temperature",
    "run_capture",
    "step_status",
    "switch_direction",
]

EXAMPLES = {"mode": "cool", "fan_speed": "low", "swing": "vertical", "fresh_fan": "low"}
MIN_WINDOW_S = 5.0
EVENT_WAIT_S = 1.0
SKIP, QUIT = "s", "q"


class SessionEndError(Exception):
    """``q``, the end of input or the size limit: end the session and keep what it has."""


def parse_steps(text: str | None) -> tuple[str, ...]:
    """``--steps power,mode``; every name must be a known step (code 2 otherwise)."""
    if not text:
        return STEPS
    chosen = tuple(name.strip() for name in text.split(",") if name.strip())
    unknown = [name for name in chosen if name not in STEPS]
    if unknown or not chosen:
        raise UsageError("unknown_steps", steps=",".join(unknown) or text, allowed=",".join(STEPS))
    return chosen


def check_duration(name: str, seconds: float) -> float:
    if seconds < MIN_WINDOW_S:
        raise UsageError("too_short", name=name, minimum=int(MIN_WINDOW_S))
    return seconds


class CaptureWizard:
    """The CLI driver of one capture session (``CaptureEngine``)."""

    def __init__(
        self, ctx: CliContext, client: ReadOnlyAdminClient, options: CaptureOptions
    ) -> None:
        self.ctx = ctx
        self.client = client
        self.options = options
        self.engine: CaptureEngine | None = None
        self.path = ctx.diagnostics_dir / "pending.json"

    # --- reading ------------------------------------------------------------------

    def _snapshot(self) -> Snapshot:
        return Snapshot.from_read(self.client.read_dps(self.options.device_id), self.ctx.now())

    def _collect(self, seconds: float) -> list[dict[str, Any]]:
        """Raw ``monitor`` events for ``seconds`` of the injected clock."""
        events: list[dict[str, Any]] = []
        clock = self.ctx.clock
        deadline = clock.monotonic() + seconds
        with self.client.monitor(self.options.device_id) as stream:
            while (remaining := deadline - clock.monotonic()) > 0:
                event = stream.next_event(min(remaining, EVENT_WAIT_S))
                if event is not None and event.get("kind") == "raw_dps":
                    events.append(
                        {"changed": dict(event.get("changed", {})), "at": event.get("at")}
                    )
        return events

    # --- the session ---------------------------------------------------------------

    def run(self) -> int:
        first = self._snapshot()
        now = self.ctx.now()
        self.path = new_file(self.ctx.diagnostics_dir, CAPTURE_KIND, first.device, now)
        engine = CaptureEngine(
            self.options,
            first,
            language=self.ctx.t.language,
            session_id=uuid.uuid4().hex,
            started_at=utc_text(now),
            redaction=self.ctx.redaction,
        )
        self.engine = engine
        code = EXIT_OK
        try:
            self._drive(engine, engine.initial())
        except SessionEndError:
            self.ctx.say("capture_quit")
        except KeyboardInterrupt:
            self.ctx.say("interrupted")
            code = EXIT_DEVICE
        finally:
            if not engine.finished:
                engine.abort()
            engine.finish(utc_text(self.ctx.now()))
            self._write(engine)
        self._summary(engine)
        self.ctx.say("saved", path=str(self.path))
        return code

    def _drive(self, engine: CaptureEngine, step: Next) -> None:
        while True:
            if step.save:
                self._write(engine)
            if step.size_limit_reached:
                self.ctx.say("capture_size_limit", limit=self.options.size_limit)
                raise SessionEndError
            if engine.finished:
                return
            step = self._next(engine, step)

    def _next(self, engine: CaptureEngine, step: Next) -> Next:
        if step.state == "baseline":
            self.ctx.say("capture_baseline", seconds=int(self.options.baseline_s))
            events = self._collect(self.options.baseline_s)
            following = engine.baseline_done(events, self._snapshot())
            self.ctx.say("capture_background", dps=",".join(engine.background) or "-")
            return following
        if step.snapshot_before:
            return engine.sub_step_started(self._snapshot())
        if step.state == "collecting":
            self.ctx.say("capture_collecting", seconds=int(self.options.window_s))
            events = self._collect(self.options.window_s)
            following = engine.window_done(events, self._snapshot())
            result = following.collected
            if result is not None and not following.size_limit_reached:
                self.ctx.say(
                    "capture_step_result",
                    function=result.function,
                    source=result.source,
                    status=result.status,
                    dps=",".join(result.changed) or "-",
                )
            return following
        if step.prompt is None:  # pragma: no cover - waiting_for_user always has a prompt
            raise SessionEndError
        return engine.answer(self._ask(step.prompt))

    def _ask(self, prompt: Prompt) -> Action:
        label = self.ctx.t(f"source_{prompt.source}")
        if prompt.kind == "temperature":
            key, args = "capture_temperature_prompt", {"source": label}
        elif prompt.kind == "value":
            key = "capture_value_prompt"
            args = {
                "function": prompt.function,
                "source": label,
                "example": EXAMPLES[prompt.function],
            }
        else:
            key, args = "capture_change_prompt", {"function": prompt.function, "source": label}
        answer = self.ctx.prompt(key, **args)
        if answer is None or answer.strip().lower() == QUIT:
            raise SessionEndError
        answer = answer.strip()
        if answer.lower() == SKIP or (prompt.kind == "temperature" and not answer):
            return Skip()
        if prompt.kind == "value" and not answer:
            return FinishFunction()
        return Done(answer)

    # --- the file --------------------------------------------------------------------

    def _write(self, engine: CaptureEngine) -> None:
        write_document(self.path, engine.document(), self.ctx.redaction)

    def _summary(self, engine: CaptureEngine) -> None:
        by_status: dict[str, list[str]] = {}
        for step in engine.steps:
            names = by_status.setdefault(step["status"], [])
            if step["function"] not in names:
                names.append(step["function"])
        self.ctx.say("capture_summary")
        for status, names in by_status.items():
            self.ctx.say("capture_summary_line", status=status, functions=", ".join(names))


def run_capture(ctx: CliContext, options: CaptureOptions) -> int:
    """Entry point of ``gateway capture``."""
    check_duration("--window", options.window_s)
    check_duration("--baseline", options.baseline_s)
    return CaptureWizard(ctx, ctx.client(), options).run()
