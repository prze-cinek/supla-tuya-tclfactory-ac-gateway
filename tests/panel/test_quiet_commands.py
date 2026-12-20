"""Bit functions of a flags DP and the panel setting "quiet commands" (per device).

The test profile is for the simulated device: DP ``8`` holds a made-up hex
string of flags (``"0088"``), not the DP map of any real air conditioner.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from core.conftest import settle, wait_for

from gateway.core import CoreRuntime, CoreValidationError, StorageError
from gateway.state.model import UnknownDeviceError
from panel.conftest import DEVICE_ID, GATEWAY_YAML, PanelFactory, PanelSetup

BASE = f"/api/v1/devices/{DEVICE_ID}"
COMMANDS = f"{BASE}/commands"
PROFILE_ID = "test-sim-bits"
PROFILE = """\
schema_version: 1
profile:
  id: test-sim-bits
  display_name: Simulated air conditioner with a flags DP (tests only)
  model_family: simulated
  test_only: true
  quiet_command:
    function: features.beep
    value: false
datapoints:
  power:
    dp: "1"
    type: boolean
    writable: true
    confidence: device_schema
    physical_confirmation: none
  features.eco:
    dp: "8"
    type: boolean
    mask: "0001"
    writable: true
    local_only: true
    confidence: device_read
    physical_confirmation: read
  features.beep:
    dp: "8"
    type: boolean
    mask: "0010"
    writable: false
    hidden: true
    confidence: hypothesis
    physical_confirmation: none
"""


@pytest.fixture
def panel_setup(panel_setup: PanelSetup) -> PanelSetup:
    profiles = panel_setup.paths.volume_profiles
    profiles.mkdir(mode=0o700)
    (profiles / f"{PROFILE_ID}.yaml").write_text(PROFILE, encoding="utf-8")
    panel_setup.paths.config.write_text(
        GATEWAY_YAML.replace("profile: test-sim-ac", f"profile: {PROFILE_ID}"), encoding="utf-8"
    )
    return panel_setup


def _fake(core: CoreRuntime) -> Any:
    assert core.transports is not None
    return core.transports.fakes[DEVICE_ID]


async def _with_flags(core: CoreRuntime, flags: str) -> Any:
    """The simulated device reports DP 8; the state then has ``features.eco``."""
    fake = _fake(core)
    await wait_for(lambda: core.connection_states().get(DEVICE_ID) == "online")
    fake.inject_external_change({"8": flags})
    await wait_for(lambda: "features.eco" in core.snapshot()[0].state)
    return fake


async def _write(harness: Any, fake: Any, changes: dict[str, Any], count: int) -> dict[str, Any]:
    harness.setup.clock.advance(3.1)  # one power change per 3 s (rate limit)
    answer = await harness.post(COMMANDS, {"changes": changes})
    assert answer.status == 202, await answer.text()
    harness.setup.clock.advance(0.31)
    await wait_for(lambda: len(fake.recorded_writes()) >= count)
    return dict(fake.recorded_writes()[count - 1].values)


async def test_eco_is_one_bit_and_quiet_commands_clear_the_beep_bit(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    fake = await _with_flags(panel_core, "0098")  # beep bit set, eco off
    device = (await (await harness.client.get("/api/v1/devices")).json())[0]
    assert device["quiet_commands"] is False
    assert device["capabilities"]["features.eco"]["access"] == "writable"
    assert device["state"]["features"]["eco"] is False

    # Without quiet commands: only the eco bit changes, the other flags stay.
    assert await _write(harness, fake, {"features.eco": True}, 1) == {"8": "0099"}
    assert await _write(harness, fake, {"power": True}, 2) == {"1": True}

    answer = await harness.post(f"{BASE}/quiet-commands", {"enabled": True})
    assert answer.status == 200, await answer.text()
    assert (await answer.json())["quiet_commands"] is True
    assert panel_core.device_settings.quiet_commands(DEVICE_ID) is True
    fake = await _with_flags(panel_core, "0099")  # the device was rebuilt: a new connection
    sent = len(fake.recorded_writes())

    # Every write carries DP 8 with the beep bit cleared, together with eco.
    assert await _write(harness, fake, {"power": True}, sent + 1) == {"1": True, "8": "0089"}
    assert await _write(harness, fake, {"features.eco": False}, sent + 2) == {"8": "0088"}

    answer = await harness.post(f"{BASE}/quiet-commands", {"enabled": False})
    assert (await answer.json())["quiet_commands"] is False
    assert panel_core.device_settings.quiet_commands(DEVICE_ID) is False


async def test_a_bit_command_waits_for_the_flags_dp(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    await wait_for(lambda: panel_core.connection_states().get(DEVICE_ID) == "online")
    answer = await harness.post(COMMANDS, {"changes": {"features.eco": True}})
    assert answer.status == 422
    assert (await answer.json())["code"] == "out_of_range"


async def test_bad_quiet_settings_are_refused(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    await harness.login()
    for body in ({}, {"enabled": None}, {"enabled": "yes"}, {"enabled": 1}):
        answer = await harness.post(f"{BASE}/quiet-commands", body)
        assert answer.status == 422, body
        assert (await answer.json()).get("field") == "enabled", body
    answer = await harness.post("/api/v1/devices/no-such/quiet-commands", {"enabled": True})
    assert answer.status == 404


async def test_open_mode_cannot_change_quiet_commands(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    answer = await harness.post(f"{BASE}/quiet-commands", {"enabled": True})
    assert answer.status == 403


async def test_the_core_refuses_unknown_devices_and_keeps_a_setting_it_cannot_save(
    panel_core: CoreRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(UnknownDeviceError):
        await panel_core.set_quiet_commands("no-such", True)

    def broken(path: Any, data: bytes) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gateway.device_settings.write_atomic", broken)
    with pytest.raises(StorageError, match="not saved"):
        await panel_core.set_quiet_commands(DEVICE_ID, True)
    await settle()
    assert panel_core.device_settings.quiet_commands(DEVICE_ID) is False


async def test_a_profile_without_quiet_command_has_no_setting(panel_core: CoreRuntime) -> None:
    device = panel_core._devices[DEVICE_ID]
    panel_core._devices[DEVICE_ID] = dataclasses.replace(device, profile_id="test-sim-ac")
    assert panel_core.list_devices()[0].quiet_commands is None
    with pytest.raises(CoreValidationError):
        await panel_core.set_quiet_commands(DEVICE_ID, True)
