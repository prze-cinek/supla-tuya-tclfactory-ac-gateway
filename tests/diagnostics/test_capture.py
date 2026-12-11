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
    parse_steps,
    run_capture,
    step_status,
    switch_direction,
)
from gateway.diagnostics.errors import UsageError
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
) -> tuple[int, dict[str, Any], Path, FakeAdmin, Session]:
    admin = FakeAdmin(FakeClock())
    session = Session()
    ctx = make_context(tmp_path, admin, session, language)
    ctx.redaction.add(FAKE_KEY)
    ctx.ask = User(admin, script)
    if before_baseline is not None:
        before_baseline(admin)
    options = CaptureOptions(DEVICE, steps, window_s=15, baseline_s=30, size_limit=size_limit)
    code = run_capture(ctx, options)
    [path] = sorted((tmp_path / "data" / "diagnostics").glob("capture-*.json"))
    return code, json.loads(path.read_text()), path, admin, session


def test_statuses_and_anonymous_file(tmp_path: Path) -> None:
    """T8: single_dp, multiple_dps, not_visible_locally and skipped; no secret in the file."""
    script: list[tuple[str | None, Action | None]] = [
        ("", push(d1=False)),  # power with the remote: one DP
        ("", None),  # power with Smart Life: nothing visible
        ("heat", push(d4="hot", d5="auto", d101=f"{FAKE_KEY} 192.0.2.7")),  # mode: several DPs
        ("", None),  # end of the mode values with the remote
        ("s", None),  # mode with Smart Life skipped
    ]
    code, document, path, admin, session = capture(tmp_path, script, ("power", "mode"), "pl")
    assert code == 0
    statuses = [(s["function"], s["source"], s["status"]) for s in document["steps"]]
    assert statuses == [
        ("power", "remote", "single_dp"),
        ("power", "smart_life", "not_visible_locally"),
        ("mode", "remote", "multiple_dps"),
        ("mode", "smart_life", "skipped"),
    ]
    assert document["steps"][0]["target_value"] == "off"
    assert document["steps"][2]["target_value"] == "heat"
    assert document["complete"] is True
    assert document["device"] == DEVICE_HASH
    text = path.read_text()
    assert FAKE_KEY not in text and "192.0.2.7" not in text
    assert "[REDACTED] <ip>" in text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "podsumowanie" in session.out.getvalue()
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
    _, document, _, _, _ = capture(tmp_path, script, before_baseline=push(d3=23))
    assert document["background_dps"] == ["3"]
    assert [s["status"] for s in document["steps"]] == ["single_dp", "not_visible_locally"]
    assert list(document["steps"][0]["changed_dps"]) == ["1"]


def test_value_loop_of_mode_and_temperature(tmp_path: Path) -> None:
    script: list[tuple[str | None, Action | None]] = [
        ("heat", silent(d4="hot")),  # a change only the after snapshot sees, no event
        ("cool", push(d4="cold")),
        ("", None),
        ("", None),  # mode with Smart Life: no value at all
        ("22,5", silent(d2=225)),  # target temperature with the remote
        ("", None),  # with Smart Life: skipped
    ]
    _, document, _, admin, _ = capture(tmp_path, script, ("mode", "target_temperature"))
    steps = [(s["function"], s["target_value"], s["status"]) for s in document["steps"]]
    assert steps == [
        ("mode", "heat", "single_dp"),
        ("mode", "cool", "single_dp"),
        ("target_temperature", 22.5, "single_dp"),
        ("target_temperature", None, "skipped"),
    ]
    assert document["steps"][0]["changed_dps"] == {"4": {"before": "cold", "after": "hot"}}
    assert document["steps"][1]["events"][0]["changed"] == {"4": "cold"}
    assert admin.calls.count("monitor") == 4  # baseline and three collected sub-steps


def test_quit_and_end_of_input_save_collected_steps(tmp_path: Path) -> None:
    code, document, _, _, session = capture(tmp_path, [("", push(d1=False)), ("q", None)])
    assert code == 0
    assert document["complete"] is False
    assert document["finished_at"] is not None
    assert len(document["steps"]) == 1
    assert "collected steps are saved" in session.out.getvalue()
    _, document, _, _, _ = capture(tmp_path / "eof", [])
    assert document["complete"] is False and document["steps"] == []


def test_ctrl_c_saves_and_exits_1(tmp_path: Path) -> None:
    code, document, _, _, _ = capture(tmp_path, [("", push(d1=False)), ("ctrl-c", None)])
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
    _, document, path, _, session = capture(tmp_path, script, ("power", "eco"), size_limit=7000)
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
    assert admin.calls == []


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
