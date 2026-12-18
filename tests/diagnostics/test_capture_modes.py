"""Tests for the verify and energy modes of ``gateway capture`` and the energy analysis.

The device is ``FakeAdmin`` with a small test profile in a temporary
profiles directory; the user is scripted. Every value is a fake test value.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from core.conftest import FakeClock

from diagnostics.conftest import DEVICE, FakeAdmin, Session, make_context
from gateway.cli import build_parser, dispatch
from gateway.diagnostics.capture import build_options, run_capture
from gateway.diagnostics.capture_engine import (
    CaptureEngine,
    CaptureOptions,
    Confirm,
    Done,
    InvalidStepActionError,
    Skip,
    verdict,
)
from gateway.diagnostics.capture_script import energy_items
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.energy import COUNTER, NONE, POWER, Window, analyze, classify
from gateway.diagnostics.errors import DeviceError, NotConfirmed, UsageError
from gateway.diagnostics.snapshots import Snapshot
from gateway.observability.redaction import RedactionList

PROFILE = """schema_version: 1
profile:
  id: AC-like-Test
  display_name: test profile
  model_family: family-test
datapoints:
  power:
    dp: "1"
    type: boolean
    writable: true
    confidence: device_confirmed_change
  mode:
    dp: "4"
    type: enum
    writable: true
    values:
      cool: cold
      heat: hot
    confidence: device_read
  features.eco:
    dp: "101"
    type: boolean
    writable: false
    confidence: hypothesis
  current_temperature:
    dp: "3"
    type: integer
    writable: false
    confidence: device_schema
