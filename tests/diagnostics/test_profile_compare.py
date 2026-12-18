"""``propose-profile --base`` and the energy functions of a proposal (``profile_compare.py``).

Sessions are built as documents in the capture format; the base is a small
test profile. Every value is a fake test value.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from core.conftest import FakeClock

from diagnostics.conftest import FakeAdmin, Session, make_context
from diagnostics.test_proposal import BASE_B, TERMS, capture_file, step
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import DeviceError, UsageError
from gateway.diagnostics.profile_compare import compare
from gateway.diagnostics.proposal import ProposeOptions, run_propose
from gateway.profiles import parse_profile
from gateway.profiles.library import Access, ProfileSource

BASE: dict[str, Any] = {
    "schema_version": 1,
    "profile": {"id": "AC-like-Test", "display_name": "test profile"},
    "datapoints": {
        "power": {"dp": "1", "type": "boolean", "writable": True, "confidence": "device_read"},
        "mode": {
            "dp": "4",
            "type": "enum",
            "writable": True,
            "values": {"cool": "cold", "heat": "hot"},
            "confidence": "device_read",
        },
        "features.eco": {
            "dp": "101",
            "type": "boolean",
            "writable": True,
            "confidence": "hypothesis",
        },
        "features.turbo": {
            "dp": "8",
            "type": "boolean",
            "writable": False,
            "confidence": "hypothesis",
        },
    },
}


def checked(
    function: str,
    target: Any,
    before: dict[str, Any],
    changes: dict[str, Any],
    expected: dict[str, Any],
    verdict: str,
    *,
    source: str = "smart_life",
    confirmed: str | None = None,
) -> dict[str, Any]:
    record = step(function, target, before, changes, source)
    record |= {"kind": "change", "expected_dps": expected, "verdict": verdict}
    if confirmed is not None:
        record["user_confirmed"] = confirmed
    return record


def energy_steps(rise: int, meter: tuple[float, float, float] | None) -> list[dict[str, Any]]:
    base = {**BASE_B, "116": 1000}
    loaded = {**base, "116": 1000 + rise}
    readings = meter or (None, None, None)
    observe = [
        {
            "function": "energy",
            "kind": "observe",
            "instruction": name,
            "status": "single_dp",
            "window_s": 300,
            "before": {"dps": before},
            "after": {"dps": after},
            "changed_dps": {},
            "events": [],
        }
        for name, before, after in (("energy_off", base, base), ("energy_load", base, loaded))
    ]
    meters: list[dict[str, Any]] = [
        {
            "function": "energy",
            "kind": "meter",
            "instruction": name,
            "status": "meter_reading" if value is not None else "skipped",
            "target_value": value,
            "changed_dps": {},
            "events": [],
        }
        for name, value in zip(
            ("energy_meter_start", "energy_meter_off", "energy_meter_load"), readings, strict=True
        )
    ]
    return [meters[0], observe[0], meters[1], observe[1], meters[2]]


@pytest.fixture
def ctx(tmp_path: Path) -> tuple[CliContext, Session]:
    session = Session()
    return make_context(tmp_path, FakeAdmin(FakeClock()), session, "pl"), session


def write_base(tmp_path: Path) -> Path:
    path = tmp_path / "profiles" / "AC-like-Test.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(BASE, sort_keys=False), encoding="utf-8")
    return path


def test_base_comparison_upgrades_only_with_evidence(
    ctx: tuple[CliContext, Session], tmp_path: Path
) -> None:
    context, session = ctx
    base = dict(BASE_B)
    steps = [
        checked("power", False, base, {"1": False}, {"1": False}, "match"),
        checked(
            "power",
            True,
            {**base, "1": False},
            {"1": True},
            {"1": True},
            "match",
            source="gateway",
            confirmed="yes",
        ),
        checked("mode", "heat", base, {"4": "warm"}, {"4": "hot"}, "mismatch"),
        checked("features.eco", True, base, {"101": 8}, {"101": True}, "match_with_others"),
        checked(
            "features.eco",
            False,
            base,
            {},
            {"101": False},
            "not_visible",
            source="gateway",
            confirmed="no",
        ),
        step("fan_speed", "high", base, {"5": "high"}),
        step("fan_speed", "low", {**base, "5": "high"}, {"5": "low"}),
    ]
    captures = [
        capture_file(tmp_path, "dev-b", steps, base),
        capture_file(tmp_path, "dev-b", energy_steps(4, (10.0, 10.0, 10.04)), base),
    ]
    path = write_base(tmp_path)
    original = path.read_text(encoding="utf-8")
    options = ProposeOptions(tuple(captures), base=path)
    assert run_propose(context, options, terms=TERMS) == 0
    assert path.read_text(encoding="utf-8") == original  # the base is never changed
    out = tmp_path / "data" / "diagnostics" / "proposal-AC-like-Test.yaml"
    merged = yaml.safe_load(out.read_text(encoding="utf-8"))
    points = merged["datapoints"]
    assert (points["power"]["confidence"], points["power"]["physical_confirmation"]) == (
        "device_confirmed_change",
        "write",
    )
    assert points["mode"] == BASE["datapoints"]["mode"]  # a mismatch changes nothing
    # eco: reads match but the gateway write was not seen: device_read, not writable
    assert points["features.eco"]["confidence"] == "device_read"
    assert points["features.eco"]["writable"] is False
    assert points["fan_speed"]["dp"] == "5"  # a new function from the sessions
    energy = points["features.energy_total"]
    assert (energy["dp"], energy["scale"], energy["unit"], energy["hidden"]) == (
        "116",
        2,
        "kWh",
        True,
    )
    assert energy["writable"] is False and energy["confidence"] == "hypothesis"
    text = session.out.getvalue()
    assert text.index("NIEZGODNE  mode") < text.index("ZAPIS OK   power")
    assert "SPRAWDŹ    features.eco" in text and "features.turbo: nie sprawdzona" in text
    profile = parse_profile(merged, "AC-like-Test", ProfileSource.VOLUME, TERMS)
    assert profile.datapoints["features.energy_total"].access is Access.HIDDEN
    assert profile.datapoints["features.eco"].access is Access.READ_ONLY


def test_energy_needs_two_sessions_with_the_same_scale(
    ctx: tuple[CliContext, Session], tmp_path: Path
) -> None:
    context, _ = ctx
    base = dict(BASE_B)
    captures = [
        capture_file(tmp_path, "dev-b", [step("power", "off", base, {"1": False})], base),
        capture_file(tmp_path, "dev-b", energy_steps(4, (1.0, 1.0, 1.04)), base),
        capture_file(tmp_path, "dev-b", energy_steps(6, (2.0, 2.0, 2.06)), base),
    ]
    out = tmp_path / "out.yaml"
    options = ProposeOptions(tuple(captures), "AC-like-Test", out=out)
    assert run_propose(context, options, terms=TERMS) == 0
    energy = yaml.safe_load(out.read_text(encoding="utf-8"))["datapoints"]["features.energy_total"]
    assert (energy["confidence"], energy["physical_confirmation"], energy["scale"]) == (
        "device_read",
        "read",
        2,
    )
    # Without meter readings the scale is unknown and stays out of the profile.
    no_meter = [
        capture_file(tmp_path, "dev-b", [step("power", "off", base, {"1": False})], base),
        capture_file(tmp_path, "dev-b", energy_steps(4, None), base),
    ]
    out2 = tmp_path / "out2.yaml"
    assert (
        run_propose(context, ProposeOptions(tuple(no_meter), "AC-like-Test", out=out2), terms=TERMS)
        == 0
    )
    entry = yaml.safe_load(out2.read_text(encoding="utf-8"))["datapoints"]["features.energy_total"]
    assert "scale" not in entry and entry["confidence"] == "hypothesis"


def test_base_errors(ctx: tuple[CliContext, Session], tmp_path: Path) -> None:
    context, _ = ctx
    base = dict(BASE_B)
    capture = capture_file(tmp_path, "dev-b", [step("power", "off", base, {"1": False})], base)
    with pytest.raises(UsageError) as no_id:
        run_propose(context, ProposeOptions((capture,)), terms=TERMS)
    assert no_id.value.key == "profile_id_needed"
    broken = tmp_path / "broken.yaml"
    broken.write_text("profile: [", encoding="utf-8")
    with pytest.raises(DeviceError) as unreadable:
        run_propose(context, ProposeOptions((capture,), base=broken), terms=TERMS)
    assert unreadable.value.key == "base_unreadable"
    not_profile = tmp_path / "list.yaml"
    not_profile.write_text("- 1\n", encoding="utf-8")
    with pytest.raises(DeviceError):
        run_propose(context, ProposeOptions((capture,), base=not_profile), terms=TERMS)
    path = write_base(tmp_path)
    taken = tmp_path / "taken.yaml"
    taken.write_text("x", encoding="utf-8")
    with pytest.raises(UsageError) as exists:
        run_propose(context, ProposeOptions((capture,), base=path, out=taken), terms=TERMS)
    assert exists.value.key == "profile_exists"


def test_compare_reports_other_dp_and_skips_skipped_steps() -> None:
    base = dict(BASE_B)
    skipped = checked("power", False, base, {}, {"1": False}, "not_visible") | {"status": "skipped"}
    result = compare(BASE, {"power": {"dp": "20", "type": "boolean"}}, [skipped])
    kinds = {(f.kind, f.function) for f in result.findings}
    assert ("other_dp", "power") in kinds
    assert ("not_checked", "power") in kinds
    assert result.datapoints["power"]["dp"] == "1"
    assert json.dumps([f.to_dict() for f in result.ordered()])


MEASURING: dict[str, Any] = {
    **BASE,
    "datapoints": {
        **BASE["datapoints"],
        "current_temperature": {
            "dp": "3",
            "type": "integer",
            "writable": False,
            "scale": 2,
            "confidence": "hypothesis",
            "physical_confirmation": "none",
        },
        "features.light": {"dp": "13", "type": "boolean", "writable": False},
    },
}


def test_a_read_measurement_counts_as_checked() -> None:
    """No step sets the room temperature: being in the reads is its check."""
    power = step("power", False, {"1": True, "3": 2360, "13": True}, {"1": False, "3": 2670})
    result = compare(MEASURING, {}, [power])
    found = {f.function: f for f in result.findings}
    assert found["current_temperature"].kind == "measured"
    assert found["current_temperature"].values == ("2360", "2670")
    assert found["current_temperature"].detail == "2"  # before and after
    entry = result.datapoints["current_temperature"]
    assert entry["confidence"] == "device_read"
    assert entry["physical_confirmation"] == "read"
    assert entry["writable"] is False
    # a read-only switch that never changed is still not checked
    assert found["features.light"].kind == "not_checked"


def test_a_measurement_not_in_any_read_stays_not_checked() -> None:
    power = step("power", False, {"1": True}, {"1": False})
    result = compare(MEASURING, {}, [power])
    kinds = {f.function: f.kind for f in result.findings}
    assert kinds["current_temperature"] == "not_checked"
    assert result.datapoints["current_temperature"]["confidence"] == "hypothesis"


def test_a_measurement_keeps_a_higher_level_and_ignores_text_values() -> None:
    base = copy.deepcopy(MEASURING)
    base["datapoints"]["current_temperature"]["confidence"] = "device_schema"
    base["datapoints"]["current_temperature"]["physical_confirmation"] = "read"
    one = step("power", False, {"1": True, "3": 2400}, {"1": False})
    text = step("power", True, {"1": False, "3": "n/a"}, {"1": True}) | {"after": None}
    result = compare(base, {}, [one, text])
    found = {f.function: f for f in result.findings}
    assert found["current_temperature"].values == ("2400",)
    assert result.datapoints["current_temperature"]["confidence"] == "device_schema"
    assert [f.kind for f in result.ordered()].index("measured") < [
        f.kind for f in result.ordered()
    ].index("not_checked")


HYPOTHESES: dict[str, Any] = {
    **BASE,
    "datapoints": {
        **BASE["datapoints"],
        "features.sleep": {
            "dp": "105",
            "type": "boolean",
            "writable": False,
            "hidden": True,
            "description": "sleep mode (tuya-local)",
            "confidence": "hypothesis",
            "physical_confirmation": "none",
        },
        "features.quiet": {
            "dp": None,
            "type": "boolean",
            "writable": False,
            "hidden": True,
            "confidence": "hypothesis",
            "physical_confirmation": "none",
        },
        "features.filter_dirty": {
            "dp": "110",
            "type": "boolean",
            "writable": False,
            "hidden": True,
            "confidence": "hypothesis",
            "physical_confirmation": "none",
        },
    },
}


def _seen(dp: str, confidence: str = "device_read", writable: bool = False) -> dict[str, Any]:
    return {
        "dp": dp,
        "type": "boolean",
        "writable": writable,
        "confidence": confidence,
        "physical_confirmation": "none",
    }


def test_a_seen_hypothesis_becomes_a_panel_only_function() -> None:
    proposal = {
        "features.sleep": _seen("105", "device_confirmed_change", writable=True),
        "features.quiet": _seen("126"),  # the hypothesis had no DP yet
    }
    result = compare(HYPOTHESES, proposal, [])
    kinds = {f.function: (f.kind, f.detail) for f in result.findings}
    assert kinds["features.sleep"] == ("hypothesis_confirmed", "dp 105")
    assert kinds["features.quiet"] == ("hypothesis_confirmed", "dp 126")
    sleep = result.datapoints["features.sleep"]
    assert "hidden" not in sleep
    assert sleep["local_only"] is True
    assert (sleep["confidence"], sleep["writable"]) == ("device_confirmed_change", True)
    assert sleep["description"] == "sleep mode (tuya-local)"  # kept from the hypothesis
    assert result.datapoints["features.quiet"]["dp"] == "126"
    assert "local_only" in result.comments["features.sleep"][0]
    merged = {**HYPOTHESES, "datapoints": result.datapoints}
    profile = parse_profile(merged, "AC-like-Test", ProfileSource.VOLUME, TERMS)
    assert profile.datapoints["features.sleep"].local_only
    assert not profile.datapoints["features.sleep"].hidden


def test_a_hypothesis_on_another_dp_or_still_unclear_stays_hidden() -> None:
    proposal = {
        "features.filter_dirty": _seen("111"),  # another DP than the hypothesis
        "features.sleep": _seen("105", "hypothesis"),  # the sessions are not sure either
    }
    result = compare(HYPOTHESES, proposal, [])
    kinds = {(f.kind, f.function) for f in result.findings}
    assert ("other_dp", "features.filter_dirty") in kinds
    assert not any(kind == "hypothesis_confirmed" for kind, _ in kinds)
    filter_dirty = HYPOTHESES["datapoints"]["features.filter_dirty"]
    assert result.datapoints["features.filter_dirty"] == filter_dirty
    assert result.datapoints["features.sleep"]["hidden"] is True
    # A hidden function that is not a hypothesis (energy) is not touched either.
    base = copy.deepcopy(HYPOTHESES)
    base["datapoints"]["features.sleep"]["confidence"] = "device_read"
    again = compare(base, {"features.sleep": _seen("105")}, [])
    assert again.datapoints["features.sleep"]["hidden"] is True
    assert not again.findings or all(f.kind != "hypothesis_confirmed" for f in again.findings)
