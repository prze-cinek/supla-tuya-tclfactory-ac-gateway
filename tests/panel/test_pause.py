"""Panel API and core: the gateway leaves a unit to another client for a while."""

from __future__ import annotations

from dataclasses import replace

import pytest
from core.conftest import FakeClock, settle

from gateway.core import CoreRuntime, CoreValidationError, PauseRefusedError
from gateway.state.model import ConnectionState, UnknownDeviceError
from panel.conftest import DEVICE_ID, PanelFactory

URL = f"/api/v1/devices/{DEVICE_ID}/pause"


def _state(core: CoreRuntime) -> str:
    return core.connection_states()[DEVICE_ID]


async def test_a_pause_frees_the_unit_and_ends_by_itself(
    make_panel: PanelFactory, panel_core: CoreRuntime, clock: FakeClock
) -> None:
    harness = await make_panel()
    await harness.login()
    await settle()
    assert _state(panel_core) != "disabled"

    answer = await harness.post(URL, {"minutes": 30})
    assert answer.status == 200, await answer.text()
    device = await answer.json()
    assert device["paused_until"] is not None and device["paused_until"].endswith("+00:00")
    assert _state(panel_core) == "disabled"
    assert panel_core.sync is not None and panel_core.sync.supervisor(DEVICE_ID) is None

    # A second call sets a new end; the device stays paused.
    longer = await (await harness.post(URL, {"minutes": 60})).json()
    assert longer["paused_until"] > device["paused_until"]

    clock.advance(59 * 60)
    await settle()
    assert _state(panel_core) == "disabled"
    clock.advance(60)
    await settle()
    assert _state(panel_core) != "disabled"
    listed = await (await harness.client.get("/api/v1/devices")).json()
    assert listed[0]["paused_until"] is None


async def test_connect_now_ends_the_pause(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    await harness.post(URL, {"minutes": 15})
    answer = await harness.post(URL, {"minutes": None})
    assert answer.status == 200
    assert (await answer.json())["paused_until"] is None
    await settle()
    assert _state(panel_core) != "disabled"
    # Connecting now when nothing is paused changes nothing.
    assert (await harness.post(URL, {"minutes": None})).status == 200


async def test_bad_pauses_are_refused(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    await harness.login()
    for body in ({}, {"minutes": "30"}, {"minutes": True}, {"minutes": 0}, {"minutes": 721}):
        answer = await harness.post(URL, body)
        assert answer.status == 422, body
        assert (await answer.json()).get("field") == "minutes", body
    answer = await harness.post("/api/v1/devices/no-such/pause", {"minutes": 5})
    assert answer.status == 404
    open_mode = await make_panel(mode="open")
    assert (await open_mode.post(URL, {"minutes": 5})).status == 403


async def test_the_core_refuses_a_device_that_does_not_connect(panel_core: CoreRuntime) -> None:
    with pytest.raises(UnknownDeviceError):
        await panel_core.pause_device("no-such", 5)
    with pytest.raises(CoreValidationError):
        await panel_core.pause_device(DEVICE_ID, 1.5)  # type: ignore[arg-type]
    sync = panel_core.sync
    assert sync is not None

    # Paused, then rebuilt from its configuration (a new address): it connects, not paused.
    await panel_core.pause_device(DEVICE_ID, 5)
    paused = sync.spec(DEVICE_ID)
    await sync.remove_device(DEVICE_ID, publish=False)
    sync.add_device(replace(paused, initial_state=ConnectionState.CONNECTING))
    assert panel_core._paused_until(DEVICE_ID) is None
    view = await panel_core.pause_device(DEVICE_ID, None)
    assert view.paused_until is None

    # A device without a transport (a configuration error) does not connect: no pause.
    spec = sync.spec(DEVICE_ID)
    await sync.remove_device(DEVICE_ID, publish=False)
    sync.add_device(replace(spec, transport_factory=None))
    with pytest.raises(PauseRefusedError):
        await panel_core.pause_device(DEVICE_ID, 5)
