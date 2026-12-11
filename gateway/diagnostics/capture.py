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

The wizard only reads (``read_dps`` and ``monitor``); it never writes to the
device. Time comes from the injected clock (PD-U3-5), so tests do not wait.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from gateway.diagnostics.client import ReadOnlyAdminClient
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_DEVICE, EXIT_OK, UsageError
from gateway.diagnostics.snapshots import (
    Snapshot,
    diff_dps,
    encode_document,
    new_file,
    same_dp_value,
    utc_text,
    write_document,
)

STEPS = (
    "power",
    "target_temperature",
    "mode",
    "fan_speed",
    "swing",
    "turbo",
    "eco",
    "quiet",
    "i_feel",
    "fresh",
    "fresh_fan",
)
MULTI_VALUE = frozenset({"mode", "fan_speed", "swing", "fresh_fan"})
TEMPERATURE = "target_temperature"
SOURCES = ("remote", "smart_life")
EXAMPLES = {"mode": "cool", "fan_speed": "low", "swing": "vertical", "fresh_fan": "low"}
DEFAULT_WINDOW_S = 15.0
DEFAULT_BASELINE_S = 30.0
MIN_WINDOW_S = 5.0
SIZE_LIMIT = 1024 * 1024
EVENT_WAIT_S = 1.0
SKIP, QUIT = "s", "q"
CAPTURE_KIND = "capture"
CAPTURE_FORMAT = 1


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


def step_status(changed: Mapping[str, Any]) -> str:
    """BR4.3: no DP, one DP or several DPs changed (background already removed)."""
    if not changed:
        return "not_visible_locally"
    return "single_dp" if len(changed) == 1 else "multiple_dps"


def changed_dps(
    before: Snapshot,
    after: Snapshot,
    events: Sequence[Mapping[str, Any]],
    background: Iterable[str],
) -> dict[str, dict[str, Any]]:
    """DPs that changed in a sub-step, with their values before and after (BR4.2).

    The snapshot diff decides; a DP seen only in the events (it changed and
    the after snapshot missed it) counts with its last event value.
    """
    ignored = set(background)
    diff = diff_dps(before.dps, after.dps)
    result: dict[str, dict[str, Any]] = {
        dp: {"before": old, "after": new} for dp, (old, new) in diff.changed.items()
    }
    for dp, value in diff.added.items():
        result[dp] = {"before": None, "after": value}
    last: dict[str, Any] = {}
    for event in events:
        last.update({str(dp): value for dp, value in dict(event.get("changed", {})).items()})
    for dp, value in last.items():
        if dp not in result and not same_dp_value(before.dps.get(dp), value):
            result[dp] = {"before": before.dps.get(dp), "after": value}
    return {dp: result[dp] for dp in sorted(result, key=_dp_key) if dp not in ignored}


def _dp_key(dp: str) -> tuple[int, str]:
    return (int(dp), dp) if dp.isdigit() else (1 << 30, dp)


def switch_direction(changed: Mapping[str, Mapping[str, Any]]) -> str | None:
    """``on`` or ``off`` from the boolean DPs that changed; ``None`` when unclear."""
    directions = {
        bool(change["after"])
        for change in changed.values()
        if isinstance(change.get("after"), bool) and isinstance(change.get("before"), bool)
    }
    if len(directions) != 1:
        return None
    return "on" if directions.pop() else "off"


def parse_temperature(text: str) -> float | int | str:
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        return text
    return int(value) if value.is_integer() else value


@dataclass(frozen=True)
class CaptureOptions:
    device_id: str
    steps: tuple[str, ...] = STEPS
    window_s: float = DEFAULT_WINDOW_S
    baseline_s: float = DEFAULT_BASELINE_S
    size_limit: int = SIZE_LIMIT


