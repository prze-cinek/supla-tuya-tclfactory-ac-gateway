"""Tests for ``propose-profile`` and ``validate-profile`` (plan Step 9; T9, T10, NFR10.8).

Capture files are built in the format the wizard writes; the schema is
``tests/fixtures/fake-cloud-schema.json`` with fake ids and keys.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from core.conftest import FakeClock

from diagnostics.conftest import FakeAdmin, Session, make_context
from gateway.diagnostics.capture_script import SCRIPT, STEPS, function_key
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import DeviceError, UsageError
from gateway.diagnostics.proposal import ProposeOptions, consistent_pairs, run_propose
from gateway.diagnostics.validate import run_validate, validate_file
from gateway.profiles import parse_profile
from gateway.transport.base import device_hash

SCHEMA = Path(__file__).resolve().parents[1] / "fixtures" / "fake-cloud-schema.json"
FAMILY_B = device_hash("fakedevice0000000b01")
FAMILY_A = device_hash("fakedevice0000000a01")
TERMS = ("rotenso", "tcl")
BASE_B: dict[str, Any] = {"1": True, "2": 230, "3": 24, "4": "cold", "5": "low", "101": 7}
BASE_A: dict[str, Any] = {"1": True, "2": 2300, "7": False, "9": False, "12": True}


def step(
    function: str,
    target: Any,
    before: dict[str, Any],
    changes: dict[str, Any],
    source: str = "remote",
) -> dict[str, Any]:
    after = {**before, **changes}
    changed = {dp: {"before": before.get(dp), "after": value} for dp, value in changes.items()}
    status = {0: "not_visible_locally", 1: "single_dp"}.get(len(changed), "multiple_dps")
    return {
        "function": function,
        "source": source,
        "target_value": target,
        "status": status,
        "before": {"device": "x", "dps": before},
        "after": {"device": "x", "dps": after},
        "changed_dps": changed,
        "events": [],
    }


def capture_file(
    tmp_path: Path, device: str, steps: list[dict[str, Any]], base: dict[str, Any]
) -> Path:
    document = {
        "kind": "capture",
        "format": 1,
        "device": device,
        "baseline": {"before": {"dps": base}, "after": {"dps": base}, "events": []},
        "background_dps": [],
        "steps": steps,
    }
    path = tmp_path / f"capture-{device}-{len(list(tmp_path.glob('capture-*')))}.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def family_b_steps() -> list[dict[str, Any]]:
    base = dict(BASE_B)
    return [
        step("power", "off", base, {"1": False}),
        step("power", "on", {**base, "1": False}, {"1": True}),
        step("target_temperature", 22, base, {"2": 220}),
        step("mode", "heat", base, {"4": "hot"}),
        step("mode", "cool", {**base, "4": "hot"}, {"4": "cold"}),
        step("fan_speed", "high", base, {"5": "high"}),
        step("fan_speed", "low", {**base, "5": "high"}, {"5": "low"}),
        step("fresh", None, base, {}),
    ]


@pytest.fixture
def ctx(tmp_path: Path) -> tuple[CliContext, Session]:
    session = Session()
    return make_context(tmp_path, FakeAdmin(FakeClock()), session), session


def propose(ctx: CliContext, tmp_path: Path, captures: list[Path], **extra: Any) -> dict[str, Any]:
    out = extra.pop("out", tmp_path / "profiles" / "AC-like-Fresh.yaml")
    options = ProposeOptions(
        tuple(captures), extra.pop("profile_id", "AC-like-Fresh"), out=out, **extra
    )
    assert run_propose(ctx, options, terms=TERMS) == 0
    document: dict[str, Any] = yaml.safe_load(out.read_text(encoding="utf-8"))
    return document


def test_levels_from_capture_and_schema(ctx: tuple[CliContext, Session], tmp_path: Path) -> None:
    """T9: confirmed change, schema range and scale, inferred values, schema-only functions."""
    context, session = ctx
    path = capture_file(tmp_path, FAMILY_B, family_b_steps(), BASE_B)
    out = tmp_path / "profiles" / "AC-like-Fresh.yaml"
    profile = propose(context, tmp_path, [path], schema=SCHEMA)
    points = profile["datapoints"]
    assert points["power"] == {
        "dp": "1",
        "type": "boolean",
        "writable": True,
        "confidence": "device_confirmed_change",
    }
    assert points["mode"]["values"] == {"heat": "hot", "cool": "cold"}
    assert points["mode"]["confidence"] == "device_confirmed_change"
    temperature = points["target_temperature"]
    assert (temperature["scale"], temperature["minimum"], temperature["maximum"]) == (1, 16, 88)
    assert temperature["step"] == 0.5
    assert points["fan_speed"]["confidence"] == "device_read"  # no schema: inferred
    assert points["fan_speed"]["values"] == {"high": "high", "low": "low"}
    assert points["current_temperature"]["confidence"] == "device_schema"
    assert points["current_temperature"]["writable"] is False
    assert points["features.fresh"] == {
        "dp": None,
        "type": "boolean",
        "writable": False,
        "confidence": "unverified",
    }
    text = out.read_text(encoding="utf-8")
    assert f"evidence devices: {FAMILY_B}" in text
    assert "inferred" in text
    for secret in ("fakedevice0000000b01", "fake-key-b-0001", "fake-uuid-b-0001", "192.0.2.21"):
        assert secret not in text
        assert secret not in session.out.getvalue()
    parse_profile(profile, "AC-like-Fresh", forbidden_terms=TERMS)


def test_composite_mode_from_flag_steps(ctx: tuple[CliContext, Session], tmp_path: Path) -> None:
    """T9: several boolean DPs in mode steps give a composite mapping (BR6.4)."""
    base = dict(BASE_A)
    steps = [
        step("mode", "auto", base, {"7": True, "12": False}),
        step("mode", "heat", {**base, "7": True, "12": False}, {"7": False, "12": True}),
        step("mode", "dry", base, {"9": True, "12": False}),
    ]
    path = capture_file(tmp_path, FAMILY_A, steps, base)
    profile = propose(
        context := ctx[0],
        tmp_path,
        [path],
        schema=SCHEMA,
        profile_id="AC-like-Teta",
        out=tmp_path / "AC-like-Teta.yaml",
    )
    mode = profile["datapoints"]["mode"]
    assert mode["type"] == "composite"
    assert mode["dps"] == ["7", "9", "12"]
    assert mode["values"]["heat"] == {"7": False, "9": False, "12": True}
    assert mode["confidence"] == "device_confirmed_change"
    assert mode["writable"] is True
    assert profile["datapoints"]["power"]["confidence"] == "device_schema"
    assert context is ctx[0]


def test_contradicting_devices_give_hypothesis(
    ctx: tuple[CliContext, Session], tmp_path: Path
) -> None:
    """SC-U3-1: another DP for the same function on two devices."""
    context, session = ctx
    first = capture_file(
        tmp_path, "dev-00000001", [step("power", "off", BASE_B, {"1": False})], BASE_B
    )
    second = capture_file(
        tmp_path, "dev-00000002", [step("power", "off", {"20": True}, {"20": False})], {"20": True}
    )
    third = capture_file(
        tmp_path, "dev-00000003", [step("power", "off", BASE_B, {"1": False})], BASE_B
    )
    profile = propose(context, tmp_path, [first, second, third])
    power = profile["datapoints"]["power"]
    assert (power["dp"], power["confidence"], power["writable"]) == ("1", "hypothesis", False)
    assert "conflicting evidence for power" in session.out.getvalue()


def test_conflicting_targets_and_pairs() -> None:
    assert consistent_pairs([("cool", "cold"), ("heat", "hot")]) == (
        {"cool": "cold", "heat": "hot"},
        True,
    )
    assert consistent_pairs([("cool", "cold"), ("heat", "cold")])[1] is False
    assert consistent_pairs([("cool", "cold"), ("cool", "hot")])[1] is False
    assert consistent_pairs([(None, "cold")]) == ({}, False)


def test_profile_id_rules_and_inputs(ctx: tuple[CliContext, Session], tmp_path: Path) -> None:
    context, _ = ctx
    path = capture_file(tmp_path, FAMILY_B, family_b_steps(), BASE_B)
    out = tmp_path / "x.yaml"
    with pytest.raises(DeviceError) as brand:
        run_propose(context, ProposeOptions((path,), "Rotenso-Fresh", out=out), terms=TERMS)
    assert (brand.value.key, brand.value.exit_code) == ("brand_in_profile_id", 1)
    with pytest.raises(UsageError):
        run_propose(context, ProposeOptions((path,), "bad id", out=out), terms=TERMS)
    not_capture = tmp_path / "snapshot.json"
    not_capture.write_text('{"kind": "snapshot", "dps": {}}')
    with pytest.raises(DeviceError) as caught:
        run_propose(context, ProposeOptions((not_capture,), "AC-like-X", out=out), terms=TERMS)
    assert caught.value.key == "not_a_capture"
    empty = capture_file(tmp_path, FAMILY_B, [step("fresh", None, BASE_B, {})], BASE_B)
    with pytest.raises(DeviceError) as caught:
        run_propose(context, ProposeOptions((empty,), "AC-like-X", out=out), terms=TERMS)
    assert caught.value.key == "no_evidence"
    out.write_text("existing")
    with pytest.raises(UsageError) as exists:
        run_propose(context, ProposeOptions((path,), "AC-like-X", out=out), terms=TERMS)
    assert exists.value.key == "profile_exists"


def write_profile(tmp_path: Path, name: str, datapoints: dict[str, Any]) -> Path:
    path = tmp_path / f"{name}.yaml"
    document = {"schema_version": 1, "profile": {"id": name}, "datapoints": datapoints}
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


COMPOSITE = {
    "type": "composite",
    "dps": ["7", "12"],
    "writable": False,
    "confidence": "hypothesis",
    "values": {"auto": {"7": True, "12": False}, "heat": {"7": False, "12": True}},
}


def test_validate_profile_reports_inconsistent_composite(
    ctx: tuple[CliContext, Session], tmp_path: Path
) -> None:
    """T10: a set with other DPs and two equal sets are errors with the function name."""
    context, session = ctx
    broken = {
        **COMPOSITE,
        "values": {
            "auto": {"7": True, "12": False},
            "heat": {"7": True, "12": False},
            "dry": {"7": True, "9": False},
        },
    }
    path = write_profile(tmp_path, "AC-like-Broken", {"mode": broken})
    assert run_validate(context, path) == 1
    printed = session.out.getvalue()
    assert "datapoints.mode.values.heat" in printed
    assert "datapoints.mode.values.dry" in printed
    good = write_profile(tmp_path, "AC-like-Good", {"mode": COMPOSITE})
    assert run_validate(context, good) == 0
    renamed = tmp_path / "other-name.yaml"
    renamed.write_text(good.read_text())
    assert [i.field for i in validate_file(renamed, terms=TERMS)] == ["profile.id"]
    broken_yaml = tmp_path / "AC-like-Yaml.yaml"
    broken_yaml.write_text("schema_version: [1\n")
    assert validate_file(broken_yaml, terms=TERMS)[0].expected == "valid YAML"


def test_validate_profile_on_a_snapshot(ctx: tuple[CliContext, Session], tmp_path: Path) -> None:
    context, session = ctx
    datapoints = {
        "mode": COMPOSITE,
        "target_temperature": {
            "dp": "2",
            "type": "integer",
            "writable": False,
            "confidence": "device_schema",
            "scale": 2,
            "minimum": 16,
            "maximum": 31,
        },
        "fan_speed": {
            "dp": "5",
            "type": "enum",
            "writable": False,
            "confidence": "hypothesis",
            "values": {"low": "low"},
        },
    }
    path = write_profile(tmp_path, "AC-like-Snap", datapoints)
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps({"device": "dev-1", "dps": {"2": 2300, "7": False, "12": True}}))
    assert run_validate(context, path, snapshot) == 0
    snapshot.write_text(
        json.dumps({"device": "dev-1", "dps": {"5": "turbo", "7": True, "12": True}})
    )
    issues = validate_file(path, snapshot, terms=TERMS)
    assert sorted(issue.field for issue in issues) == ["datapoints.fan_speed", "datapoints.mode"]
    assert "AC-like-Snap.yaml: OK" in session.out.getvalue()


def test_extras_of_any_model_and_the_other_step(
    ctx: tuple[CliContext, Session], tmp_path: Path
) -> None:
    """light, beep, health, cleaning, gentle wind become features; "other" never does."""
    context, _ = ctx
    base = {**BASE_B, "13": True, "16": True, "26": False, "105": False}
    steps = [
        *family_b_steps(),
        step("light", "off", base, {"13": False}),
        step("light", "on", {**base, "13": False}, {"13": True}),
        step("beep", "off", base, {"16": False}),
        step("health", "on", base, {"26": True}),
        step("gentle_wind", "on", base, {"105": True}),
        step("other", None, base, {"105": True}),
        step("other", None, {**base, "105": True}, {"105": False}),
    ]
    path = capture_file(tmp_path, FAMILY_B, steps, base)
    points = propose(context, tmp_path, [path])["datapoints"]
    assert points["features.light"]["dp"] == "13"
    assert points["features.light"]["type"] == "boolean"
    assert points["features.beep"]["dp"] == "16"
    assert points["features.health"]["dp"] == "26"
    assert points["features.gentle_wind"]["dp"] == "105"
    assert "other" not in points and "features.other" not in points
    # cleaning was not in the session: no entry from nothing
    assert "features.cleaning" not in points


def test_new_steps_have_texts_and_the_right_base_order() -> None:
    assert SCRIPT["light"][0].target == "off" and SCRIPT["light"][-1].restore
    assert SCRIPT["health"][0].target == "on"
    assert [item.instruction for item in SCRIPT["other"]] == ["other_change", "other_restore"]
    assert STEPS[-1] == "other"
    assert [item.target for item in SCRIPT["sleep"]] == ["on", "off"]
    assert SCRIPT["sleep"][-1].restore
    for name in ("light", "beep", "health", "cleaning", "gentle_wind", "sleep"):
        assert function_key(name) == f"features.{name}"
    assert function_key("other") == "other"
