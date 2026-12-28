"""The room thermometer in the panel and the core: without control never a command."""

from __future__ import annotations

from typing import Any

import pytest
from core.conftest import settle, wait_for

from gateway.core import CoreRuntime, StorageError
from gateway.state.model import DeviceUpdatedEvent, UnknownDeviceError
from panel.conftest import DEVICE_ID, PanelFactory

URL = f"/api/v1/devices/{DEVICE_ID}/room-sensor"
SENSOR = {"channel_id": 1234, "via": "server", "mode": "heat", "start_at": 19, "stop_at": 22}


def reading(temperature: float | None, access: str = "authorized") -> dict[str, Any]:
    return {
        "access": access,
        "temperature": temperature,
        "age_s": None if temperature is None else 0,
    }


async def test_the_setting_reaches_supla_and_the_readings_reach_the_panel(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    told: list[list[dict[str, Any]]] = []
    panel_core.on_room_sensors = lambda: told.append(panel_core.room_sensors())
    harness = await make_panel()
    await harness.login()
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) == "online")
    assert panel_core.transports is not None
    fake = panel_core.transports.fakes[DEVICE_ID]
    writes = len(fake.recorded_writes())
    assert (await (await harness.client.get("/api/v1/devices")).json())[0]["room_sensor"] is None

    answer = await harness.post(URL, {"sensor": SENSOR})
    assert answer.status == 200, await answer.text()
    room = (await answer.json())["room_sensor"]
    assert room == {
        **SENSOR,
        "control": False,
        "access": "waiting",
        "temperature": None,
        "at": None,
        "advice": None,
        "phase": None,
        "paused_by": None,
        "sent_target": None,
        "stale": False,
        "resting": False,
        "long_run": False,
    }
    wanted = [{"device_id": DEVICE_ID, "channel_id": 1234, "via": "server"}]
    assert told == [wanted]

    events = panel_core.subscribe()
    await anext(events)  # the snapshot
    panel_core.report_room_reading(DEVICE_ID, reading(18.5))
    event = await anext(events)
    assert isinstance(event, DeviceUpdatedEvent)
    events.close()
    room = (await (await harness.client.get("/api/v1/devices")).json())[0]["room_sensor"]
    assert (room["temperature"], room["advice"], room["access"]) == (18.5, "heat", "authorized")

    # New thresholds: the SUPLA process does not restart, the advice follows at once.
    answer = await harness.post(URL, {"sensor": {**SENSOR, "start_at": 15, "stop_at": 18}})
    assert (await answer.json())["room_sensor"]["advice"] == "wait"
    assert told == [wanted]

    answer = await harness.post(URL, {"sensor": {**SENSOR, "via": "lan"}})
    assert (await answer.json())["room_sensor"]["access"] == "waiting"  # the old reading is gone
    answer = await harness.post(URL, {"sensor": None})
    assert (await answer.json())["room_sensor"] is None
    assert told == [wanted, [{**wanted[0], "via": "lan"}], []]
    panel_core.report_room_reading(DEVICE_ID, reading(18.5))  # late, after the removal
    panel_core.report_room_reading("no-such", reading(18.5))
    assert panel_core.list_devices()[0].room_sensor is None

    assert panel_core.history is not None
    now = int(panel_core.clock.now().timestamp() * 1000)
    entries = panel_core.history.events(DEVICE_ID, 0, now, ("room",))
    assert sorted(entry["data"]["advice"] for entry in entries) == ["heat", "wait"]
    heat = next(entry["data"] for entry in entries if entry["data"]["advice"] == "heat")
    assert heat["temperature"] == 18.5
    assert heat["unit_temperature"] is not None
    await settle()
    assert len(fake.recorded_writes()) == writes  # nothing went to the unit


async def test_bad_settings_are_refused_with_their_field(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    await harness.login()
    for body, field in (
        ({}, "sensor"),
        ({"sensor": 1234}, "sensor"),
        ({"sensor": {**SENSOR, "channel_id": None}}, "channel_id"),
        ({"sensor": {**SENSOR, "via": "x"}}, "via"),
        ({"sensor": {**SENSOR, "start_at": 1}}, "start_at"),
        ({"sensor": {**SENSOR, "stop_at": 19}}, "stop_at"),
        ({"sensor": {**SENSOR, "mode": "dry"}}, "mode"),
        ({"sensor": {**SENSOR, "control": "yes"}}, "control"),
    ):
        answer = await harness.post(URL, body)
        assert answer.status == 422, body
        assert (await answer.json()).get("field") == field, body
    answer = await harness.post("/api/v1/devices/no-such/room-sensor", {"sensor": None})
    assert answer.status == 404


async def test_open_mode_cannot_change_the_room_sensor(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    assert (await harness.post(URL, {"sensor": SENSOR})).status == 403


async def test_a_setting_that_cannot_be_saved_is_not_kept(
    panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(UnknownDeviceError):
        await panel_core.set_room_sensor("no-such", SENSOR)

    def broken(path: Any, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.device_settings.write_atomic", broken)
    with pytest.raises(StorageError, match="not saved"):
        await panel_core.set_room_sensor(DEVICE_ID, SENSOR)
    assert panel_core.room_sensors() == []