"""

Action = Callable[[FakeAdmin], None]
Script = list[tuple[str | None, Action | None]]


def push(**changes: Any) -> Action:
    return lambda admin: admin.push({key.lstrip("d"): value for key, value in changes.items()})


def context(tmp_path: Path, admin: FakeAdmin, script: Script, language: str = "en") -> CliContext:
    profiles = tmp_path / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    (profiles / "AC-like-Test.yaml").write_text(PROFILE)
    admin.profile_id = "AC-like-Test"
    session = Session()
    ctx = make_context(tmp_path, admin, session, language)
    ctx.environ = {**ctx.environ, "GATEWAY_PROFILES_DIR": str(profiles)}
    answers = list(script)

    def ask(_: str) -> str | None:
        if not answers:
            return None
        answer, action = answers.pop(0)
        if action is not None:
            action(admin)
        return answer

    ctx.ask = ask
    ctx.session = session  # type: ignore[attr-defined]
    return ctx


def document(tmp_path: Path) -> dict[str, Any]:
    [path] = sorted((tmp_path / "data" / "diagnostics").glob("capture-*.json"))
    return dict(json.loads(path.read_text()))


def out(ctx: CliContext) -> str:
    return str(ctx.session.out.getvalue())  # type: ignore[attr-defined]


# --- verify ---------------------------------------------------------------------------


def test_verify_read_checks_every_value_against_the_profile(tmp_path: Path) -> None:
    admin = FakeAdmin(FakeClock())
    admin.dps["101"] = False  # eco is off and the unit never reports a change
    script: Script = [
        ("", None),  # base state
        ("", push(d1=False)),  # power off: as the profile says
        ("", push(d1=True)),  # power on
        ("", push(d4="warm")),  # mode heat: the unit sends another value
        ("", push(d4="cold")),  # back to cool
        ("", None),  # eco on: not visible
        ("", None),  # eco off: already set
    ]
    ctx = context(tmp_path, admin, script, "pl")
    options = build_options(ctx, DEVICE, mode="verify")
    assert run_capture(ctx, options) == 0
    data = document(tmp_path)
    assert (data["mode"], data["profile_id"], data["sources"]) == (
        "verify",
        "AC-like-Test",
        ["smart_life"],
    )
    steps = [(s["function"], s["target_value"], s["verdict"]) for s in data["steps"]]
    assert steps == [
        ("power", False, "match"),
        ("power", True, "match"),
        ("mode", "heat", "mismatch"),
        ("mode", "cool", "match"),
        ("features.eco", True, "not_visible"),
        ("features.eco", False, "already_set"),
    ]
    assert data["steps"][2]["expected_dps"] == {"4": "hot"}
    text = out(ctx)
    assert "NIEZGODNE z profilem" in text and "tryb = Grzanie" in text
    assert "command" not in admin.calls and "writable_client" not in admin.calls


def test_verify_write_sends_through_the_command_path_and_asks_the_user(tmp_path: Path) -> None:
    admin = FakeAdmin(FakeClock())

    def apply(changes: dict[str, Any]) -> dict[str, Any]:
        if "power" in changes:
            admin.push({"1": changes["power"]})
            return {"command_id": "c-1", "status": "confirmed", "reason": None}
        return {"command_id": "c-2", "status": "timeout", "reason": "not confirmed"}

    admin.on_command = apply
    script: Script = [
        ("", None),  # base state
        ("", None),  # gateway: power off -> send
        ("t", None),  # the unit turned off
        ("", None),  # gateway: power on
        ("", None),  # not sure
        ("", None),  # gateway: mode heat
        ("n", None),  # the unit did nothing
        ("s", None),  # skip the return to cool
    ]
    ctx = context(tmp_path, admin, script)
    options = build_options(ctx, DEVICE, mode="verify", source="none", write=True)
    assert options.sources == ("gateway",)
    assert run_capture(ctx, options, confirmed=True) == 0
    assert admin.commands == [{"power": False}, {"power": True}, {"mode": "heat"}]
    data = document(tmp_path)
    steps = [
        (
            s["target_value"],
            s.get("verdict"),
            s.get("user_confirmed"),
            (s.get("command") or {}).get("status"),
        )
        for s in data["steps"]
    ]
    assert steps == [
        (False, "match", "yes", "confirmed"),
        (True, "match", "unsure", "confirmed"),
        ("heat", "not_visible", "no", "timeout"),
        (None, None, None, None),
    ]
    # eco is not writable: the gateway never writes it
    assert all(s["function"] != "features.eco" for s in data["steps"])
    assert "gateway command: timeout" in out(ctx)


def test_verify_write_needs_the_confirmation_and_a_profile(tmp_path: Path) -> None:
    admin = FakeAdmin(FakeClock())
    ctx = context(tmp_path, admin, [("wrong-id", None)])
    options = build_options(ctx, DEVICE, mode="verify", write=True)
    with pytest.raises(NotConfirmed):
        run_capture(ctx, options)
    assert "command" not in admin.calls and "monitor" not in admin.calls
    admin.profile_id = "AC-like-Missing"
    ctx.environ = {**ctx.environ}
    with pytest.raises(DeviceError) as missing:
        build_options(ctx, "other-device", mode="verify")
    assert missing.value.key == "capture_no_profile"
    with pytest.raises(UsageError):
        build_options(ctx, DEVICE, mode="verify", source="none")


def test_verdicts() -> None:
    assert verdict({"1": True}, {"1": {}}, {"1": True}) == "match"
    assert verdict({"1": True}, {"1": {}, "5": {}}, {"1": True, "5": 2}) == "match_with_others"
    assert verdict({"1": True}, {"1": {}}, {"1": False}) == "mismatch"
    assert verdict({"1": True}, {}, {"1": True}) == "already_set"
    assert verdict({"1": True}, {}, {"1": False}) == "not_visible"


def test_confirm_only_after_a_gateway_write() -> None:
    options = CaptureOptions(DEVICE, ("power",))
    engine = CaptureEngine(
        options,
        Snapshot("dev-1", "t", "3.3", {"1": True}),
        language="en",
        session_id="s",
        started_at="t",
        redaction=RedactionList(),
    )
    engine.initial()
    engine.baseline_done([], Snapshot("dev-1", "t", "3.3", {"1": True}))
    engine.sub_step_started(Snapshot("dev-1", "t", "3.3", {"1": True}))
    with pytest.raises(InvalidStepActionError):
        engine.answer(Confirm("yes"))
    assert engine.answer(Done()).write is None  # a user change, not a gateway write


# --- energy ---------------------------------------------------------------------------


def test_energy_session_names_the_counter_with_meter_readings(tmp_path: Path) -> None:
    admin = FakeAdmin(FakeClock(), {"1": True, "2": 240, "116": 5316, "134": "x", "135": 1})

    def load(admin_: FakeAdmin) -> None:
        admin_.push({"2": 160})
        for value in (5317, 5318, 5320):
            admin_.push({"116": value})

    script: Script = [
        ("", None),  # base state
        ("120,5", None),  # meter at the start
        ("", push(d1=False)),  # off window
        ("120,5", None),  # meter after the off window
        ("", load),  # load window: the counter rises by 4
        ("120.54", None),  # meter: 0.04 kWh
        ("", push(d1=True, d2=240)),  # back to the base state
    ]
    ctx = context(tmp_path, admin, script)
    options = build_options(ctx, DEVICE, mode="energy", energy_off_s=60, energy_load_s=60)
    assert run_capture(ctx, options) == 0
    data = document(tmp_path)
    assert data["mode"] == "energy"
    meters = [s["target_value"] for s in data["steps"] if s["kind"] == "meter"]
    assert meters == [120.5, 120.5, 120.54]
    observed = [s for s in data["steps"] if s["kind"] == "observe"]
    assert [s["window_s"] for s in observed] == [60, 60]
    report = analyze(data["steps"], ignore={"1", "2"})
    assert report is not None and report.counter is not None
    assert (report.counter.dp, report.counter.scale) == ("116", 2)  # 0.01 kWh per step
    assert report.meter_kwh == pytest.approx(0.04) and report.meter_window == "load"
    assert "DP 116" in out(ctx)
    with pytest.raises(UsageError):
        build_options(ctx, DEVICE, mode="energy", energy_off_s=10)


def test_energy_without_a_meter_skips_the_other_readings(tmp_path: Path) -> None:
    admin = FakeAdmin(FakeClock(), {"1": True, "2": 240, "116": 10})
    script: Script = [
        ("", None),
        ("", None),  # no meter
        ("", push(d1=False)),
        ("", push(d116=11)),
        ("", None),
    ]
    ctx = context(tmp_path, admin, script)
    options = build_options(ctx, DEVICE, mode="energy", energy_off_s=60, energy_load_s=60)
    assert run_capture(ctx, options) == 0
    data = document(tmp_path)
    assert [s["kind"] for s in data["steps"]] == ["meter", "observe", "observe"]
    assert data["steps"][0]["status"] == "skipped"  # "no meter", not a reading of null
    assert data["complete"] is True
    report = analyze(data["steps"])
    assert report is not None and report.meter_kwh is None and report.meter_window is None
    assert report.counter is not None and report.counter.scale is None


def test_energy_classification() -> None:
    counter = classify("116", Window((1.0, 1.0), 60), Window((1.0, 2.0, 4.0), 60), 0.003)
    assert (counter.kind, counter.scale) == (COUNTER, 3)  # Wh
    power = classify("20", Window((0.0, 0.0), 60), Window((900.0, 1100.0, 950.0), 3600), 1.0)
    assert (power.kind, power.scale) == (POWER, 0)  # W
    clock = classify("134", Window((1.0, 2.0), 60), Window((2.0, 3.0), 60), None)
    assert clock.kind == NONE  # rises the same with and without load
    falling = classify("7", Window((5.0, 5.0), 60), Window((5.0, 4.0), 60), None)
    assert falling.kind == NONE
    assert analyze([]) is None
    skipped = [
        {"instruction": "energy_off", "status": "skipped"},
        {"instruction": "energy_load", "status": "single_dp"},
    ]
    assert analyze(skipped) is None


def _window(instruction: str, values: list[int], seconds: float) -> dict[str, Any]:
    return {
        "instruction": instruction,
        "status": "single_dp",
        "window_s": seconds,
        "before": {"dps": {"116": values[0]}},
        "events": [{"changed": {"116": value}} for value in values[1:]],
        "after": {"dps": {"116": values[-1]}},
    }


def _reading(instruction: str, kwh: float | None) -> dict[str, Any]:
    status = "skipped" if kwh is None else "meter_reading"
    return {"instruction": instruction, "status": status, "target_value": kwh, "events": []}


def test_energy_power_refreshed_every_two_minutes_with_the_first_and_last_reading() -> None:
    # The shape of a real session: the DP changes once per 2 minutes, goes
    # down when the unit is off, and the middle meter reading was skipped.
    steps = [
        _reading("energy_meter_start", 0.3),
        _window("energy_off", [283, 6562, 73], 180),
        _reading("energy_meter_off", None),
        _window("energy_load", [73, 795, 16166, 33048], 300),
        _reading("energy_meter_load", 0.43),
    ]
    report = analyze(steps)
    assert report is not None and report.counter is None
    assert report.meter_window == "off_load" and report.meter_kwh == pytest.approx(0.13)
    power = report.power
    assert power is not None and (power.dp, power.scale) == ("116", 1)  # 0.1 W
    assert report.to_dict()["candidates"][0]["load"]["values"] == [73, 795, 16166, 33048]
    # The middle reading wins when it is there; a meter that went back is no reading.
    steps[2] = _reading("energy_meter_off", 0.33)
    assert analyze(steps).meter_window == "load"  # type: ignore[union-attr]
    steps[4] = _reading("energy_meter_load", 0.2)
    broken = analyze(steps)
    assert broken is not None and broken.meter_kwh is None and broken.power is not None
    assert broken.power.scale is None


def test_energy_items_and_meter_parsing() -> None:
    items = energy_items(60, 90)
    assert [item.kind for _, item in items] == [
        "meter",
        "observe",
        "meter",
        "observe",
        "meter",
        "setup",
    ]
    assert [item.wait_s for _, item in items if item.kind == "observe"] == [60, 90]
    options = CaptureOptions(DEVICE, mode="energy", items=items)
    engine = CaptureEngine(
        options,
        Snapshot("dev-1", "t", "3.3", {}),
        language="en",
        session_id="s",
        started_at="t",
        redaction=RedactionList(),
    )
    engine.initial()
    engine.baseline_done([], Snapshot("dev-1", "t", "3.3", {}))
    engine.sub_step_started(Snapshot("dev-1", "t", "3.3", {}))
    with pytest.raises(InvalidStepActionError):
        engine.answer(Done("lots"))
    engine.answer(Done("12,25"))
    prompt = engine.sub_step_started(Snapshot("dev-1", "t", "3.3", {})).prompt
    assert prompt is not None and (prompt.kind, prompt.wait_s) == ("observe", 60)
    following = engine.answer(Skip())
    assert following.snapshot_before
    assert engine.steps[0]["target_value"] == 12.25
    with pytest.raises(ValueError):
        CaptureEngine(
            CaptureOptions(DEVICE, mode="warp"),
            Snapshot("dev-1", "t", "3.3", {}),
            language="en",
            session_id="s",
            started_at="t",
            redaction=RedactionList(),
        )


def test_verify_can_check_only_some_functions(tmp_path: Path) -> None:
    """``--steps`` in verify picks functions of the profile; ``features.`` may be left out."""
    ctx = context(tmp_path, FakeAdmin(FakeClock()), [])
    options = build_options(ctx, DEVICE, mode="verify", functions="eco")
    assert options.items is not None
    assert {item.function for _, item in options.items} == {"features.eco"}
    both = build_options(ctx, DEVICE, mode="verify", functions="mode, features.eco")
    assert both.items is not None
    assert next(item.function for _, item in both.items) == "mode"


def test_verify_subset_refuses_unknown_and_unsettable_functions(tmp_path: Path) -> None:
    ctx = context(tmp_path, FakeAdmin(FakeClock()), [])
    with pytest.raises(UsageError) as unknown:
        build_options(ctx, DEVICE, mode="verify", functions="eco,warp")
    assert unknown.value.key == "unknown_functions"
    assert unknown.value.args_["functions"] == "warp"
    # the room temperature cannot be set: nothing is left to verify
    with pytest.raises(UsageError) as nothing:
        build_options(ctx, DEVICE, mode="verify", functions="current_temperature")
    assert nothing.value.key == "unknown_functions"


def test_cli_steps_mean_functions_in_verify_and_steps_in_discover(tmp_path: Path) -> None:
    ctx = context(tmp_path, FakeAdmin(FakeClock()), [])
    verify = build_parser().parse_args(
        ["capture", "--device", DEVICE, "--mode", "verify", "--steps", "warp"]
    )
    with pytest.raises(UsageError) as functions:
        dispatch(verify, ctx)
    assert functions.value.key == "unknown_functions"
    discover = build_parser().parse_args(["capture", "--device", DEVICE, "--steps", "eco_x"])
    with pytest.raises(UsageError) as steps:
        dispatch(discover, ctx)
    assert steps.value.key == "unknown_steps"
