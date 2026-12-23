"""Panel API: the encrypted backup of /data and the warning about a changed DP set."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest
from core.conftest import settle, wait_for

from gateway.backup import verify_backup
from gateway.core import CoreRuntime
from gateway.dp_watch import BASELINE_READS, MISSING_READS
from gateway.profiles import EnergyMeter
from panel.conftest import DEVICE_ID, PanelFactory

PASSWORD = "test-backup-pass"  # noqa: S105 - a test value


async def _logged_in(make_panel: PanelFactory) -> Any:
    harness = await make_panel()
    await harness.login()
    return harness


async def test_a_backup_is_made_listed_and_downloaded(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    answer = await harness.post("/api/v1/backups", {"password": PASSWORD, "history": True})
    assert answer.status == 201, await answer.text()
    made = await answer.json()
    assert made["name"].startswith("gateway-backup-") and made["files"] > 0
    assert "channels.json" in made["entries"]
    assert PASSWORD not in await answer.text()

    listed = await (await harness.client.get("/api/v1/backups")).json()
    assert [item["name"] for item in listed["backups"]] == [made["name"]]
    download = await harness.client.get(made["url"])
    assert download.status == 200
    assert download.headers["Content-Disposition"] == f'attachment; filename="{made["name"]}"'
    assert download.headers["Cache-Control"] == "no-store"
    copy = harness.setup.paths.data_dir.parent / "downloaded.gwbk"
    copy.write_bytes(await download.read())
    manifest = verify_backup(copy, PASSWORD, copy.parent)
    assert manifest.options.history is True


async def test_bad_backup_requests_are_refused(make_panel: PanelFactory) -> None:
    harness = await _logged_in(make_panel)
    for body, field in (
        ({}, "password"),
        ({"password": "short"}, "password"),
        ({"password": "x" * 129}, "password"),
        ({"password": PASSWORD, "history": "yes"}, "history"),
        ({"password": PASSWORD, "diagnostics": 1}, "diagnostics"),
    ):
        answer = await harness.post("/api/v1/backups", body)
        assert answer.status == 422, body
        assert (await answer.json())["field"] == field
    for name in ("gateway-backup-20261218-120000.gwbk", "..%2Fchannels.json", "x.gwbk"):
        assert (await harness.client.get(f"/api/v1/backups/{name}")).status == 404


async def test_one_backup_at_a_time(make_panel: PanelFactory, panel_core: CoreRuntime) -> None:
    harness = await _logged_in(make_panel)
    async with panel_core._backup_lock:
        answer = await harness.post("/api/v1/backups", {"password": PASSWORD})
    assert answer.status == 409
    assert (await answer.json())["code"] == "busy"


async def test_a_changed_dp_set_is_shown_and_can_be_accepted(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await _logged_in(make_panel)
    await wait_for(lambda: panel_core.dp_watch.baseline(DEVICE_ID) is not None)
    baseline = panel_core.dp_watch.baseline(DEVICE_ID)
    assert baseline is not None and "2" in baseline.dps  # the simulated device's own read
    full = dict.fromkeys(baseline.dps, 0)
    for _ in range(BASELINE_READS):
        panel_core._observe_status(DEVICE_ID, full, baseline.protocol_version)
    updated = {dp: 0 for dp in baseline.dps if dp != "2"} | {"140": 0}
    for _ in range(MISSING_READS):
        panel_core._observe_status(DEVICE_ID, updated, baseline.protocol_version)
    await settle()
    await asyncio.gather(*panel_core._background)

    devices = await (await harness.client.get("/api/v1/devices")).json()
    change = devices[0]["dp_change"]
    assert change["missing"] == ["2"] and change["added"] == ["140"]
    assert change["missing_functions"] == ["target_temperature"]
    assert change["unknown_added"] == ["140"]
    assert (harness.setup.paths.data_dir / "device-dps.json").exists()

    url = f"/api/v1/devices/{DEVICE_ID}/dp-baseline"
    answer = await harness.post(url)
    assert answer.status == 200
    assert (await answer.json())["dp_change"] is None
    again = await harness.post(url)
    assert again.status == 422
    assert (await harness.post("/api/v1/devices/no-such/dp-baseline")).status == 404


@pytest.mark.parametrize(
    ("power", "shown"),
    [({"1": False}, False), ({"1": True}, True), ({}, True)],
    ids=["off", "on", "power DP lost too"],
)
async def test_missing_dps_count_only_while_the_unit_is_on(
    make_panel: PanelFactory, panel_core: CoreRuntime, power: dict[str, bool], shown: bool
) -> None:
    await _logged_in(make_panel)
    await wait_for(lambda: panel_core.dp_watch.baseline(DEVICE_ID) is not None)
    full = {"1": False, "2": 24, "3": 25}
    for _ in range(BASELINE_READS):
        panel_core._observe_status(DEVICE_ID, full, "3.3")
    for _ in range(MISSING_READS):
        panel_core._observe_status(DEVICE_ID, {**power, "3": 25}, "3.3")
    await asyncio.gather(*panel_core._background)
    assert (panel_core.dp_change(DEVICE_ID) is not None) is shown


async def test_an_unknown_device_read_is_not_watched(panel_core: CoreRuntime) -> None:
    panel_core._observe_status("no-such", {"1": True}, "3.3")
    assert panel_core.dp_watch.baseline("no-such") is None


async def test_energy_is_summed_saved_and_forgotten_with_the_device(
    make_panel: PanelFactory, panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await _logged_in(make_panel)
    assert (await (await harness.client.get("/api/v1/devices")).json())[0]["energy"] is None
    profile = panel_core._library().profiles()["test-sim-ac"]
    metered = replace(profile, energy=EnergyMeter("127", "128", "129", 2, True))
    monkeypatch.setattr(panel_core._library(), "profiles", lambda: {"test-sim-ac": metered})
    devices = await (await harness.client.get("/api/v1/devices")).json()
    assert devices[0]["energy"]["today_kwh"] is None and devices[0]["energy"]["unconfirmed"] is True
    for number, value in enumerate((7, 2, 3)):
        start = 1_800_000_000 + number * 120
        read = {"1": True, "127": value, "128": start, "129": start + 120}
        panel_core._observe_status(DEVICE_ID, read, "3.3")
    devices = await (await harness.client.get("/api/v1/devices")).json()
    assert devices[0]["energy"]["today_kwh"] == 0.05
    assert devices[0]["energy"]["power_w"] == 900  # 0.03 kWh in the last 2 minutes
    await panel_core.flush_history()
    url = f"/api/v1/devices/{DEVICE_ID}/history"
    chart = (await (await harness.client.get(url)).json())["energy"]
    assert sum(point[2] for point in chart["power"]) == sum(bar[2] for bar in chart["bars"]) == 30
    export = await harness.client.get(f"{url}/export?kind=energy")
    assert 'filename="energy-' in export.headers["Content-Disposition"]
    lines = (await export.text()).strip().split("\r\n")
    assert lines[0] == "time,seconds,wh,mean_power_w" and lines[1].endswith(",120,30,900")
    assert (await harness.client.get(f"{url}/export?kind=other")).status == 422
    await panel_core.close()  # writes what the last timed save did not have yet
    saved = json.loads((harness.setup.paths.data_dir / "energy.json").read_text(encoding="utf-8"))
    assert sum(saved["devices"][DEVICE_ID]["days_wh"].values()) == 50
