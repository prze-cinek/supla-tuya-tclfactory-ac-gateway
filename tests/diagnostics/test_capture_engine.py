"""Tests for the capture session engine (U7 plan Step 5; E8, BR7.2-BR7.6).

The engine is driven directly with ``Snapshot`` objects and raw events (no
clock, no device). The equivalence test runs one scripted scenario through
the CLI driver (``run_capture``) and through the panel's driver
(``PanelCaptureDriver`` on a C7 fake with the manual clock) and compares the
two files. Every value is a fake test value.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from core.conftest import FakeClock, settle
from panel.capture_fakes import FakeCaptureCore

from diagnostics.conftest import DEVICE, DEVICE_HASH, INITIAL_DPS, FakeAdmin, Session, make_context
from gateway.diagnostics.capture import run_capture
from gateway.diagnostics.capture_engine import (
    Action,
    CaptureEngine,
    CaptureOptions,
    Done,
    FinishFunction,
    InvalidStepActionError,
    Next,
    Skip,
)
from gateway.diagnostics.capture_script import SCRIPT, STEPS
from gateway.diagnostics.snapshots import Snapshot, encode_document
from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import PanelCore
from gateway.panel.capture import PanelCaptureDriver

FIRST = {"1": True, "2": 23, "3": 24, "4": "cold"}


def snap(dps: dict[str, Any], at: str = "2026-12-11T09:00:00Z") -> Snapshot:
    return Snapshot("dev-0a1b2c3d", at, "3.3", dps)


def event(**changes: Any) -> dict[str, Any]:
    return {"changed": {key.lstrip("d"): value for key, value in changes.items()}, "at": "t"}


def engine(
    steps: tuple[str, ...] = ("power",),
    size_limit: int = 1024 * 1024,
    sources: tuple[str, ...] = ("smart_life",),
) -> CaptureEngine:
    options = CaptureOptions(
        DEVICE, steps, window_s=15, baseline_s=30, size_limit=size_limit, sources=sources
    )
    return CaptureEngine(
        options,
        snap(FIRST),
        language="en",
        session_id="s-1",
        started_at="2026-12-11T09:00:00Z",
        redaction=RedactionList(),
    )


def through_baseline(capture: CaptureEngine, events: list[dict[str, Any]] | None = None) -> Next:
    first = capture.initial()
    assert (first.state, first.wait_s) == ("baseline", 30)
    return capture.baseline_done(events or [], snap(FIRST))


# --- the state machine ---------------------------------------------------------------


def test_power_session_runs_to_completed() -> None:
    capture = engine()
    after_baseline = through_baseline(capture)
    assert after_baseline == Next("waiting_for_user", save=True, snapshot_before=True)
    waiting = capture.sub_step_started(snap(FIRST))
    assert waiting.prompt is not None
    prompt = waiting.prompt
    assert (prompt.function, prompt.source, prompt.kind, prompt.target) == (
        "power",
        "smart_life",
        "change",
        "off",
    )
    assert (prompt.step, prompt.total_steps, prompt.instruction, prompt.restore) == (
        1,
        2,
        "power_off",
        False,
    )
    collecting = capture.answer(Done())
    assert (collecting.state, collecting.wait_s) == ("collecting", 15)
    recorded = capture.window_done([event(d1=False)], snap({**FIRST, "1": False}))
    assert recorded.collected is not None
    assert (recorded.collected.status, recorded.collected.changed) == ("single_dp", ("1",))
    assert recorded.save and recorded.snapshot_before
    capture.sub_step_started(snap({**FIRST, "1": False}))
    capture.answer(Done())
    done = capture.window_done([], snap({**FIRST, "1": False}))
    assert (done.state, done.save) == ("completed", True)
    assert capture.finished and capture.complete
    capture.finish("2026-12-11T09:02:00Z")
    document = capture.document()
    assert [(s["status"], s["target_value"]) for s in document["steps"]] == [
        ("single_dp", "off"),
        ("not_visible_locally", "on"),  # nothing seen: the target of the script
    ]
    assert document["sources"] == ["smart_life"]
    assert (document["kind"], document["format"], document["complete"]) == ("capture", 1, True)
    assert document["finished_at"] == "2026-12-11T09:02:00Z"


def test_partial_status_frames_do_not_hide_changes() -> None:
    """Regression (device session P1): a 3.3 device answered reads with one DP.

    A partial first snapshot must not put every DP on the background list, and
    a partial before snapshot must not hide the change seen in the after one.
    """
    clock_dp = '{"t":1,"s":false}'
    full = {**FIRST, "134": clock_dp}
    capture = CaptureEngine(
        CaptureOptions(DEVICE, ("power",), window_s=15, baseline_s=30),
        snap({"134": clock_dp}),
        language="en",
        session_id="s-1",
        started_at="2026-12-11T09:00:00Z",
        redaction=RedactionList(),
    )
    capture.initial()
    capture.baseline_done([event(d134='{"t":2,"s":false}')], snap(full))
    assert capture.background == ["134"]
    capture.sub_step_started(snap({"3": 24}))
    capture.answer(Done())
    recorded = capture.window_done([], snap({**full, "1": False, "134": '{"t":3,"s":false}'}))
    assert recorded.collected is not None
    assert (recorded.collected.status, recorded.collected.changed) == ("single_dp", ("1",))
    assert capture.steps[0]["changed_dps"] == {"1": {"before": True, "after": False}}


def test_full_script_length_per_source() -> None:
    capture = engine(STEPS)
    through_baseline(capture)
    prompt = capture.sub_step_started(snap(FIRST)).prompt
    single = sum(len(items) for items in SCRIPT.values())
    assert prompt is not None and prompt.total_steps == single == 53
    both = engine(STEPS, sources=("remote", "smart_life"))
    through_baseline(both)
    assert len(both.items) == 2 * single
    assert [source for source, _ in both.items[single - 1 : single + 1]] == [
        "remote",
        "smart_life",
    ]
    with pytest.raises(ValueError):
        engine(sources=("cloud",))
    with pytest.raises(ValueError):
        engine(sources=())


def test_finish_function_keeps_the_return_to_the_base_state() -> None:
    capture = engine(("mode",))
    through_baseline(capture)
    prompt = capture.sub_step_started(snap(FIRST)).prompt
    assert prompt is not None and (prompt.target, prompt.value_index) == ("heat", 0)
    capture.answer(Done())
    capture.window_done([event(d4="hot")], snap({**FIRST, "4": "hot"}))
    prompt = capture.sub_step_started(snap({**FIRST, "4": "hot"})).prompt
    assert prompt is not None and (prompt.target, prompt.value_index) == ("dry", 1)
    following = capture.answer(FinishFunction())
    assert following == Next("waiting_for_user", snapshot_before=True)
    prompt = capture.sub_step_started(snap({**FIRST, "4": "hot"})).prompt
    assert prompt is not None
    assert (prompt.target, prompt.restore, prompt.value_index) == ("cool", True, 4)
    capture.answer(Done())
    done = capture.window_done([event(d4="cold")], snap(FIRST))
    assert done.state == "completed"
    assert [step["target_value"] for step in capture.steps] == ["heat", "cool"]


def test_finish_function_with_nothing_changed_skips_the_whole_function() -> None:
    capture = engine(("eco", "turbo"))
    through_baseline(capture)
    prompt = capture.sub_step_started(snap(FIRST)).prompt
    assert prompt is not None and prompt.function == "turbo"  # script order
    capture.answer(FinishFunction())
    prompt = capture.sub_step_started(snap(FIRST)).prompt
    assert prompt is not None and (prompt.function, prompt.target) == ("eco", "on")
    assert capture.answer(FinishFunction()).state == "completed"
    assert capture.steps == []


def test_setup_items_are_instructions_only() -> None:
    capture = engine(("target_temperature",))
    through_baseline(capture)
    for value in (230, 255, 240):
        capture.sub_step_started(snap(FIRST))
        capture.answer(Done())
        capture.window_done([event(d2=value)], snap({**FIRST, "2": value}))
    prompt = capture.sub_step_started(snap(FIRST)).prompt
    assert prompt is not None and (prompt.kind, prompt.instruction) == ("setup", "setup_heat")
    following = capture.answer(Done())
    assert following == Next("waiting_for_user", snapshot_before=True)  # no window, no save
    prompt = capture.sub_step_started(snap({**FIRST, "4": "hot"})).prompt
    assert prompt is not None and (prompt.instruction, prompt.target) == ("temperature_heat", 22)
    capture.answer(FinishFunction())  # Heat was set: the return to Cool stays
    prompt = capture.sub_step_started(snap({**FIRST, "4": "hot"})).prompt
    assert prompt is not None and (prompt.instruction, prompt.restore) == ("setup_cool", True)
    assert capture.answer(Skip()).state == "completed"
    assert [step["target_value"] for step in capture.steps] == [23, 25.5, 24]


def test_temperature_target_or_a_typed_value_in_degrees_c() -> None:
    capture = engine(("target_temperature",))
    through_baseline(capture)
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done())
    capture.window_done([], snap({**FIRST, "2": 230}))
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done("25"))
    capture.window_done([], snap({**FIRST, "2": 250}))
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done(24.0))
    capture.window_done([], snap(FIRST))
    assert [step["target_value"] for step in capture.steps] == [23, 25, 24]
    assert [step["instruction"] for step in capture.steps] == ["temperature_cool"] * 3


def test_skip_records_a_skipped_step_and_saves() -> None:
    capture = engine()
    through_baseline(capture)
    capture.sub_step_started(snap(FIRST))
    skipped = capture.answer(Skip())
    assert skipped.save and skipped.snapshot_before
    step = capture.steps[0]
    assert (step["status"], step["after"], step["changed_dps"]) == ("skipped", None, {})


def test_background_dps_are_left_out_of_steps() -> None:
    capture = engine()
    through_baseline(capture, [event(d3=25)])
    assert capture.background == ["3"]
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done())
    capture.window_done([event(d1=False), event(d3=26)], snap({**FIRST, "1": False, "3": 26}))
    assert list(capture.steps[0]["changed_dps"]) == ["1"]


Invalid = Callable[[CaptureEngine], object]


@pytest.mark.parametrize(
    "act",
    [
        lambda c: c.answer(Done()),
        lambda c: c.window_done([], snap(FIRST)),
        lambda c: c.sub_step_started(snap(FIRST)),
    ],
)
def test_actions_during_the_baseline_are_invalid(act: Invalid) -> None:
    capture = engine()
    capture.initial()
    with pytest.raises(InvalidStepActionError) as caught:
        act(capture)
    assert caught.value.code == "invalid_step_action"
    assert capture.state == "baseline"


@pytest.mark.parametrize(
    ("steps", "action"),
    [
        (("mode",), Done(True)),
        (("target_temperature",), Done(True)),
        (("target_temperature",), Done("warm")),
    ],
)
def test_answers_that_do_not_fit_the_function_are_invalid(
    steps: tuple[str, ...], action: Action
) -> None:
    capture = engine(steps)
    through_baseline(capture)
    capture.sub_step_started(snap(FIRST))
    before = encode_document(capture.document(), RedactionList())
    with pytest.raises(InvalidStepActionError):
        capture.answer(action)
    assert capture.state == "waiting_for_user"
    assert encode_document(capture.document(), RedactionList()) == before


def test_second_done_while_collecting_and_any_action_after_the_end_are_invalid() -> None:
    capture = engine()
    through_baseline(capture)
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done())
    with pytest.raises(InvalidStepActionError):
        capture.answer(Done())  # a second tab clicked "done" too
    with pytest.raises(InvalidStepActionError):
        capture.baseline_done([], snap(FIRST))
    capture.abort()
    after_end: list[Callable[[], object]] = [
        capture.abort,
        lambda: capture.answer(Skip()),
        lambda: capture.restart(snap(FIRST)),
        lambda: capture.window_done([], snap(FIRST)),
    ]
    for act in after_end:
        with pytest.raises(InvalidStepActionError):
            act()


def test_abort_drops_the_unfinished_sub_step() -> None:
    capture = engine(("power", "eco"))
    through_baseline(capture)
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done())
    capture.window_done([event(d1=False)], snap({**FIRST, "1": False}))
    capture.sub_step_started(snap({**FIRST, "1": False}))
    capture.answer(Done())
    aborted = capture.abort()
    assert aborted == Next("aborted", save=True)
    assert len(capture.steps) == 1
    assert capture.document()["complete"] is False


def test_size_limit_ends_the_session_with_what_fits() -> None:
    big = "x" * 1500
    capture = engine(("power", "eco"), size_limit=6000)
    through_baseline(capture)
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done())
    first = capture.window_done([event(d1=False, d101=big)], snap({**FIRST, "1": False}))
    assert not first.size_limit_reached
    capture.sub_step_started(snap({**FIRST, "1": False, "101": big}))
    capture.answer(Done())
    ended = capture.window_done([event(d1=True, d101=big + "y")], snap({**FIRST, "101": big}))
    assert ended.size_limit_reached and ended.state == "completed" and ended.save
    document = capture.document()
    assert document["size_limit_reached"] is True and document["complete"] is False
    assert len(encode_document(document, RedactionList())) <= 6000
    with pytest.raises(InvalidStepActionError):
        capture.sub_step_started(snap(FIRST))


def test_restart_repeats_the_baseline_or_the_interrupted_sub_step() -> None:
    capture = engine()
    capture.initial()
    again = capture.restart(snap({**FIRST, "2": 26}))
    assert (again.state, again.wait_s) == ("baseline", 30)
    capture.baseline_done([], snap({**FIRST, "2": 26}))
    assert capture.document()["baseline"]["before"]["dps"]["2"] == 26
    capture.sub_step_started(snap(FIRST))
    capture.answer(Done())
    resumed = capture.restart(snap({**FIRST, "1": False}))
    assert resumed.state == "waiting_for_user" and resumed.prompt is not None
    assert (resumed.prompt.function, resumed.prompt.source) == ("power", "smart_life")
    capture.answer(Done())
    capture.window_done([], snap({**FIRST, "1": True}))
    assert capture.steps[0]["changed_dps"] == {"1": {"before": False, "after": True}}


# --- the same file from the CLI driver and an engine-only driver ----------------------


Script = list[tuple[str | None, Callable[[FakeAdmin], None] | None]]


def push(**changes: Any) -> Callable[[FakeAdmin], None]:
    return lambda admin: admin.push({key.lstrip("d"): value for key, value in changes.items()})


SCENARIO: Script = [
    ("", push(d1=False)),  # power off
    ("", None),  # power on: nothing visible
    ("25", push(d2=250)),  # target_temperature: 23 asked, 25 typed
    ("f", None),  # rest of the setpoints skipped; the return to 24 stays
    ("s", None),  # 24 skipped: the heat block is skipped too
    ("", push(d4="hot", d5="auto")),  # mode heat: two DPs
    ("s", None),  # dry skipped
    ("f", None),  # rest of mode skipped; the return to Cool stays
    ("", push(d4="cold")),  # mode cool
]
SCENARIO_STEPS = ("power", "mode", "target_temperature")


def to_action(answer: str, kind: str) -> Action:
    """The panel's buttons for the CLI answers of the scenario."""
    if answer == "s":
        return Skip()
    if answer == "f":
        return FinishFunction()
    return Done(answer if answer and kind in ("value", "temperature") else None)


