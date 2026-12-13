"""Capture session engine shared by ``gateway capture`` and the panel (U7 E8, BR7.2-BR7.6).

The engine is a pure state machine: no clock, no device I/O, no prompts and
no file writes. A driver feeds it events and does what the returned ``Next``
asks for:

- ``baseline``: wait ``wait_s`` (30 s), collect raw events, take the after
  snapshot and call ``baseline_done``.
- ``snapshot_before``: take the before snapshot of the next sub-step and
  call ``sub_step_started``.
- ``waiting_for_user``: show ``prompt`` and call ``answer`` with ``Done``,
  ``Skip`` or ``FinishFunction`` (or ``abort``).
- ``collecting``: wait ``wait_s`` (15 s), collect raw events, take the after
  snapshot and call ``window_done``.
- ``save``: write ``document()`` now (``write_document``); ``completed`` and
  ``aborted`` end the session, and the driver calls ``finish(at)`` before the
  last write.

The steps, the sub-steps ``remote`` and ``smart_life``, the value loop of
multi-value functions, the statuses and the file format (``kind: capture``,
``format: 1``) are the model of U3 (BR4.1-BR4.4 of U3). A save that would
pass ``size_limit`` (1 MB) drops the newest details, sets
``size_limit_reached`` and ``complete: false`` and ends the session
(``Next.size_limit_reached``). An action that does not fit the state raises
``InvalidStepActionError`` and changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from gateway.diagnostics.snapshots import Snapshot, diff_dps, encode_document, same_dp_value
from gateway.observability.redaction import RedactionList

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
DEFAULT_WINDOW_S = 15.0
DEFAULT_BASELINE_S = 30.0
SIZE_LIMIT = 1024 * 1024
CAPTURE_KIND = "capture"
CAPTURE_FORMAT = 1

BASELINE = "baseline"
WAITING = "waiting_for_user"
COLLECTING = "collecting"
COMPLETED = "completed"
ABORTED = "aborted"
TERMINAL = frozenset({COMPLETED, ABORTED})
SKIPPED = "skipped"


class InvalidStepActionError(Exception):
    """The action does not fit the session state (C4 409 ``invalid_step_action``)."""

    code = "invalid_step_action"


# --- pure helpers of a sub-step (moved from capture.py, unchanged) ----------------------


def step_status(changed: Mapping[str, Any]) -> str:
    """BR4.3: no DP, one DP or several DPs changed (background already removed)."""
    if not changed:
        return "not_visible_locally"
    return "single_dp" if len(changed) == 1 else "multiple_dps"


def dp_key(dp: str) -> tuple[int, str]:
    return (int(dp), dp) if dp.isdigit() else (1 << 30, dp)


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
    return {dp: result[dp] for dp in sorted(result, key=dp_key) if dp not in ignored}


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


# --- inputs and outputs of the engine ------------------------------------------------


@dataclass(frozen=True)
class CaptureOptions:
    device_id: str
    steps: tuple[str, ...] = STEPS
    window_s: float = DEFAULT_WINDOW_S
    baseline_s: float = DEFAULT_BASELINE_S
    size_limit: int = SIZE_LIMIT


@dataclass(frozen=True)
class Done:
    """The user changed the function; ``value`` for multi-value functions and temperature."""

    value: str | int | float | None = None


@dataclass(frozen=True)
class Skip:
    """Skip this sub-step (CLI ``s``); it is recorded as ``skipped``."""


@dataclass(frozen=True)
class FinishFunction:
    """No more values of a multi-value function (CLI: an empty value name)."""


Action = Done | Skip | FinishFunction


@dataclass(frozen=True)
class Prompt:
    """What the user is asked to do now; ``step`` of ``total_steps`` counts function x source."""

    function: str
    source: str
    value_index: int
    step: int
    total_steps: int

    @property
    def kind(self) -> str:
        """``temperature`` (a number in C), ``value`` (a value name) or ``change``."""
        if self.function == TEMPERATURE:
            return "temperature"
        return "value" if self.function in MULTI_VALUE else "change"


@dataclass(frozen=True)
class StepResult:
    """Summary of the sub-step just collected (the CLI prints it)."""

    function: str
    source: str
    status: str
    changed: tuple[str, ...]


@dataclass(frozen=True)
class Next:
    """What the driver does next (module docstring)."""

    state: str
    prompt: Prompt | None = None
    wait_s: float | None = None
    save: bool = False
    snapshot_before: bool = False
    size_limit_reached: bool = False
    collected: StepResult | None = None


class CaptureEngine:
    """One capture session (U3 entities.md ``CaptureSession``), driven by events."""

    def __init__(
        self,
        options: CaptureOptions,
        first: Snapshot,
        *,
        language: str,
        session_id: str,
        started_at: str,
        redaction: RedactionList,
    ) -> None:
        self.options = options
        self.redaction = redaction
        self.pairs = tuple((function, source) for function in options.steps for source in SOURCES)
        self.state = BASELINE
        self.background: list[str] = []
        self._first = first
        # Last known value of every DP seen so far. A device on protocol 3.3 can
        # answer a status read with a partial frame (for example only one DP),
        # so every snapshot is merged into this view before it is compared.
        self._known: dict[str, Any] = dict(first.dps)
        self._before: Snapshot | None = None
        self._awaiting_before = False
        self._baseline_done = False
        self._pair = 0
        self._value_index = 0
        self._target: Any = None
        self._document: dict[str, Any] = {
            "kind": CAPTURE_KIND,
            "format": CAPTURE_FORMAT,
            "session_id": session_id,
            "device": first.device,
            "language": language,
            "started_at": started_at,
            "finished_at": None,
            "complete": False,
            "protocol_version": first.protocol_version,
            "window_s": options.window_s,
            "baseline_s": options.baseline_s,
            "background_dps": [],
            "baseline": None,
            "steps": [],
        }

    # --- state -------------------------------------------------------------------

    @property
    def finished(self) -> bool:
        return self.state in TERMINAL

    @property
    def size_limit_reached(self) -> bool:
        return bool(self._document.get("size_limit_reached"))

    @property
    def complete(self) -> bool:
        return bool(self._document["complete"])

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The recorded sub-steps (read only for the driver)."""
        return list(self._document["steps"])

    @property
    def current(self) -> Prompt | None:
        """The prompt of the current sub-step; ``None`` before the steps or at the end."""
        if not self._baseline_done or self._pair >= len(self.pairs) or self.finished:
            return None
        function, source = self.pairs[self._pair]
        return Prompt(function, source, self._value_index, self._pair + 1, len(self.pairs))

    def initial(self) -> Next:
        """The first instruction: the baseline observation."""
        self._require(BASELINE, awaiting_before=False)
        return Next(BASELINE, wait_s=self.options.baseline_s)

    def _require(self, state: str, *, awaiting_before: bool) -> None:
        if self.state != state or self._awaiting_before != awaiting_before:
            raise InvalidStepActionError(f"action not allowed in state {self.state}")

    # --- events ------------------------------------------------------------------

    def baseline_done(self, events: Sequence[Mapping[str, Any]], after: Snapshot) -> Next:
        """The baseline window ended: DPs that changed by themselves become background."""
        self._require(BASELINE, awaiting_before=False)
        known_before = dict(self._known)
        merged_after = self._merge(after)
        # Only a DP whose value was known before and differs counts as changed
        # by itself; a DP first seen in the after snapshot is not a change.
        changed = {
            dp
            for dp, value in merged_after.dps.items()
            if dp in known_before and not same_dp_value(known_before[dp], value)
        }
        # The core publishes a raw event only for a real change, so every DP in a
        # baseline event changed by itself.
        reported = {str(dp) for event in events for dp in event.get("changed", {})}
        self.background = sorted(changed | reported, key=dp_key)
        self._document["background_dps"] = self.background
        self._document["baseline"] = {
            "before": self._first.to_dict(),
            "after": after.to_dict(),
            "events": [dict(event) for event in events],
        }
        self._baseline_done = True
        return self._checkpoint(self._start_pair(save=True))

    def sub_step_started(self, before: Snapshot) -> Next:
        """The before snapshot of the current sub-step was taken."""
        self._require(WAITING, awaiting_before=True)
        self._before = self._merge(before)
        self._awaiting_before = False
        return Next(WAITING, prompt=self.current)

    def answer(self, action: Action) -> Next:
        """The user's answer to the current prompt."""
        self._require(WAITING, awaiting_before=False)
        prompt = self.current
        if prompt is None:  # pragma: no cover - WAITING always has a current pair
            raise InvalidStepActionError("no current step")
        if isinstance(action, Skip):
            self._record(prompt, None, {}, None, SKIPPED, [])
            return self._checkpoint(self._advance(save=True))
        if isinstance(action, FinishFunction):
            if prompt.function not in MULTI_VALUE:
                raise InvalidStepActionError(f"{prompt.function} has no values to finish")
            return self._advance(save=False)
        self._target = self._target_of(prompt, action.value)
        self.state = COLLECTING
        return Next(COLLECTING, prompt=prompt, wait_s=self.options.window_s)

    def window_done(self, events: Sequence[Mapping[str, Any]], after: Snapshot) -> Next:
        """The collecting window ended: record the sub-step."""
        self._require(COLLECTING, awaiting_before=False)
        prompt = self.current
        before = self._before
        if prompt is None or before is None:  # pragma: no cover - set by sub_step_started
            raise InvalidStepActionError("no current step")
        after = self._merge(after)
        changed = changed_dps(before, after, events, self.background)
        target = self._target
        if prompt.kind == "change":
            target = switch_direction(changed)
        status = step_status(changed)
        self._record(prompt, after, changed, target, status, [dict(e) for e in events])
        collected = StepResult(prompt.function, prompt.source, status, tuple(changed))
        if prompt.kind == "value":
            self._value_index += 1
            self.state = WAITING
            self._awaiting_before = True
            following = Next(WAITING, save=True, snapshot_before=True, collected=collected)
        else:
            following = self._advance(save=True, collected=collected)
        return self._checkpoint(following)

    def abort(self) -> Next:
        """End the session now; an unfinished sub-step or baseline is not recorded."""
        if self.finished:
            raise InvalidStepActionError(f"session already {self.state}")
        self.state = ABORTED
        self._awaiting_before = False
        self._document["complete"] = False
        return Next(ABORTED, save=True)

    def restart(self, snapshot: Snapshot) -> Next:
        """Repeat the interrupted part from ``snapshot`` (panel ``resume``, BR7.3).

        Before the baseline ended it starts again with ``snapshot`` as the
        first one; later the current sub-step starts again with ``snapshot``
        as its before snapshot. Recorded steps stay.
        """
        if self.finished:
            raise InvalidStepActionError(f"session already {self.state}")
        if not self._baseline_done:
            self._first = snapshot
            self._known = {**self._known, **dict(snapshot.dps)}
            self.state = BASELINE
            return Next(BASELINE, wait_s=self.options.baseline_s)
        self.state = WAITING
        self._awaiting_before = True
        return self.sub_step_started(snapshot)

    def _merge(self, snapshot: Snapshot) -> Snapshot:
        """``snapshot`` completed with the last known values; updates the known view."""
        self._known = {**self._known, **dict(snapshot.dps)}
        return replace(snapshot, dps=dict(self._known))

    def finish(self, at: str) -> None:
        """Set ``finished_at`` before the last write of a finished session."""
        self._document["finished_at"] = at

    def document(self) -> dict[str, Any]:
        """The session document to write; shrunk to ``size_limit`` when it is larger."""
        if self._over():
            self._shrink()
        return self._document

    # --- internals ---------------------------------------------------------------

    def _target_of(self, prompt: Prompt, value: str | int | float | None) -> Any:
        if prompt.kind == "change":
            return None
        if prompt.kind == "temperature":
            if isinstance(value, bool) or value is None or value == "":
                raise InvalidStepActionError("target_temperature needs a value in degrees C")
            if isinstance(value, str):
                return parse_temperature(value.strip())
            return int(value) if float(value).is_integer() else value
        if not isinstance(value, str) or not value.strip():
            raise InvalidStepActionError(f"{prompt.function} needs a value name")
        return value.strip()

    def _start_pair(self, *, save: bool, collected: StepResult | None = None) -> Next:
        if self._pair >= len(self.pairs):
            self.state = COMPLETED
            self._awaiting_before = False
            self._document["complete"] = True
            return Next(COMPLETED, save=True, collected=collected)
        self.state = WAITING
        self._awaiting_before = True
        return Next(WAITING, save=save, snapshot_before=True, collected=collected)

    def _advance(self, *, save: bool, collected: StepResult | None = None) -> Next:
        self._pair += 1
        self._value_index = 0
        return self._start_pair(save=save, collected=collected)

    def _record(
        self,
        prompt: Prompt,
        after: Snapshot | None,
        changed: dict[str, dict[str, Any]],
        target: Any,
        status: str,
        events: list[dict[str, Any]],
    ) -> None:
        before = self._before
        self._document["steps"].append(
            {
                "function": prompt.function,
                "source": prompt.source,
                "target_value": target,
                "status": status,
                "before": before.to_dict() if before is not None else None,
                "after": after.to_dict() if after is not None else None,
                "changed_dps": changed,
                "events": events,
            }
        )

    def _over(self) -> bool:
        return len(encode_document(self._document, self.redaction)) > self.options.size_limit

    def _checkpoint(self, following: Next) -> Next:
        """Before a save: over the size limit the session ends with what it has (BR7.4)."""
        if not following.save or not self._over():
            return following
        self._shrink()
        self.state = COMPLETED
        self._awaiting_before = False
        return Next(COMPLETED, save=True, size_limit_reached=True, collected=following.collected)

    def _shrink(self) -> None:
        """Drop the newest details until the document fits (``_shrink`` of U3)."""
        limit = self.options.size_limit
        self._document["size_limit_reached"] = True
        self._document["complete"] = False
        steps: list[dict[str, Any]] = self._document["steps"]
        if steps:
            steps[-1]["events"] = []
        baseline = self._document.get("baseline")
        while len(encode_document(self._document, self.redaction)) > limit:
            if steps:
                steps.pop()
            elif isinstance(baseline, dict) and baseline.get("events"):
                baseline["events"] = []
            else:
                break