class CaptureWizard:
    """One capture session (entities.md ``CaptureSession``)."""

    def __init__(
        self, ctx: CliContext, client: ReadOnlyAdminClient, options: CaptureOptions
    ) -> None:
        self.ctx = ctx
        self.client = client
        self.options = options
        self.background: list[str] = []
        self.document: dict[str, Any] = {}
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
        self.document = {
            "kind": CAPTURE_KIND,
            "format": CAPTURE_FORMAT,
            "session_id": uuid.uuid4().hex,
            "device": first.device,
            "language": self.ctx.t.language,
            "started_at": utc_text(now),
            "finished_at": None,
            "complete": False,
            "protocol_version": first.protocol_version,
            "window_s": self.options.window_s,
            "baseline_s": self.options.baseline_s,
            "background_dps": [],
            "baseline": None,
            "steps": [],
        }
        code = EXIT_OK
        try:
            self._baseline(first)
            for function in self.options.steps:
                for source in SOURCES:
                    self._step(function, source)
            self.document["complete"] = True
        except SessionEndError:
            self.ctx.say("capture_quit")
        except KeyboardInterrupt:
            self.ctx.say("interrupted")
            code = EXIT_DEVICE
        finally:
            self.document["finished_at"] = utc_text(self.ctx.now())
            self._save(final=True)
        self._summary()
        self.ctx.say("saved", path=str(self.path))
        return code

    def _baseline(self, before: Snapshot) -> None:
        self.ctx.say("capture_baseline", seconds=int(self.options.baseline_s))
        events = self._collect(self.options.baseline_s)
        after = self._snapshot()
        changed = changed_dps(before, after, events, ())
        reported = {str(dp) for event in events for dp in event.get("changed", {})}
        self.background = sorted(set(changed) | reported, key=_dp_key)
        self.document["background_dps"] = self.background
        self.document["baseline"] = {
            "before": before.to_dict(),
            "after": after.to_dict(),
            "events": events,
        }
        self.ctx.say("capture_background", dps=",".join(self.background) or "-")
        self._save()

    def _step(self, function: str, source: str) -> None:
        if function in MULTI_VALUE:
            while self._sub_step(function, source, ask_value=True):
                pass
            return
        self._sub_step(function, source, ask_value=False)

    def _prompt(self, function: str, source: str, ask_value: bool) -> str:
        label = self.ctx.t(f"source_{source}")
        if function == TEMPERATURE:
            key, args = "capture_temperature_prompt", {"source": label}
        elif ask_value:
            key = "capture_value_prompt"
            args = {"function": function, "source": label, "example": EXAMPLES[function]}
        else:
            key, args = "capture_change_prompt", {"function": function, "source": label}
        answer = self.ctx.prompt(key, **args)
        if answer is None or answer.strip().lower() == QUIT:
            raise SessionEndError
        return answer.strip()

    def _sub_step(self, function: str, source: str, *, ask_value: bool) -> bool:
        """One sub-step; ``True`` when a multi-value step asks for the next value."""
        before = self._snapshot()
        answer = self._prompt(function, source, ask_value)
        if answer.lower() == SKIP or (function == TEMPERATURE and not answer):
            self._record(function, source, before, None, {}, None, "skipped", [])
            return False
        if ask_value and not answer:
            return False
        self.ctx.say("capture_collecting", seconds=int(self.options.window_s))
        events = self._collect(self.options.window_s)
        after = self._snapshot()
        changed = changed_dps(before, after, events, self.background)
        if function == TEMPERATURE:
            target: Any = parse_temperature(answer)
        elif ask_value:
            target = answer
        else:
            target = switch_direction(changed)
        status = step_status(changed)
        self._record(function, source, before, after, changed, target, status, events)
        self.ctx.say(
            "capture_step_result",
            function=function,
            source=source,
            status=status,
            dps=",".join(changed) or "-",
        )
        return ask_value

    def _record(
        self,
        function: str,
        source: str,
        before: Snapshot,
        after: Snapshot | None,
        changed: dict[str, dict[str, Any]],
        target: Any,
        status: str,
        events: list[dict[str, Any]],
    ) -> None:
        self.document["steps"].append(
            {
                "function": function,
                "source": source,
                "target_value": target,
                "status": status,
                "before": before.to_dict(),
                "after": after.to_dict() if after is not None else None,
                "changed_dps": changed,
                "events": events,
            }
        )
        self._save()

    # --- the file --------------------------------------------------------------------

    def _save(self, *, final: bool = False) -> None:
        """Save the session; over the size limit drop the newest details and end it."""
        limit = self.options.size_limit
        over = len(encode_document(self.document, self.ctx.redaction)) > limit
        if over:
            self._shrink(limit)
        write_document(self.path, self.document, self.ctx.redaction)
        if over and not final:
            self.ctx.say("capture_size_limit", limit=limit)
            raise SessionEndError

    def _shrink(self, limit: int) -> None:
        self.document["size_limit_reached"] = True
        self.document["complete"] = False
        steps: list[dict[str, Any]] = self.document["steps"]
        if steps:
            steps[-1]["events"] = []
        baseline = self.document.get("baseline")
        while len(encode_document(self.document, self.ctx.redaction)) > limit:
            if steps:
                steps.pop()
            elif isinstance(baseline, dict) and baseline.get("events"):
                baseline["events"] = []
            else:
                break

    def _summary(self) -> None:
        by_status: dict[str, list[str]] = {}
        for step in self.document["steps"]:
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
