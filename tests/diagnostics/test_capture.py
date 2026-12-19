"""Tests for the capture wizard (plan Step 8; T8, T14, NFR2.13, NFR10.9).

The wizard runs on ``FakeAdmin``: the monitor stream moves the ``FakeClock``,
so a 15 s window takes no real time, and a scripted user changes the DPS
when the wizard asks. Every value here is a fake test value.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from core.conftest import FakeClock

from diagnostics.conftest import DEVICE, DEVICE_HASH, FakeAdmin, Session, make_context
from gateway.diagnostics.capture import (
    CaptureOptions,
    changed_dps,
    parse_source,
    parse_steps,
    run_capture,
    step_status,
    switch_direction,
    temperature_text,
)
from gateway.diagnostics.capture_script import instruction_ids
from gateway.diagnostics.errors import UsageError
from gateway.diagnostics.messages import MESSAGES
from gateway.diagnostics.snapshots import Snapshot

FAKE_KEY = "fakecapturekey01"
Action = Callable[[FakeAdmin], None]


class User:
    """Answers prompts in order; each answer may change the device first."""

    def __init__(self, admin: FakeAdmin, script: list[tuple[str | None, Action | None]]) -> None:
        self.admin = admin
        self.script = script
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str | None:
        self.prompts.append(prompt)
        if not self.script:
            return None
        answer, action = self.script.pop(0)
        if action is not None:
            action(self.admin)
        if answer == "ctrl-c":
            raise KeyboardInterrupt
        return answer


def push(**changes: Any) -> Action:
    return lambda admin: admin.push({key.lstrip("d"): value for key, value in changes.items()})


def silent(**changes: Any) -> Action:
    def apply(admin: FakeAdmin) -> None:
        admin.dps.update({key.lstrip("d"): value for key, value in changes.items()})

    return apply


def capture(
    tmp_path: Path,
    script: list[tuple[str | None, Action | None]],
    steps: tuple[str, ...] = ("power",),
    language: str = "en",
    size_limit: int = 1024 * 1024,
    before_baseline: Action | None = None,
    sources: tuple[str, ...] = ("smart_life",),
    prepare: bool = True,
) -> tuple[int, dict[str, Any], Path, FakeAdmin, Session, User]:
    """One CLI session; ``prepare`` answers the base state checklist with Enter first."""
    admin = FakeAdmin(FakeClock())
    session = Session()
    ctx = make_context(tmp_path, admin, session, language)
    ctx.redaction.add(FAKE_KEY)
    user = User(admin, [("", None), *script] if prepare else script)
    ctx.ask = user
    if before_baseline is not None:
        before_baseline(admin)
    options = CaptureOptions(
        DEVICE, steps, window_s=15, baseline_s=30, size_limit=size_limit, sources=sources
    )
    code = run_capture(ctx, options)
    [path] = sorted((tmp_path / "data" / "diagnostics").glob("capture-*.json"))
    return code, json.loads(path.read_text()), path, admin, session, user


def test_statuses_and_anonymous_file(tmp_path: Path) -> None:
    """T8: single_dp, multiple_dps, not_visible_locally and skipped; no secret in the file."""
    script: list[tuple[str | None, Action | None]] = [
        ("", push(d1=False)),  # power off: one DP
        ("", None),  # power on: nothing visible
        ("", push(d4="hot", d5="auto", d101=f"{FAKE_KEY} 192.0.2.7")),  # mode heat: several
        ("s", None),  # dry: this model has none
        ("f", None),  # the rest of mode skipped; the return to Cool is still asked for
        ("", push(d4="cold")),  # back to Cool
    ]
    code, document, path, admin, session, user = capture(tmp_path, script, ("power", "mode"), "pl")
    assert code == 0
    steps = [
        (s["function"], s["source"], s["status"], s["target_value"]) for s in document["steps"]
    ]
    assert steps == [
        ("power", "smart_life", "single_dp", "off"),
        ("power", "smart_life", "not_visible_locally", "on"),
        ("mode", "smart_life", "multiple_dps", "heat"),
        ("mode", "smart_life", "skipped", None),
        ("mode", "smart_life", "single_dp", "cool"),
    ]
    assert [s["instruction"] for s in document["steps"]] == [
        "power_off",
        "power_on",
        "mode_heat",
        "mode_dry",
        "mode_cool",
    ]
    assert document["sources"] == ["smart_life"]
    assert document["complete"] is True
    assert document["device"] == DEVICE_HASH
    text = path.read_text()
    assert FAKE_KEY not in text and "192.0.2.7" not in text
    assert "[REDACTED] <ip>" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    out = session.out.getvalue()
    assert "stanie bazowym" in out and "temperatura zadana 24 °C" in out
    assert "podsumowanie" in out
    assert user.prompts[1].startswith("[1/7] Smart Life: Wyłącz klimatyzator.")
    assert user.prompts[-1].startswith("[7/7] Smart Life: Ustaw z powrotem tryb Chłodzenie")
    assert "raw_write" not in admin.calls


def test_background_dps_are_ignored(tmp_path: Path) -> None:
    """T14: a DP that changes by itself in the baseline does not count in a step."""

    def power_off_and_warm_up(admin: FakeAdmin) -> None:
        admin.push({"1": False})
        admin.push({"3": 25})

    script: list[tuple[str | None, Action | None]] = [
        ("", power_off_and_warm_up),
        ("", push(d3=26)),
    ]
    _, document, _, _, _, _ = capture(tmp_path, script, before_baseline=push(d3=23))
    assert document["background_dps"] == ["3"]
    assert [s["status"] for s in document["steps"]] == ["single_dp", "not_visible_locally"]
    assert list(document["steps"][0]["changed_dps"]) == ["1"]


def test_temperature_targets_setup_steps_and_a_typed_value(tmp_path: Path) -> None:
    script: list[tuple[str | None, Action | None]] = [
        ("", silent(d2=230)),  # 23 °C: a change only the after snapshot sees
        ("25", push(d2=250)),  # 25.5 asked; the remote has whole degrees, 25 typed
        ("warm", None),  # not a number: asked again
        ("", push(d2=240)),  # back to 24 °C
        ("", push(d4="hot")),  # setup: switch to Heat (not measured)
        ("f", None),  # no heat setpoints: the return to Cool is still asked for
        ("", push(d4="cold")),  # setup: back to Cool
    ]
    _, document, _, admin, session, user = capture(
        tmp_path, script, ("target_temperature",), before_baseline=silent(d2=240)
    )
    steps = [(s["target_value"], s["status"]) for s in document["steps"]]
    assert steps == [(23, "single_dp"), (25, "single_dp"), (24, "single_dp")]
    assert document["steps"][0]["changed_dps"] == {"2": {"before": 240, "after": 230}}
    assert document["complete"] is True
    assert "Set the target temperature to 25.5 °C (mode Cool)." in user.prompts[2]
    assert "Switch the mode to Heat" in user.prompts[5]
    assert "not a number" in session.out.getvalue()
    assert admin.calls.count("monitor") == 4  # baseline and three measured steps


def test_both_sources_run_the_script_twice(tmp_path: Path) -> None:
    script: list[tuple[str | None, Action | None]] = [
        ("", push(d1=False)),
        ("", push(d1=True)),
        ("", push(d1=False)),
        ("", push(d1=True)),
    ]
    _, document, _, _, _, user = capture(tmp_path, script, sources=("remote", "smart_life"))
    assert [(s["source"], s["target_value"]) for s in document["steps"]] == [
        ("remote", "off"),
        ("remote", "on"),
        ("smart_life", "off"),
        ("smart_life", "on"),
    ]
    assert document["sources"] == ["remote", "smart_life"]
    assert user.prompts[1].startswith("[1/4] Remote:")
    assert user.prompts[3].startswith("[3/4] Smart Life:")


def test_quit_and_end_of_input_save_collected_steps(tmp_path: Path) -> None:
    code, document, _, _, session, _ = capture(tmp_path, [("", push(d1=False)), ("q", None)])
    assert code == 0
    assert document["complete"] is False
    assert document["finished_at"] is not None
    assert len(document["steps"]) == 1
    assert "collected steps are saved" in session.out.getvalue()
    _, document, _, admin, _, _ = capture(tmp_path / "eof", [], prepare=False)
    assert document["complete"] is False and document["steps"] == []
    assert document["baseline"] is None
    assert "monitor" not in admin.calls  # ended at the base state checklist
    _, document, _, _, _, _ = capture(tmp_path / "q", [("q", None)], prepare=False)
    assert document["steps"] == [] and document["complete"] is False


def test_ctrl_c_saves_and_exits_1(tmp_path: Path) -> None:
    code, document, _, _, _, _ = capture(tmp_path, [("", push(d1=False)), ("ctrl-c", None)])
    assert code == 1
    assert len(document["steps"]) == 1
    assert document["complete"] is False


def test_size_limit_ends_the_session(tmp_path: Path) -> None:
    big = "x" * 1500
    script: list[tuple[str | None, Action | None]] = [
        ("", push(d1=False, d101=big)),
        ("", push(d1=True, d101=big + "y")),
        ("", None),
    ]
    _, document, path, _, session, _ = capture(tmp_path, script, ("power", "eco"), size_limit=7000)
    assert document["size_limit_reached"] is True
    assert document["complete"] is False
    assert path.stat().st_size <= 7000
    assert "the session ends here" in session.out.getvalue()


def test_options_are_checked(tmp_path: Path) -> None:
    admin = FakeAdmin(FakeClock())
    ctx = make_context(tmp_path, admin, Session())
    with pytest.raises(UsageError) as caught:
        run_capture(ctx, CaptureOptions(DEVICE, window_s=4))
    assert caught.value.args_ == {"name": "--window", "minimum": 5}
    with pytest.raises(UsageError):
        run_capture(ctx, CaptureOptions(DEVICE, baseline_s=1))
    with pytest.raises(UsageError) as caught:
        parse_steps("power,warp")
    assert caught.value.key == "unknown_steps"
    assert parse_steps("fresh, fresh_fan") == ("fresh", "fresh_fan")
    assert parse_source(None) == ("smart_life",)
    assert parse_source("both") == ("remote", "smart_life")
    with pytest.raises(UsageError) as caught:
        parse_source("cloud")
    assert caught.value.key == "unknown_source"
    assert admin.calls == []


def test_temperature_text_and_guide_texts_in_both_languages() -> None:
    assert temperature_text(25.5, "pl") == "25,5 °C"
    assert temperature_text(24, "en") == "24 °C"
    ids = instruction_ids()
    panel = Path(__file__).resolve().parents[2] / "gateway" / "panel" / "static" / "i18n"
    for language in ("en", "pl"):
        missing = [key for key in ids if f"guide_{key}" not in MESSAGES[language]]
        assert missing == [], language
        texts = json.loads((panel / language / "capture.json").read_text(encoding="utf-8"))
        missing = [key for key in ids if f"capture_guide.{key}" not in texts]
        assert missing == [], f"panel {language}"
        # the same placeholders in the CLI and the panel text
        for key in ids:
            assert ("{value}" in MESSAGES[language][f"guide_{key}"]) == (
                "{value}" in texts[f"capture_guide.{key}"]
            ), key


def test_step_helpers() -> None:
    before = Snapshot("dev-1", "t", "3.3", {"1": True, "7": False, "9": True})
    after = Snapshot("dev-1", "t", "3.3", {"1": True, "7": True, "9": False, "200": 1})
    changed = changed_dps(before, after, [{"changed": {"1": False}}], ["9"])
    assert changed == {
        "1": {"before": True, "after": False},
        "7": {"before": False, "after": True},
        "200": {"before": None, "after": 1},
    }
    assert step_status(changed) == "multiple_dps"
    assert step_status({}) == "not_visible_locally"
    assert switch_direction({"7": {"before": False, "after": True}}) == "on"
    assert switch_direction({"1": {"before": True, "after": False}}) == "off"
    assert switch_direction(changed) is None
