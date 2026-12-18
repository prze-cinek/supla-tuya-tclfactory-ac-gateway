"""The new-device checklist built from capture evidence (S5 "Nowe urządzenie").

- ``PanelCaptureDriver.evidence_for``: the functions seen in the finished
  sessions of one device, the best confidence first and a later session on
  a tie; running sessions and other devices are left out;
- ``api._checklist``: ``confirmed`` for a writable confidence, ``seen`` for
  other evidence, then the profile, the best match and ``unknown``;
- the report of a device with a finished discover session carries the
  proposal YAML.

The driver runs on ``FakeCaptureCore`` and the manual clock; the report
runs on the full panel with the fake transport. Every value is a test value.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from core.conftest import FakeClock, settle, wait_for

from gateway.core import CoreRuntime
from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import PanelCore
from gateway.panel.api import CHECKLIST, _checklist
from gateway.panel.capture import PanelCaptureDriver
from gateway.profiles.library import ProfileLibrary
from panel.capture_fakes import FakeCaptureCore
from panel.conftest import PanelFactory, make_test_secret

DEVICE = "salon"
DPS = {"1": True, "2": 23, "3": 24, "4": "cold"}
NEW_ID = "new-unit"


def _driver(tmp_path: Path, clock: FakeClock, core: FakeCaptureCore) -> PanelCaptureDriver:
    return PanelCaptureDriver(
        cast(PanelCore, core), RedactionList(), clock, tmp_path / "diagnostics"
    )


async def _advance(clock: FakeClock, seconds: float) -> None:
    await settle(2)
    clock.advance(seconds)
    await settle(3)


async def _power_session(
    driver: PanelCaptureDriver, clock: FakeClock, core: FakeCaptureCore, value: bool
) -> str:
    """A finished power session: the user switches the unit with the remote."""
    handle = await driver.start(DEVICE, "en", ("power",))
    await _advance(clock, 30)
    await driver.act(handle.capture_id, "done")
    core.push({"1": value})
    await _advance(clock, 15)
    await driver.act(handle.capture_id, "skip")
    assert handle.finished
    return handle.capture_id


@pytest.fixture
def core() -> FakeCaptureCore:
    return FakeCaptureCore(DEVICE, DPS)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


# --- evidence_for ---------------------------------------------------------------------


async def test_a_finished_session_gives_evidence_for_its_device_only(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    assert driver.evidence_for(DEVICE) == {}
    capture_id = await _power_session(driver, clock, core, False)
    evidence = driver.evidence_for(DEVICE)
    assert set(evidence) == {"power"}
    assert evidence["power"]["dps"] == ["1"]
    assert evidence["power"]["capture_id"] == capture_id
    assert isinstance(evidence["power"]["confidence"], str)
    assert "rank" not in evidence["power"]
    assert driver.evidence_for("other-device") == {}


async def test_a_running_or_empty_session_gives_no_evidence(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    handle = await driver.start(DEVICE, "en", ("power",))
    await _advance(clock, 30)
    assert not handle.finished
    assert driver.evidence_for(DEVICE) == {}  # still running
    await driver.act(handle.capture_id, "skip")  # nothing observed in either sub-step
    await driver.act(handle.capture_id, "skip")
    assert handle.finished
    assert driver.evidence_for(DEVICE) == {}


async def test_a_later_session_wins_a_tie_of_confidence(
    tmp_path: Path, clock: FakeClock, core: FakeCaptureCore
) -> None:
    driver = _driver(tmp_path, clock, core)
    first = await _power_session(driver, clock, core, False)
    first_confidence = driver.evidence_for(DEVICE)["power"]["confidence"]
    second = await _power_session(driver, clock, core, True)
    assert first != second
    evidence = driver.evidence_for(DEVICE)
    assert evidence["power"]["capture_id"] == second
    assert evidence["power"]["confidence"] == first_confidence


# --- _checklist ------------------------------------------------------------------------


def test_the_checklist_marks_confirmed_seen_profile_likely_and_unknown() -> None:
    evidence = {
        "power": {"confidence": "device_confirmed_change", "dps": ["1"], "capture_id": "c-1"},
        "mode": {"confidence": "hypothesis", "dps": ["4"], "capture_id": "c-2"},
        "features.light": {"confidence": "device_read", "dps": ["9"], "capture_id": "c-2"},
    }
    profile = ProfileLibrary().get("test-sim-ac")
    best = {
        "functions": [
            {"function": "fan_speed", "dps": ["5"], "result": "match"},
            {"function": "swing", "dps": ["113"], "result": "different"},
        ]
    }
    rows = {row["function"]: row for row in _checklist(evidence, profile, best)}
    assert [row["function"] for row in _checklist(evidence, profile, best)] == [
        *CHECKLIST,
        "features.light",  # seen in a capture, not in the fixed list: last
    ]
    assert rows["power"] == {"function": "power", "status": "confirmed", **evidence["power"]}
    assert rows["mode"]["status"] == "seen"
    assert rows["features.light"]["status"] == "confirmed"
    assert rows["target_temperature"]["status"] == "profile"
    assert rows["fan_speed"] == {"function": "fan_speed", "status": "likely", "dps": ["5"]}
    assert rows["swing"] == {"function": "swing", "status": "unknown"}


def test_the_checklist_of_a_diagnostic_device_without_a_match() -> None:
    diagnostic = ProfileLibrary().get("diagnostic-only")
    rows = _checklist({}, diagnostic, None)
    assert {row["status"] for row in rows} == {"unknown"}
    assert [row["function"] for row in rows] == list(CHECKLIST)
    assert {row["status"] for row in _checklist({}, None, {})} == {"unknown"}


# --- the report with a finished discover session ---------------------------------------


async def test_the_report_carries_the_proposal_of_a_finished_discover_session(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    body = {
        "id": NEW_ID,
        "name": "New unit",
        "address": "192.0.2.30",
        "profile_id": "diagnostic-only",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }
    assert (await harness.post("/api/v1/devices", body)).status == 201
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) == "online")
    started = await harness.post(f"/api/v1/diagnostics/{NEW_ID}/capture", {"language": "en"})
    capture_id = (await started.json())["capture_id"]
    await harness.post(f"/api/v1/diagnostics/capture/{capture_id}/step", {"action": "abort"})

    answer = await harness.client.get(f"/api/v1/diagnostics/{NEW_ID}/report")
    assert answer.status == 200
    text = await answer.text()
    for secret in (body["device_id"], body["local_key"], body["address"]):
        assert secret not in text
    report: dict[str, Any] = json.loads(text)
    assert isinstance(report["proposal_yaml"], str) and "datapoints" in report["proposal_yaml"]
    assert report["profile_id"] == "diagnostic-only"