async def panel_driver(directory: Path, script: Script, redaction: RedactionList) -> Path:
    """The panel's ``PanelCaptureDriver`` on a C7 fake with the same device and clock steps.

    The CLI's user changes the device before Enter; on the panel the change
    is reported while the 15 s window runs (after "done"). Both end in the
    same events and snapshots.
    """
    clock = FakeClock()
    core = FakeCaptureCore(DEVICE, dict(INITIAL_DPS), DEVICE_HASH)
    driver = PanelCaptureDriver(cast(PanelCore, core), redaction, clock, directory)
    handle = await driver.start(DEVICE, "en", SCENARIO_STEPS, window_s=15, baseline_s=30)
    await _advance(clock, 30)
    while not handle.finished:
        prompt = handle.engine.current
        assert prompt is not None and handle.status == "waiting_for_user"
        answer, change = script.pop(0)
        action = to_action(answer or "", prompt.kind)
        if isinstance(action, Skip):
            await driver.act(handle.capture_id, "skip")
        elif isinstance(action, FinishFunction):
            await driver.act(handle.capture_id, "finish_function")
        elif isinstance(action, Done):
            await driver.act(handle.capture_id, "done", action.value)
            if change is not None:
                fake = FakeAdmin(clock, dict(core.dps))
                change(fake)
                for pending in fake.pending:
                    core.push(dict(pending["changed"]))
            await _advance(clock, 15)
    return handle.result_path


