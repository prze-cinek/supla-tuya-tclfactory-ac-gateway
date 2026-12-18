"""Panel API and core: an extra function with or without a SUPLA channel (per device)."""

from __future__ import annotations

from typing import Any

import pytest
from core.conftest import settle

from gateway.core import CoreRuntime, CoreValidationError, StorageError
from gateway.state.model import UnknownDeviceError
from panel.conftest import DEVICE_ID, GATEWAY_YAML, PanelFactory, PanelSetup

BASE = f"/api/v1/devices/{DEVICE_ID}"
PROFILE_ID = "test-sim-extras"
# The simulated device with two extras: light is panel only in the profile.
PROFILE = """\
schema_version: 1
profile:
  id: test-sim-extras
  display_name: Simulated air conditioner with extras (tests only)
  model_family: simulated
  test_only: true
datapoints:
  power:
    dp: "1"
    type: boolean
    writable: true
    confidence: device_schema
    physical_confirmation: none
  target_temperature:
    dp: "2"
    type: integer
    writable: true
    scale: 0
    minimum: 16
    maximum: 31
    step: 1
    confidence: device_schema
    physical_confirmation: none
  features.eco:
    dp: "8"
    type: boolean
    writable: false
    confidence: device_read
    physical_confirmation: none
  features.light:
    dp: "13"
    type: boolean
    writable: false
    local_only: true
    confidence: device_read
    physical_confirmation: none
"""


@pytest.fixture
def panel_setup(panel_setup: PanelSetup, request: pytest.FixtureRequest) -> PanelSetup:
    """The panel device on a volume profile with two extras.

    ``@pytest.mark.range_size(n)`` gives the gateway another channel range size.
    """
    profiles = panel_setup.paths.volume_profiles
    profiles.mkdir(mode=0o700)
    (profiles / f"{PROFILE_ID}.yaml").write_text(PROFILE, encoding="utf-8")
    text = GATEWAY_YAML.replace("profile: test-sim-ac", f"profile: {PROFILE_ID}")
    marker = request.node.get_closest_marker("range_size")
    if marker is not None:
        size = marker.args[0]
        text = text.replace("  rate_limit:", f"  channels:\n    range_size: {size}\n  rate_limit:")
    panel_setup.paths.config.write_text(text, encoding="utf-8")
    return panel_setup


def _extras(core: CoreRuntime) -> dict[str, tuple[int, bool]]:
    view = core.snapshot()[0]
    return {item.function: (item.offset, item.active) for item in view.extra_channels}


def _choices(device: dict[str, Any]) -> dict[str, tuple[bool, bool]]:
    return {
        item["function"]: (item["enabled"], item["default"]) for item in device["supla_channels"]
    }


async def test_a_panel_only_function_gets_a_channel_and_gives_it_back(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    assert _extras(panel_core) == {"features.eco": (4, True)}
    listed = await (await harness.client.get("/api/v1/devices")).json()
    assert _choices(listed[0]) == {
        "features.eco": (True, True),
        "features.light": (False, False),
    }

    answer = await harness.post(
        f"{BASE}/supla-channels", {"function": "features.light", "enabled": True}
    )
    assert answer.status == 200, await answer.text()
    assert _choices(await answer.json())["features.light"] == (True, False)
    assert _extras(panel_core) == {"features.eco": (4, True), "features.light": (5, True)}

    # Off again: the slot stays, inactive; back on, the same number.
    await harness.post(f"{BASE}/supla-channels", {"function": "features.light", "enabled": False})
    assert _extras(panel_core)["features.light"] == (5, False)
    await harness.post(f"{BASE}/supla-channels", {"function": "features.eco", "enabled": False})
    assert _extras(panel_core)["features.eco"] == (4, False)
    await harness.post(f"{BASE}/supla-channels", {"function": "features.light", "enabled": None})
    await harness.post(f"{BASE}/supla-channels", {"function": "features.light", "enabled": True})
    assert _extras(panel_core)["features.light"] == (5, True)
    assert panel_core.device_settings.supla_channels(DEVICE_ID) == {
        "features.eco": False,
        "features.light": True,
    }

    # The choice stays after a restart; the device still runs.
    await panel_core.close()
    reopened = await harness.setup.open_core()
    try:
        assert _extras(reopened) == {"features.eco": (4, False), "features.light": (5, True)}
        assert reopened.connection_states()[DEVICE_ID] != "config_error"
    finally:
        await reopened.close()


async def test_bad_choices_are_refused(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    await harness.login()
    url = f"{BASE}/supla-channels"
    for body, field in (
        ({"function": "power", "enabled": True}, "function"),  # not an extra
        ({"function": "features.none", "enabled": True}, "function"),
        ({"function": "", "enabled": True}, "function"),
        ({"function": 3, "enabled": True}, "function"),
        ({"function": "features.light"}, "enabled"),
        ({"function": "features.light", "enabled": "yes"}, "enabled"),
    ):
        answer = await harness.post(url, body)
        assert answer.status == 422, body
        assert (await answer.json()).get("field") == field, body
    answer = await harness.post(
        "/api/v1/devices/no-such/supla-channels", {"function": "x", "enabled": True}
    )
    assert answer.status == 404


async def test_open_mode_cannot_change_channels(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    answer = await harness.post(
        f"{BASE}/supla-channels", {"function": "features.light", "enabled": True}
    )
    assert answer.status == 403


async def test_the_core_refuses_unknown_devices_and_keeps_a_choice_it_cannot_save(
    panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(UnknownDeviceError):
        await panel_core.set_supla_channel("no-such", "features.light", True)
    with pytest.raises(CoreValidationError):
        await panel_core.set_supla_channel(DEVICE_ID, "target_temperature", True)

    def broken(path: Any, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.device_settings.write_atomic", broken)
    with pytest.raises(StorageError, match="not saved"):
        await panel_core.set_supla_channel(DEVICE_ID, "features.light", True)
    await settle()
    assert _extras(panel_core) == {"features.eco": (4, True)}
    assert panel_core.device_settings.supla_channels(DEVICE_ID) == {}


@pytest.mark.range_size(5)
async def test_a_full_range_refuses_a_new_channel_but_keeps_the_old_ones(
    make_panel: PanelFactory,
) -> None:
    # range_size 5: offsets 0-3 are fixed, one place (4) for features.*; eco takes it.
    harness = await make_panel()
    await harness.login()
    device = (await (await harness.client.get("/api/v1/devices")).json())[0]
    assert device["supla_channel_room"] == {"total": 1, "used": 1, "free": 0}
    has_channel = {item["function"]: item["has_channel"] for item in device["supla_channels"]}
    assert has_channel == {"features.eco": True, "features.light": False}

    url = f"{BASE}/supla-channels"
    answer = await harness.post(url, {"function": "features.light", "enabled": True})
    assert answer.status == 409
    assert (await answer.json())["code"] == "channel_range_full"
    # Panel only stays allowed, and eco keeps its place when turned off and on.
    assert (await harness.post(url, {"function": "features.light", "enabled": False})).status == 200
    assert (await harness.post(url, {"function": "features.eco", "enabled": False})).status == 200
    answer = await harness.post(url, {"function": "features.eco", "enabled": None})
    assert answer.status == 200
    assert (await answer.json())["supla_channel_room"]["free"] == 0


async def test_the_room_has_free_places_with_the_default_range(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    await harness.login()
    device = (await (await harness.client.get("/api/v1/devices")).json())[0]
    assert device["supla_channel_room"] == {"total": 12, "used": 1, "free": 11}
