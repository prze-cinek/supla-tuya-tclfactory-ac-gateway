"""Hypotheses of a profile: the plan (steps, DPs to watch) and a discover session of its steps."""

from __future__ import annotations

import pytest

from gateway.diagnostics.capture_script import STEPS
from gateway.diagnostics.capture_verify import HypothesisPlan, hypothesis_plan
from gateway.profiles import ProfileLibrary
from gateway.profiles.library import parse_profile
from panel.conftest import DEVICE_ID, GATEWAY_YAML, PanelFactory, PanelSetup

PROFILE_ID = "test-sim-hypotheses"
PROFILE = """\
schema_version: 1
profile:
  id: test-sim-hypotheses
  display_name: Simulated air conditioner with hypotheses (tests only)
  model_family: simulated
  test_only: true
datapoints:
  power:
    dp: "1"
    type: boolean
    writable: true
    confidence: device_schema
    physical_confirmation: none
  features.sleep:
    dp: "105"
    type: boolean
    writable: false
    hidden: true
    confidence: hypothesis
    physical_confirmation: none
  features.fault_code:
    dp: "20"
    type: integer
    writable: false
    hidden: true
    confidence: hypothesis
    physical_confirmation: none
"""
URL = f"/api/v1/diagnostics/{DEVICE_ID}"


@pytest.fixture
def panel_setup(panel_setup: PanelSetup) -> PanelSetup:
    profiles = panel_setup.paths.volume_profiles
    profiles.mkdir(mode=0o700)
    (profiles / f"{PROFILE_ID}.yaml").write_text(PROFILE, encoding="utf-8")
    panel_setup.paths.config.write_text(
        GATEWAY_YAML.replace("profile: test-sim-ac", f"profile: {PROFILE_ID}"), encoding="utf-8"
    )
    return panel_setup


def test_the_plans_of_the_shipped_profiles() -> None:
    library = ProfileLibrary()
    fresh = hypothesis_plan(library.get("AC-like-Fresh"))
    # sleep and eco are functions since 2026-12-20, light, beep, uv and gentle
    # wind since 2026-12-21; the louver positions since 2026-12-22;
    # the other bits of DP 123 are hypotheses with a step; the read-only tiles are not in the plan
    assert fresh.steps == (
        "cleaning",
        "auto_brightness",
        "anti_mould",
        "anti_frost",
    )
    assert fresh.watch == (
        ("features.power_management", "119"),
        ("features.generator_mode", "120"),
        ("features.energy_limit", "129"),
        ("features.heat_cool", "132"),
    )
    teta = hypothesis_plan(library.get("AC-like-Teta"))
    # gentle wind, anti-mould and sleep: the capture session of 2026-12-21
    assert teta.steps == ()
    # the filter and the outdoor temperature are read-only tiles since 2026-12-21; the
    # compressor and the outdoor fan went back to hidden on 2026-12-23
    assert {name for name, _ in teta.watch} == {
        "features.fan_auto",
        "features.outdoor_fan_speed",
        "features.compressor_frequency",
    }
    assert all(step in STEPS for step in fresh.steps)


def test_only_hidden_hypotheses_count() -> None:
    """A visible hypothesis or a hidden energy reading is not in the plan; no hypotheses, empty."""
    profile = parse_profile(
        {
            "schema_version": 1,
            "profile": {"id": "test-plan", "model_family": "any"},
            "datapoints": {
                "features.eco": {
                    "dp": "8",
                    "type": "boolean",
                    "writable": False,
                    "confidence": "hypothesis",
                },
                "features.energy_total": {
                    "dp": "116",
                    "type": "integer",
                    "writable": False,
                    "hidden": True,
                    "unit": "kWh",
                    "confidence": "device_read",
                },
            },
        },
        "test-plan",
    )
    assert hypothesis_plan(profile) == HypothesisPlan((), ())
    assert HypothesisPlan(("sleep",), (("features.x", None),)).to_dict() == {
        "steps": ["sleep"],
        "watch": [{"function": "features.x", "dp": None}],
    }


async def test_the_panel_gives_the_plan_and_starts_only_its_steps(
    make_panel: PanelFactory,
) -> None:
    harness = await make_panel()
    await harness.login()
    answer = await harness.client.get(f"{URL}/hypotheses")
    assert answer.status == 200
    assert await answer.json() == {
        "device_id": DEVICE_ID,
        "profile_id": PROFILE_ID,
        "steps": ["sleep"],
        "watch": [{"function": "features.fault_code", "dp": "20"}],
    }
    started = await harness.post(f"{URL}/capture", {"language": "pl", "functions": ["sleep"]})
    assert started.status == 201, await started.text()
    session = await started.json()
    assert session["mode"] == "discover" and session["total_steps"] == 2  # on, then off
    await harness.post(
        f"/api/v1/diagnostics/capture/{session['capture_id']}/step", {"action": "abort"}
    )


async def test_unknown_steps_devices_and_no_login(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    assert (await harness.client.get(f"{URL}/hypotheses")).status == 401
    await harness.login()
    unknown = await harness.post(f"{URL}/capture", {"functions": ["warp"]})
    assert unknown.status == 422 and (await unknown.json())["field"] == "functions"
    empty = await harness.post(f"{URL}/capture", {"functions": []})
    assert empty.status == 422
    missing = await harness.client.get("/api/v1/diagnostics/no-such/hypotheses")
    assert missing.status == 404
