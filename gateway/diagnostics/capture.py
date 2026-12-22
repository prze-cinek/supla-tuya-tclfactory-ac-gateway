"""``gateway capture``: the wizard that collects evidence per function (BR4.1-BR4.4).

1. Preparation: the wizard lists the base state (unit on, Cool, 24 degrees
   C, fan Auto, swing and extras off) and waits for Enter.
2. ``baseline``: ``--baseline`` seconds (30 by default) without user action;
   DPs that change by themselves (in the snapshots or in any monitor event)
   go on the ``background`` list and are left out of every step's changes.
3. Steps (``--steps`` picks a subset): the guided script of
   ``capture_script.py``, run once per source (``--source smart_life``,
   the default, ``remote`` or ``both``). Every sub-step asks for one concrete
   change ("set 23 degrees C", "set the fan to Low", "turn Turbo off"), so
   the target value is known and nothing has to be typed; a typed value
   replaces it when the user set another one. ``setup`` items (switch to
   Heat before the heat setpoints) are only instructions.
4. A sub-step: snapshot before, the prompt, Enter, ``--window`` seconds
   (15 by default) of raw ``monitor`` events, snapshot after, the changed DPs
   without ``background`` and the status ``single_dp``, ``multiple_dps`` or
   ``not_visible_locally``. On/off functions take ``on`` or ``off`` from the
   direction of the change when it is a boolean DP.
5. ``s`` skips a sub-step, ``f`` the rest of the function (a return to the
   base state is still asked for when something was changed), ``q`` ends
   the session. The session file is saved after every sub-step; at 1 MB the
   session ends with what it has (NFR10.9).

Modes (``--mode``): ``discover`` (the steps above), ``verify`` (a script
from the device's profile, ``capture_verify.py``: every value is checked
against the profile; ``--write`` adds the gateway's own writes through the
normal command path, after the device id is typed or ``--confirm``, and
the user says what the unit did) and ``energy`` (unit off, then under load,
with optional readings of a plug-in energy meter; ``energy.py`` names the
DP that follows the power use).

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
    CONFIRMING,
    DEFAULT_BASELINE_S,
    DEFAULT_WINDOW_S,
    MULTI_VALUE,
    SIZE_LIMIT,
    TEMPERATURE,
    Action,
    CaptureEngine,
    CaptureOptions,
    Confirm,
    Done,
    FinishFunction,
    InvalidStepActionError,
    Next,
    Prompt,
    Skip,
    changed_dps,
    parse_temperature,
    step_status,
    switch_direction,
)
from gateway.diagnostics.capture_script import (
    BASE_STATE,
    BASE_TEMPERATURE,
    DEFAULT_ENERGY_LOAD_S,
    DEFAULT_ENERGY_OFF_S,
    DISCOVER,
    ENERGY,
    GATEWAY,
    METER,
    MODES,
    SOURCE_CHOICES,
    SOURCES,
    STEPS,
    VERIFY,
    energy_items,
)
from gateway.diagnostics.capture_verify import functions_of, verify_items
from gateway.diagnostics.client import ReadOnlyAdminClient, WritableAdminClient
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.energy import analyze
from gateway.diagnostics.errors import (
    EXIT_DEVICE,
    EXIT_OK,
    DeviceError,
    NotConfirmed,
    RemoteError,
    UsageError,
)
from gateway.diagnostics.messages import MESSAGES
from gateway.diagnostics.snapshots import Snapshot, new_file, utc_text, write_document
from gateway.profiles.library import DeviceProfile, ProfileLibrary
from gateway.runtime import RuntimePaths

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
    "build_options",
    "changed_dps",
    "check_duration",
    "parse_mode",
    "parse_source",
    "parse_steps",
    "parse_temperature",
    "run_capture",
    "step_status",
    "switch_direction",
]

MIN_WINDOW_S = 5.0
MIN_ENERGY_S = 60.0
VALUE_GROUPS = {
    "mode": "mode",
    "fan_speed": "fan",
    "features.fresh_fan": "fan",
    "swing": "swing",
    "features.louver_vertical": "louver",
    "features.louver_horizontal": "louver",
}
YES, NO = ("y", "t", "yes", "tak"), ("n", "no", "nie")
EVENT_WAIT_S = 1.0
SKIP, FINISH, QUIT = "s", "f", "q"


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


def parse_source(text: str | None) -> tuple[str, ...]:
    """``--source smart_life|remote|both`` (``smart_life`` by default; code 2 otherwise)."""
    choice = (text or "smart_life").strip()
    if choice not in SOURCE_CHOICES:
        raise UsageError("unknown_source", source=choice, allowed=",".join(SOURCE_CHOICES))
    return SOURCE_CHOICES[choice]


def parse_mode(text: str | None) -> str:
    mode = (text or DISCOVER).strip()
    if mode not in MODES:
        raise UsageError("unknown_mode", mode=mode, allowed=",".join(MODES))
    return mode


def device_profile(ctx: CliContext, client: ReadOnlyAdminClient, device_id: str) -> DeviceProfile:
    """The profile of a configured device, from the image and the volume directories."""
    entry = next((d for d in client.list_devices() if d.get("device_id") == device_id), None)
    if entry is None:
        raise DeviceError("capture_no_profile", device=device_id)
    paths = RuntimePaths.from_environment(ctx.environ).core
    library = ProfileLibrary(paths.profiles_dir, paths.volume_profiles)
    try:
        return library.get(str(entry.get("profile_id")))
    except Exception as error:  # an unknown or rejected profile
        raise DeviceError("capture_no_profile", device=device_id) from error


def build_options(
    ctx: CliContext,
    device_id: str,
    *,
    mode: str = DISCOVER,
    source: str | None = None,
    write: bool = False,
    steps: tuple[str, ...] = STEPS,
    window_s: float = DEFAULT_WINDOW_S,
    baseline_s: float = DEFAULT_BASELINE_S,
    energy_off_s: float = DEFAULT_ENERGY_OFF_S,
    energy_load_s: float = DEFAULT_ENERGY_LOAD_S,
    functions: str | None = None,
) -> CaptureOptions:
    """The options of ``gateway capture`` for one mode (the profile is read for verify).

    ``functions`` (verify only, ``--steps``): a comma separated subset of the
    profile's functions.
    """
    if mode == ENERGY:
        for name, seconds in (("--energy-off", energy_off_s), ("--energy-load", energy_load_s)):
            if seconds < MIN_ENERGY_S:
                raise UsageError("too_short", name=name, minimum=int(MIN_ENERGY_S))
        items = energy_items(energy_off_s, energy_load_s)
        return CaptureOptions(
            device_id,
            steps,
            window_s,
            baseline_s,
            sources=("smart_life",),
            mode=ENERGY,
            items=items,
        )
    if mode == VERIFY:
        reading = () if source == "none" else parse_source(source)
        sources = (*reading, GATEWAY) if write else reading
        if not sources:
            raise UsageError("unknown_source", source="none", allowed=",".join(SOURCE_CHOICES))
        profile = device_profile(ctx, ctx.client(), device_id)
        names = [name for name in functions.split(",") if name.strip()] if functions else None
        try:
            items = verify_items(profile, sources, names)
        except ValueError as error:
            allowed = ",".join(functions_of(profile))
            raise UsageError("unknown_functions", functions=str(error), allowed=allowed) from error
        return CaptureOptions(
            device_id,
            steps,
            window_s,
            baseline_s,
            sources=sources,
            mode=VERIFY,
            items=items,
            profile_id=profile.profile_id,
        )
    return CaptureOptions(device_id, steps, window_s, baseline_s, sources=parse_source(source))


def temperature_text(value: float | int, language: str) -> str:
    """``23 °C`` or ``25,5 °C`` (decimal comma in Polish)."""
    number = f"{value:g}"
    return f"{number.replace('.', ',') if language == 'pl' else number} °C"


def check_duration(name: str, seconds: float) -> float:
    if seconds < MIN_WINDOW_S:
        raise UsageError("too_short", name=name, minimum=int(MIN_WINDOW_S))
    return seconds


class CaptureWizard:
    """The CLI driver of one capture session (``CaptureEngine``)."""

    def __init__(
        self,
        ctx: CliContext,
        client: ReadOnlyAdminClient,
        options: CaptureOptions,
        writer: WritableAdminClient | None = None,
    ) -> None:
        self.ctx = ctx
        self.client = client
        self.options = options
        self.writer = writer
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
            self._prepare()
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

    def _prepare(self) -> None:
        """The base state checklist; Enter starts the baseline, ``q`` ends the session."""
        self.ctx.say("capture_prepare")
        base = temperature_text(BASE_TEMPERATURE, self.ctx.t.language)
        for key in BASE_STATE:
            self.ctx.say("capture_prepare_item", text=self.ctx.t(f"guide_{key}", value=base))
        self.ctx.say("capture_rules")
        answer = self.ctx.prompt("capture_ready")
        if answer is None or answer.strip().lower() == QUIT:
            raise SessionEndError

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
            command = self._send(step.write) if step.write is not None else None
            seconds = step.wait_s or self.options.window_s
            self.ctx.say("capture_collecting", seconds=int(seconds))
            events = self._collect(seconds)
            prompt = step.prompt
            following = engine.window_done(events, self._snapshot(), command)
            result = following.collected
            if result is not None and not following.size_limit_reached:
                self.ctx.say(
                    "capture_step_result",
                    function=result.function,
                    source=result.source,
                    status=result.status,
                    dps=",".join(result.changed) or "-",
                )
                if result.verdict is not None and prompt is not None:
                    self.ctx.say(
                        "capture_verdict",
                        function=self.function_label(prompt.function),
                        value=self.value_label(prompt.function, prompt.target),
                        verdict=self.ctx.t(f"verdict_{result.verdict}"),
                    )
            return following
        if step.state == CONFIRMING:
            return engine.answer(self._confirm())
        if step.prompt is None:  # pragma: no cover - waiting_for_user always has a prompt
            raise SessionEndError
        while True:
            try:
                return engine.answer(self._ask(step.prompt))
            except InvalidStepActionError:
                self.ctx.say("capture_bad_value")

    def _send(self, write: tuple[str, Any]) -> dict[str, Any]:
        """A gateway write of the verify mode; a refused command is a result too."""
        function, value = write
        if self.writer is None:  # pragma: no cover - build_options asks for --write
            raise NotConfirmed("not_confirmed")
        try:
            result = self.writer.command(self.options.device_id, {function: value})
        except RemoteError as error:
            result = {"status": "rejected", "reason": error.code}
        self.ctx.say("capture_command_result", status=result.get("status"))
        return result

    def _confirm(self) -> Confirm:
        answer = self.ctx.prompt("capture_confirm_prompt")
        if answer is None or answer.strip().lower() == QUIT:
            raise SessionEndError
        text = answer.strip().lower()
        return Confirm("yes" if text in YES else "no" if text in NO else "unsure")

    def _label(self, key: str, fallback: str) -> str:
        return self.ctx.t(key) if key in MESSAGES[self.ctx.t.language] else fallback

    def function_label(self, function: str) -> str:
        return self._label(f"fn_{function.removeprefix('features.')}", function)

    def value_label(self, function: str, value: Any) -> str:
        if isinstance(value, bool):
            return self.ctx.t("value_on" if value else "value_off")
        if isinstance(value, int | float):
            return temperature_text(value, self.ctx.t.language)
        group = VALUE_GROUPS.get(function)
        return self._label(f"val_{group}_{value}", str(value)) if group else str(value)

    def instruction(self, prompt: Prompt) -> str:
        """The text of the current item, with its labels in the user's language."""
        return self.ctx.t(
            f"guide_{prompt.instruction}",
            value=self.value_label(prompt.function, prompt.target),
            function=self.function_label(prompt.function),
        )

    def _ask(self, prompt: Prompt) -> Action:
        args = {"step": prompt.step, "total": prompt.total_steps}
        if prompt.kind == "setup":
            answer = self.ctx.prompt(
                "capture_setup_prompt", instruction=self.instruction(prompt), **args
            )
        elif prompt.kind == METER:
            answer = self.ctx.prompt(
                "capture_meter_prompt", instruction=self.instruction(prompt), **args
            )
        else:
            source = self.ctx.t(f"source_title_{prompt.source}")
            answer = self.ctx.prompt(
                "capture_guided_prompt",
                source=source,
                instruction=self.instruction(prompt),
                **args,
            )
        if answer is None or answer.strip().lower() == QUIT:
            raise SessionEndError
        answer = answer.strip()
        if answer.lower() == SKIP:
            return Skip()
        if answer.lower() == FINISH and prompt.kind not in ("setup", METER):
            return FinishFunction()
        if prompt.kind in ("value", "temperature", METER) and answer:
            return Done(answer)
        return Done()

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
        if self.options.mode == ENERGY:
            self._energy(engine)

    def _energy(self, engine: CaptureEngine) -> None:
        report = analyze(engine.steps)
        if report is None:
            return
        if report.meter_kwh is not None:
            load = report.meter_window == "load"
            key = "capture_energy_meter" if load else "capture_energy_meter_all"
            self.ctx.say(key, kwh=f"{report.meter_kwh:g}")
        found = [c for c in report.candidates if c.kind != "none"]
        if not found:
            self.ctx.say("capture_energy_none")
        for candidate in found:
            self.ctx.say(
                "capture_energy_summary",
                dp=candidate.dp,
                off=f"{candidate.off.rise:g}",
                load=f"{candidate.load.rise:g}",
                kind=candidate.kind,
            )


def confirm_writes(ctx: CliContext, device_id: str, confirmed: bool) -> None:
    """``--confirm`` or the device id typed at the prompt; else exit 3 (as ``test-write``)."""
    if not confirmed:
        answer = ctx.prompt("confirm_prompt", device=device_id)
        confirmed = answer is not None and answer.strip() == device_id
    if not confirmed:
        ctx.say("not_confirmed")
        raise NotConfirmed("not_confirmed")


def run_capture(ctx: CliContext, options: CaptureOptions, *, confirmed: bool = False) -> int:
    """Entry point of ``gateway capture``."""
    check_duration("--window", options.window_s)
    check_duration("--baseline", options.baseline_s)
    writer = None
    if GATEWAY in options.sources:
        confirm_writes(ctx, options.device_id, confirmed)
        writer = ctx.writable_client(ctx.socket_path)
    return CaptureWizard(ctx, ctx.client(), options, writer).run()