async def _advance(clock: FakeClock, seconds: float) -> None:
    await settle(2)
    clock.advance(seconds)
    await settle(3)


def cli_driver(tmp_path: Path, script: Script, redaction_value: str) -> Path:
    admin = FakeAdmin(FakeClock())
    ctx = make_context(tmp_path, admin, Session(), "pl")
    ctx.redaction.add(redaction_value)
    answers: Script = [("", None), *script]  # Enter at the base state checklist

    def ask(_: str) -> str | None:
        if not answers:
            return None
        answer, change = answers.pop(0)
        if change is not None:
            change(admin)
        return answer

    ctx.ask = ask
    options = CaptureOptions(DEVICE, SCENARIO_STEPS, window_s=15, baseline_s=30)
    assert run_capture(ctx, options) == 0
    [path] = sorted((tmp_path / "data" / "diagnostics").glob("capture-*.json"))
    return path


async def test_cli_and_panel_driver_write_the_same_file(tmp_path: Path) -> None:
    secret = "test-ac-" + "5a5a5a"
    redaction = RedactionList()
    redaction.add(secret)
    cli_path = cli_driver(tmp_path / "cli", list(SCENARIO), secret)
    panel_path = await panel_driver(tmp_path / "panel", list(SCENARIO), redaction)
    assert cli_path.name != panel_path.name
    cli_document = json.loads(cli_path.read_text())
    engine_document = json.loads(panel_path.read_text())
    assert (cli_document["language"], engine_document["language"]) == ("pl", "en")
    for document in (cli_document, engine_document):
        for key in ("session_id", "language"):
            document.pop(key)
    assert cli_document == engine_document
    assert [(s["status"], s["target_value"]) for s in cli_document["steps"]] == [
        ("single_dp", "off"),
        ("not_visible_locally", "on"),
        ("single_dp", 25),
        ("skipped", None),
        ("multiple_dps", "heat"),
        ("skipped", None),
        ("single_dp", "cool"),
    ]
    assert cli_document["complete"] is True
