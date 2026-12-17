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
- ``collecting``: when ``write`` is set, send that change through the
  normal command path first (verify mode, source ``gateway``); then wait
  ``wait_s`` (15 s, or the item's own window), collect raw events, take the
  after snapshot and call ``window_done`` (with the command result after a
  write).
- ``confirming`` (after a gateway write): ask the user what the unit did and
  call ``answer`` with ``Confirm`` (``yes``, ``no`` or ``unsure``).
- ``save``: write ``document()`` now (``write_document``); ``completed`` and
  ``aborted`` end the session, and the driver calls ``finish(at)`` before the
  last write.

The steps follow the guided script of ``capture_script.py``: one concrete
change per sub-step from a known base state, a ``restore`` item at the end of
every function and ``setup`` items that only give an instruction (no window,
not recorded). The whole script runs once per chosen source (``remote``,
``smart_life`` or both). ``Done`` without a value takes the target of the
script; a value overrides it. ``FinishFunction`` skips the rest of the
function but keeps a ``restore`` item when something was changed since the
last one. The statuses and the file format (``kind: capture``, ``format: 1``,
plus the additive ``sources`` and per-step ``instruction``) are the model of
U3 (BR4.1-BR4.4 of U3). A save that would
pass ``size_limit`` (1 MB) drops the newest details, sets
``size_limit_reached`` and ``complete: false`` and ends the session
(``Next.size_limit_reached``). An action that does not fit the state raises
``InvalidStepActionError`` and changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from gateway.diagnostics.capture_script import (
    ALL_SOURCES,
    DEFAULT_SOURCES,
    DISCOVER,
    GATEWAY,
    METER,
    MODES,
    OBSERVE,
    SETUP,
    STEPS,
    GuideItem,
    script_items,
)
from gateway.diagnostics.snapshots import Snapshot, diff_dps, encode_document, same_dp_value
from gateway.observability.redaction import RedactionList

MULTI_VALUE = frozenset({"mode", "fan_speed", "swing", "fresh_fan"})
TEMPERATURE = "target_temperature"
DEFAULT_WINDOW_S = 15.0
DEFAULT_BASELINE_S = 30.0
SIZE_LIMIT = 1024 * 1024
CAPTURE_KIND = "capture"
CAPTURE_FORMAT = 1

BASELINE = "baseline"
WAITING = "waiting_for_user"
COLLECTING = "collecting"
CONFIRMING = "confirming"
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


def verdict(
    expected: Mapping[str, Any], changed: Mapping[str, Any], after: Mapping[str, Any]
) -> str:
    """How a step agrees with the profile (verify mode).

    ``match``: every expected DP has the expected value and only those DPs
    changed; ``match_with_others``: the same, but other DPs changed too;
    ``already_set``: nothing changed and the DPs already had the values;
    ``not_visible``: nothing changed; ``mismatch``: something changed, but
    not to the values the profile gives.
    """
    agrees = all(same_dp_value(after.get(dp), value) for dp, value in expected.items())
    if not changed:
        return "already_set" if agrees else "not_visible"
    if not agrees:
        return "mismatch"
    return "match" if set(changed) <= set(expected) else "match_with_others"


def parse_number(value: str | int | float | None) -> float | int | None:
    """A meter reading or a temperature typed by the user; ``None`` when empty."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return int(value) if float(value).is_integer() else value
    text = value.strip()
    if not text:
        return None
    parsed = parse_temperature(text)
    if isinstance(parsed, str):
        raise InvalidStepActionError("not a number")
    return parsed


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
    sources: tuple[str, ...] = DEFAULT_SOURCES
    mode: str = DISCOVER
    # A ready script (verify and energy modes); ``None`` builds the discover script.
    items: tuple[tuple[str, GuideItem], ...] | None = None
    profile_id: str | None = None


@dataclass(frozen=True)
class Done:
    """The user made the change; ``value`` overrides the target of the script."""

    value: str | int | float | None = None


@dataclass(frozen=True)
class Skip:
    """Skip this sub-step (CLI ``s``); it is recorded as ``skipped``."""


@dataclass(frozen=True)
class FinishFunction:
    """Skip the rest of this function (the model has no such function or values)."""


@dataclass(frozen=True)
class Confirm:
    """After a gateway write: did the unit do it (``yes``, ``no``, ``unsure``)?"""

    answer: str = "unsure"


CONFIRM_ANSWERS = ("yes", "no", "unsure")

Action = Done | Skip | FinishFunction | Confirm


@dataclass(frozen=True)
class Prompt:
    """What the user is asked to do now; ``step`` of ``total_steps`` counts script items.

    ``kind`` is ``change``, ``value``, ``temperature`` or ``setup``;
    ``target`` is the value to set and ``instruction`` the text id
    (``capture_script.py``).
    """

    function: str
    source: str
    value_index: int
    step: int
    total_steps: int
    kind: str = "change"
    target: Any = None
    instruction: str = ""
    restore: bool = False
    wait_s: float | None = None

    @property
    def write(self) -> bool:
        """The gateway sends this value itself (verify mode, source ``gateway``)."""
        return self.source == GATEWAY


@dataclass(frozen=True)
class StepResult:
    """Summary of the sub-step just collected (the CLI prints it)."""

    function: str
    source: str
    status: str
    changed: tuple[str, ...]
    verdict: str | None = None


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
    # (function, value) the driver sends before the window (gateway writes).
    write: tuple[str, Any] | None = None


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
        unknown = [source for source in options.sources if source not in ALL_SOURCES]
        if unknown or not options.sources:
            raise ValueError(f"unknown capture sources: {unknown or options.sources}")
        if options.mode not in MODES:
            raise ValueError(f"unknown capture mode: {options.mode}")
        self.items: tuple[tuple[str, GuideItem], ...] = (
            options.items
            if options.items is not None
            else script_items(options.steps, options.sources)
        )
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
        self._index = 0
        # Something was changed since the last restore item of this function.
        self._dirty = False
        # (source, function) whose remaining items the user skipped (FinishFunction).
        self._skipping: tuple[str, str] | None = None
        self._target: Any = None
        self._command: dict[str, Any] | None = None
        # A gateway write waiting for the user's confirmation.
        self._pending: dict[str, Any] | None = None
        self._pending_result: StepResult | None = None
        # The user has no plug-in meter: the next meter items are skipped.
        self._no_meter = False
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
            "mode": options.mode,
            "profile_id": options.profile_id,
            "sources": list(options.sources),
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
        if not self._baseline_done or self._index >= len(self.items) or self.finished:
            return None
        source, item = self.items[self._index]
        return Prompt(
            item.function,
            source,
            self._value_index(),
            self._index + 1,
            len(self.items),
            kind=item.kind,
            target=item.target,
            instruction=item.instruction,
            restore=item.restore,
            wait_s=item.wait_s if item.wait_s is not None else self.options.window_s,
        )

    def _value_index(self) -> int:
        """The position of the current item in its function block (0 for the first)."""
        source, item = self.items[self._index]
        index = self._index
        while index > 0 and self._same_block(index - 1, source, item.function):
            index -= 1
        return self._index - index

    def _same_block(self, index: int, source: str, function: str) -> bool:
        other_source, other = self.items[index]
        return other_source == source and other.function == function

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
        return self._checkpoint(self._start_item(save=True))

    def sub_step_started(self, before: Snapshot) -> Next:
        """The before snapshot of the current sub-step was taken."""
        self._require(WAITING, awaiting_before=True)
        self._before = self._merge(before)
        self._awaiting_before = False
        return Next(WAITING, prompt=self.current)

    def answer(self, action: Action) -> Next:
        """The user's answer to the current prompt."""
        if self.state == CONFIRMING:
            return self._confirm(action)
        self._require(WAITING, awaiting_before=False)
        prompt = self.current
        if prompt is None:  # pragma: no cover - WAITING always has a current item
            raise InvalidStepActionError("no current step")
        if isinstance(action, Confirm):
            raise InvalidStepActionError("nothing to confirm")
        if isinstance(action, Skip):
            if prompt.restore:
                self._dirty = False
            if prompt.kind == SETUP:
                return self._advance(save=False)
            self._record(prompt, None, {}, None, SKIPPED, [])
            return self._checkpoint(self._advance(save=True))
        if isinstance(action, FinishFunction):
            return self._finish_function()
        if prompt.kind == SETUP:
            self._dirty = not prompt.restore
            return self._advance(save=False)
        if prompt.kind == METER:
            reading = parse_number(action.value)
            self._no_meter = reading is None
            status = SKIPPED if reading is None else "meter_reading"
            self._record(prompt, None, {}, reading, status, [])
            return self._checkpoint(self._advance(save=True))
        self._target = None if prompt.kind == OBSERVE else self._target_of(prompt, action.value)
        self.state = COLLECTING
        write = (prompt.function, self._target) if prompt.write else None
        return Next(COLLECTING, prompt=prompt, wait_s=prompt.wait_s, write=write)

    def window_done(
        self,
        events: Sequence[Mapping[str, Any]],
        after: Snapshot,
        command: Mapping[str, Any] | None = None,
    ) -> Next:
        """The collecting window ended: record the sub-step.

        After a gateway write ``command`` is its result (``status``,
        ``reason``); the step waits for the user's ``Confirm``.
        """
        self._require(COLLECTING, awaiting_before=False)
        prompt = self.current
        before = self._before
        if prompt is None or before is None:  # pragma: no cover - set by sub_step_started
            raise InvalidStepActionError("no current step")
        after = self._merge(after)
        changed = changed_dps(before, after, events, self.background)
        target = self._target
        if prompt.kind == "change" and self.items[self._index][1].expected is None:
            target = switch_direction(changed) or target
        status = step_status(changed)
        self._command = dict(command) if command is not None else None
        self._record(prompt, after, changed, target, status, [dict(e) for e in events])
        self._dirty = not prompt.restore
        step = self._document["steps"][-1]
        collected = StepResult(
            prompt.function, prompt.source, status, tuple(changed), step.get("verdict")
        )
        if prompt.write:
            # Held back until the user says what the unit did.
            self._pending = self._document["steps"].pop()
            self._pending_result = collected
            self.state = CONFIRMING
            return Next(CONFIRMING, prompt=prompt, collected=collected)
        return self._checkpoint(self._advance(save=True, collected=collected))

    def _confirm(self, action: Action) -> Next:
        if isinstance(action, Skip):
            action = Confirm("unsure")
        if not isinstance(action, Confirm) or action.answer not in CONFIRM_ANSWERS:
            raise InvalidStepActionError("answer yes, no or unsure")
        pending = self._pending
        if pending is None:  # pragma: no cover - set by window_done
            raise InvalidStepActionError("nothing to confirm")
        pending["user_confirmed"] = action.answer
        self._document["steps"].append(pending)
        self._pending = None
        collected = self._pending_result
        self._pending_result = None
        return self._checkpoint(self._advance(save=True, collected=collected))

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
        as its before snapshot. Recorded steps stay. A session that waits for
        the user's confirmation of a gateway write keeps waiting: the window
        is over and the answer needs no device.
        """
        if self.finished:
            raise InvalidStepActionError(f"session already {self.state}")
        if self.state == CONFIRMING:
            return Next(CONFIRMING, prompt=self.current)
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
        """The target of the script, or the value the user gave instead of it."""
        if isinstance(value, bool):
            raise InvalidStepActionError(f"{prompt.function} needs a value, not a boolean")
        if value is None or (isinstance(value, str) and not value.strip()):
            return prompt.target
        if prompt.kind == "change":
            return prompt.target
        if prompt.kind == "temperature":
            if isinstance(value, str):
                parsed = parse_temperature(value.strip())
                if isinstance(parsed, str):
                    raise InvalidStepActionError("target_temperature needs a value in degrees C")
                return parsed
            return int(value) if float(value).is_integer() else value
        return str(value).strip()

    def _finish_function(self) -> Next:
        """Skip the rest of the function; a restore item stays while something is changed."""
        source, item = self.items[self._index]
        if item.restore:
            self._dirty = False
        self._skipping = (source, item.function)
        self._index += 1
        self._skip_forward()
        return self._start_item(save=False)

    def _skip_forward(self) -> None:
        """While skipping a function: move to its next restore item that is needed, or past it."""
        if self._skipping is None:
            return
        source, function = self._skipping
        while self._index < len(self.items) and self._same_block(self._index, source, function):
            if self.items[self._index][1].restore and self._dirty:
                return
            self._index += 1
        self._skipping = None
        self._dirty = False

    def _start_item(self, *, save: bool, collected: StepResult | None = None) -> Next:
        if self._index >= len(self.items):
            self.state = COMPLETED
            self._awaiting_before = False
            self._document["complete"] = True
            return Next(COMPLETED, save=True, collected=collected)
        self.state = WAITING
        self._awaiting_before = True
        return Next(WAITING, save=save, snapshot_before=True, collected=collected)

    def _advance(self, *, save: bool, collected: StepResult | None = None) -> Next:
        source, item = self.items[self._index]
        self._index += 1
        if self._index < len(self.items) and not self._same_block(
            self._index, source, item.function
        ):
            self._dirty = False
            self._skipping = None
        self._skip_forward()
        while (
            self._no_meter
            and self._index < len(self.items)
            and self.items[self._index][1].kind == METER
        ):
            self._index += 1
        return self._start_item(save=save, collected=collected)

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
        record: dict[str, Any] = {
            "function": prompt.function,
            "source": prompt.source,
            "kind": prompt.kind,
            "instruction": prompt.instruction,
            "target_value": target,
            "status": status,
            "before": before.to_dict() if before is not None else None,
            "after": after.to_dict() if after is not None else None,
            "changed_dps": changed,
            "events": events,
        }
        if prompt.kind == OBSERVE:
            record["window_s"] = prompt.wait_s
        item = self.items[self._index][1]
        if item.expected is not None and after is not None and status != SKIPPED:
            record["expected_dps"] = dict(item.expected)
            record["verdict"] = verdict(item.expected, changed, after.dps)
        if prompt.write and status != SKIPPED:
            record["command"] = self._command
        self._document["steps"].append(record)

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
