"""The new-device wizard API: discovery, matching, checklist, profile save and switch, report."""

from __future__ import annotations

import json
from typing import Any

from core.conftest import wait_for

from gateway.core import CoreRuntime
from gateway.state.model import DeviceBusyError
from gateway.transport.base import DiscoveredDevice
from panel.conftest import (
    DEVICE_ID,
    PanelFactory,
    ScriptedCore,
    make_test_secret,
)

NEW_ID = "new-unit"


async def _logged_in(make_panel: PanelFactory, core: Any = None) -> Any:
    harness = await make_panel(core=core)
    await harness.login()
    return harness


def _diagnostic_device() -> dict[str, Any]:
    return {
        "id": NEW_ID,
        "name": "New unit",
        "address": "192.0.2.30",
        "profile_id": "diagnostic-only",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }


async def _code(response: Any) -> tuple[int, str]:
    return response.status, (await response.json())["code"]


async def test_discovery_lists_devices_and_marks_configured_ones(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    scripted = ScriptedCore(panel_core)
    scripted.values["discover"] = [
        DiscoveredDevice("192.0.2.41", "3.4", None, "dev-0000aaaa"),
        DiscoveredDevice("192.0.2.40", "3.3", "test-product", "dev-0000bbbb"),
    ]
    scripted.values["device_hashes"] = {"dev-0000bbbb": DEVICE_ID}
    harness = await _logged_in(make_panel, scripted)
    answer = await harness.post("/api/v1/discovery", {"timeout_s": 2})
    assert answer.status == 200
    devices = (await answer.json())["devices"]
    assert [item["address"] for item in devices] == ["192.0.2.40", "192.0.2.41"]
    assert [item["configured_device"] for item in devices] == [DEVICE_ID, None]
    assert await _code(await harness.post("/api/v1/discovery", {"timeout_s": "x"})) == (
        422,
        "validation_error",
    )
    scripted.failures["discover"] = DeviceBusyError("already running")
    assert await _code(await harness.post("/api/v1/discovery")) == (409, "busy")


async def test_discovery_range_is_checked_by_the_core(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    too_long = await harness.post("/api/v1/discovery", {"timeout_s": 600})
    assert await _code(too_long) == (422, "validation_error")
    empty = await harness.post("/api/v1/discovery", {"timeout_s": 1})
    assert (empty.status, (await empty.json())["devices"]) == (200, [])


async def test_onboarding_ranks_profiles_and_builds_the_checklist(
    make_panel: PanelFactory,
) -> None:
    harness = await _logged_in(make_panel)
    answer = await harness.client.get(f"/api/v1/diagnostics/{DEVICE_ID}/onboarding")
    assert answer.status == 200
    data = await answer.json()
    assert (data["profile_id"], data["diagnostic_only"]) == ("test-sim-ac", False)
    assert data["dps"] and len(data["matches"]) <= 3
    assert data["matches"][0]["profile_id"] == "test-sim-ac"
    assert data["matches"][0]["score"] == 1.0
    rows = {row["function"]: row for row in data["checklist"]}
    assert rows["power"]["status"] == "profile"
    assert {"power", "mode", "target_temperature"} <= set(rows)
    assert data["captures"] == []
    missing = await harness.client.get("/api/v1/diagnostics/none/onboarding")
    assert missing.status == 404


async def test_save_a_proposal_and_switch_a_diagnostic_device(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    assert (await harness.post("/api/v1/devices", _diagnostic_device())).status == 201
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) == "online")
    onboarding = await (await harness.client.get(f"/api/v1/diagnostics/{NEW_ID}/onboarding")).json()
    assert onboarding["diagnostic_only"] is True
    assert {row["status"] for row in onboarding["checklist"]} <= {"likely", "unknown"}
    started = await harness.post(f"/api/v1/diagnostics/{NEW_ID}/capture", {"language": "pl"})
    capture_id = (await started.json())["capture_id"]
    url = f"/api/v1/diagnostics/capture/{capture_id}/profile"
    assert await _code(await harness.post(url, {"profile_id": "new-model"})) == (
        409,
        "invalid_step_action",
    )
    await harness.post(f"/api/v1/diagnostics/capture/{capture_id}/step", {"action": "abort"})
    assert await _code(await harness.post(url, {"profile_id": "bad id"})) == (
        422,
        "validation_error",
    )
    assert await _code(await harness.post(url, {})) == (422, "validation_error")
    assert await _code(await harness.post(url, {"profile_id": "test-sim-ac"})) == (
        409,
        "conflict_active_id",
    )
    saved = await harness.post(url, {"profile_id": "new-model"})
    assert saved.status == 201
    assert (await saved.json())["profile_id"] == "new-model"
    path = panel_core.paths.volume_profiles / "new-model.yaml"
    assert path.read_text().startswith("# Saved from the panel")
    assert await _code(await harness.post(url, {"profile_id": "new-model"})) == (
        409,
        "conflict_active_id",
    )
    listed = await (await harness.client.get(f"/api/v1/diagnostics/{NEW_ID}/onboarding")).json()
    assert listed["captures"][0]["capture_id"] == capture_id

    switch = f"/api/v1/devices/{NEW_ID}/profile"
    assert await _code(await harness.post(switch, {"profile_id": "diagnostic-only"})) == (
        422,
        "validation_error",
    )
    assert await _code(await harness.post(switch, {"profile_id": "no-such"})) == (
        422,
        "validation_error",
    )
    moved = await harness.post(switch, {"profile_id": "test-sim-ac"})
    assert moved.status == 200
    assert (await moved.json())["profile_id"] == "test-sim-ac"
    again = await harness.post(switch, {"profile_id": "test-sim-ac"})
    assert await _code(again) == (422, "validation_error")  # no longer diagnostic
    assert await _code(
        await harness.post(f"/api/v1/devices/{DEVICE_ID}/profile", {"profile_id": "test-sim-ac"})
    ) == (422, "validation_error")  # a gateway.yaml device
    assert (await harness.post("/api/v1/devices/none/profile", {"profile_id": "x1"})).status == 404


async def test_the_report_is_an_anonymous_attachment(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    body = _diagnostic_device()
    assert (await harness.post("/api/v1/devices", body)).status == 201
    answer = await harness.client.get(f"/api/v1/diagnostics/{NEW_ID}/report")
    assert answer.status == 200
    disposition = answer.headers["Content-Disposition"]
    assert disposition.startswith('attachment; filename="new-device-report-')
    text = await answer.text()
    for secret in (body["device_id"], body["local_key"], body["address"]):
        assert secret not in text
    report = json.loads(text)
    assert (report["kind"], report["profile_id"]) == ("new-device-report", "diagnostic-only")
    assert report["proposal_yaml"] is None and report["checklist"]
    assert (await harness.client.get("/api/v1/diagnostics/none/report")).status == 404
