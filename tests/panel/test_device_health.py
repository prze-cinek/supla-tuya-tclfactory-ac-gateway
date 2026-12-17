"""Device health API: journal, connection quality, check, comparison, new key, support bundle."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest
from core.conftest import wait_for

from gateway.core import CoreRuntime, TestConnectionResult
from gateway.transport.fake import FailureMode
from panel.conftest import DEVICE_ID, PanelFactory, make_test_secret

NEW_ID = "new-unit"
BASE = f"/api/v1/devices/{DEVICE_ID}"


async def _logged_in(make_panel: PanelFactory) -> Any:
    harness = await make_panel()
    await harness.login()
    return harness


def _fakes(core: CoreRuntime) -> Any:
    assert core.transports is not None
    return core.transports.fakes


async def _code(response: Any) -> tuple[int, str]:
    return response.status, (await response.json())["code"]


def _panel_device() -> dict[str, Any]:
    return {
        "id": NEW_ID,
        "name": "New unit",
        "address": "192.0.2.30",
        "profile_id": "test-sim-ac",
        "device_id": make_test_secret(),
        "local_key": make_test_secret(),
    }


async def _command(harness: Any, panel_core: CoreRuntime) -> None:
    answer = await harness.post(f"{BASE}/commands", {"changes": {"power": True}})
    assert answer.status == 202
    harness.setup.clock.advance(0.31)
    await wait_for(lambda: panel_core.snapshot()[0].state.get("power") is True)


async def test_the_journal_records_commands_states_and_connections(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) == "online")
    await _command(harness, panel_core)

    async def kinds_seen() -> set[str]:
        data = await (await harness.client.get(f"{BASE}/journal")).json()
        return {event["kind"] for event in data["events"]}

    for _ in range(50):
        if {"command", "state"} <= await kinds_seen():
            break
        await panel_core.flush_history()
    data = await (await harness.client.get(f"{BASE}/journal")).json()
    assert data["enabled"] is True and data["retention_days"] == 7
    commands = [event for event in data["events"] if event["kind"] == "command"]
    assert commands[0]["data"]["status"] == "confirmed"
    assert commands[0]["data"]["changes"] == {"power": True}
    assert commands[0]["data"]["source"] == "panel"
    assert any(event["kind"] == "connection" for event in data["events"])
    only = await (await harness.client.get(f"{BASE}/journal?kinds=command")).json()
    assert {event["kind"] for event in only["events"]} == {"command"}

    export = await harness.client.get(f"{BASE}/journal/export?kinds=command")
    assert export.status == 200
    assert export.headers["Content-Disposition"].startswith('attachment; filename="journal-')
    lines = (await export.text()).splitlines()
    assert lines[0] == "time,kind,details" and "confirmed" in lines[1]


async def test_the_journal_checks_its_window_and_kinds(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    assert await _code(await harness.client.get(f"{BASE}/journal?kinds=x")) == (
        422,
        "validation_error",
    )
    assert await _code(await harness.client.get(f"{BASE}/journal?kinds=")) == (
        422,
        "validation_error",
    )
    too_long = await harness.client.get(f"{BASE}/journal?from=0&to={30 * 86400}")
    assert await _code(too_long) == (422, "validation_error")
    assert (await harness.client.get("/api/v1/devices/none/journal")).status == 404
    assert (await harness.client.get("/api/v1/devices/none/journal/export")).status == 404


async def test_quality_and_the_connection_check(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) == "online")
    quality = await (await harness.client.get(f"{BASE}/quality?hours=6")).json()
    assert quality["connection_state"] == "online" and quality["hours"] == 6
    assert quality["calls"]["calls"] >= 1 and quality["calls"]["connects"] >= 1
    assert quality["calls"]["median_ms"] is not None
    assert isinstance(quality["availability"], list)
    assert await _code(await harness.client.get(f"{BASE}/quality?hours=5")) == (
        422,
        "validation_error",
    )
    assert await _code(await harness.client.get(f"{BASE}/quality?hours=x")) == (
        422,
        "validation_error",
    )
    checked = await (await harness.post(f"{BASE}/check-connection")).json()
    assert (checked["outcome"], checked["ok"]) == ("read", True)
    assert checked["dps_count"] >= 1
    assert (await harness.post("/api/v1/devices/none/check-connection")).status == 404


async def test_a_check_reconnects_an_offline_device(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) == "online")
    _fakes(panel_core)[DEVICE_ID].set_failure_mode(FailureMode.AUTH_ERROR)
    failed = await (await harness.post(f"{BASE}/check-connection")).json()
    assert (failed["outcome"], failed["ok"]) == ("read_failed", False)
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) != "online")
    quality = await (await harness.client.get(f"{BASE}/quality?hours=1")).json()
    assert quality["calls"]["failures"].get("auth", 0) >= 1
    checked = await (await harness.post(f"{BASE}/check-connection")).json()
    # A new supervisor gets a new fake transport without the failure.
    assert checked["outcome"] == "reconnected" and checked["ok"] is True


async def test_the_comparison_of_device_gateway_and_supla(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) == "online")
    data = await (await harness.client.get(f"{BASE}/comparison")).json()
    assert data["device"]["connection_state"] == "online"
    fields = {row["field"]: row for row in data["fields"]}
    assert fields["power"]["status"] == "ok"
    assert fields["power"]["device"] == fields["power"]["published"]
    channels = data["supla"]["channels"]
    assert [row["role"] for row in channels[:2]] == ["hvac", "thermometer"]
    assert {row["status"] for row in channels} == {"missing"}  # nothing registered yet

    view = panel_core.snapshot()[0]
    registry = panel_core.paths.data_dir / "supla" / "channels-registered.json"
    registry.parent.mkdir(exist_ok=True)
    first = {"number": view.channel_first, "type": 0, "function": 0}
    registry.write_text(
        json.dumps(
            {
                "format": 1,
                "channels": [
                    {**first, "subdevice_id": view.subdevice_id},
                    {**first, "number": view.channel_first + 1, "subdevice_id": 99},
                ],
            }
        )
    )
    data = await (await harness.client.get(f"{BASE}/comparison")).json()
    statuses = [row["status"] for row in data["supla"]["channels"]]
    assert statuses[:2] == ["ok", "conflict"]
    registry.write_text("{broken")
    data = await (await harness.client.get(f"{BASE}/comparison")).json()
    assert {row["status"] for row in data["supla"]["channels"]} == {"unknown"}
    assert (await harness.client.get("/api/v1/devices/none/comparison")).status == 404


async def test_a_new_key_for_a_panel_device_keeps_its_channels(
    make_panel: PanelFactory, panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await _logged_in(make_panel)
    body = _panel_device()
    assert (await harness.post("/api/v1/devices", body)).status == 201
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) == "online")
    before = next(view for view in panel_core.snapshot() if view.device_id == NEW_ID)
    url = f"/api/v1/devices/{NEW_ID}/connection"
    assert await _code(await harness.post(url, {})) == (422, "validation_error")
    assert await _code(await harness.post(url, {"local_key": 5})) == (422, "validation_error")
    assert await _code(await harness.post(url, {"address": "not an address"})) == (
        422,
        "validation_error",
    )
    new_key = make_test_secret()
    saved = await harness.post(url, {"local_key": new_key, "address": "192.0.2.31"})
    assert saved.status == 200
    assert await saved.json() == {"saved": True, "probe": None}  # online: no competing probe
    assert new_key not in await saved.text()
    stored = panel_core._secret_store().get(NEW_ID)
    assert stored is not None and stored.local_key == new_key
    assert stored.tuya_device_id == body["device_id"]
    config = next(item for item in panel_core.list_devices() if item.device_id == NEW_ID)
    assert config.address == "192.0.2.31"
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) == "online")
    after = next(view for view in panel_core.snapshot() if view.device_id == NEW_ID)
    assert (after.channel_first, after.subdevice_id) == (before.channel_first, before.subdevice_id)

    # An offline device is probed first; a failed probe saves nothing.
    _fakes(panel_core)[NEW_ID].set_failure_mode(FailureMode.AUTH_ERROR)
    await harness.post(f"/api/v1/devices/{NEW_ID}/check-connection")
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) != "online")

    async def refused(new: Any) -> TestConnectionResult:
        return TestConnectionResult(False, "auth", None, 0)

    monkeypatch.setattr(panel_core, "test_connection", refused)
    failed = await (await harness.post(url, {"local_key": make_test_secret()})).json()
    assert failed["saved"] is False and failed["probe"]["error_kind"] == "auth"
    kept = panel_core._secret_store().get(NEW_ID)
    assert kept is not None and kept.local_key == new_key

    assert await _code(await harness.post(f"{BASE}/connection", {"local_key": new_key})) == (
        422,
        "validation_error",
    )  # a gateway.yaml device
    assert (await harness.post("/api/v1/devices/none/connection", {"local_key": "x"})).status == 404


async def test_the_support_bundle_is_an_anonymous_zip(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    body = _panel_device()
    assert (await harness.post("/api/v1/devices", body)).status == 201
    await wait_for(lambda: panel_core.connection_states().get(NEW_ID) == "online")
    answer = await harness.client.get("/api/v1/diagnostics/bundle")
    assert answer.status == 200
    assert answer.headers["Content-Type"] == "application/zip"
    assert "gateway-diagnostics-" in answer.headers["Content-Disposition"]
    archive = zipfile.ZipFile(io.BytesIO(await answer.read()))
    assert sorted(archive.namelist()) == [
        "README.txt",
        "devices.json",
        "errors.json",
        "status.json",
    ]
    text = "".join(archive.read(name).decode("utf-8") for name in archive.namelist())
    for secret in (body["device_id"], body["local_key"], body["address"]):
        assert secret not in text
    devices = json.loads(archive.read("devices.json"))
    ids = {item["device_id"] for item in devices}
    assert {DEVICE_ID, NEW_ID} <= ids
    assert all({"quality", "comparison", "journal"} <= set(item) for item in devices)
