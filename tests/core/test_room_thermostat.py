"""The thermostat in the core: from a room reading to the write on the unit."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from core.conftest import FakeClock, settle, wait_for
from core.test_core_api import REPO_ROOT, Setup
from core.test_core_api import setup as plain_setup
from gateway.core import CoreRuntime
from gateway.state.model import CommandSource
from gateway.thermostat import THERMOSTAT_FILE

__all__ = ["plain_setup"]

PROFILE = "test-room-ac"
WARM = 27
"""26 is within 1 °C of the 25 °C the simulated unit reads, so the target goes past it."""

DEVICE = "living-room"
SENSOR = {
    "channel_id": 1234,
    "via": "server",
    "mode": "heat",
    "start_at": 19,
    "stop_at": 22,
    "control": True,
}


@pytest.fixture
def setup(plain_setup: Setup) -> Setup:
    """The simulated unit with a mode that can be written, as the real profiles have."""
    text = (REPO_ROOT / "profiles" / "test-sim-ac.yaml").read_text(encoding="utf-8")
    head, mode = text.split("  mode:\n", 1)
    mode = mode.replace("writable: false", "writable: true", 1)
    mode = mode.replace("confidence: hypothesis", "confidence: device_schema", 1)
    folder = plain_setup.paths.volume_profiles
    folder.mkdir(parents=True)
    (folder / f"{PROFILE}.yaml").write_text(
        f"{head}  mode:\n{mode}".replace("test-sim-ac", PROFILE), encoding="utf-8"
    )
    config = plain_setup.paths.config
    config.write_text(
        config.read_text(encoding="utf-8").replace("test-sim-ac", PROFILE), encoding="utf-8"
    )
    return plain_setup


@pytest.fixture
async def core(setup: Setup) -> AsyncIterator[CoreRuntime]:
    runtime = await setup.open()
    yield runtime
    await runtime.close()


def report(core: CoreRuntime, temperature: float | None) -> None:
    known = temperature is not None
    core.report_room_reading(
        DEVICE,
        {
            "access": "authorized",
            "temperature": temperature,
            "age_s": 0 if known else None,
        },
    )


def unit(core: CoreRuntime) -> dict[str, Any]:
    assert core.sync is not None
    return core.sync.device_state(DEVICE).confirmed_state


def room(core: CoreRuntime) -> dict[str, Any]:
    view = next(item for item in core.list_devices() if item.device_id == DEVICE)
    assert view.room_sensor is not None
    return view.room_sensor


async def run(clock: FakeClock, until: Callable[[], bool], seconds: float = 2.0) -> None:
    """Move the time in small steps until ``until`` holds."""
    for _ in range(60):
        await settle(1)
        if until():
            return
        clock.advance(seconds)
    raise AssertionError("condition not reached")


async def minutes(core: CoreRuntime, clock: FakeClock, count: int, temperature: float) -> None:
    for _ in range(count * 6):
        clock.advance(10)
        report(core, temperature)
        await settle(1)


async def heating(core: CoreRuntime, clock: FakeClock) -> None:
    await wait_for(lambda: core.connection_states()[DEVICE] == "online")
    await core.submit_command(DEVICE, {"power": False}, source="panel")
    await run(clock, lambda: unit(core).get("power") is False)
    await core.set_room_sensor(DEVICE, SENSOR)
    report(core, 18.0)
    await core._run_thermostat(DEVICE)
    await run(clock, lambda: unit(core).get("power") is True, 0.2)


async def test_the_room_turns_the_unit_on_and_off(core: CoreRuntime, setup: Setup) -> None:
    clock = setup.clock
    await heating(core, clock)
    assert (unit(core)["mode"], unit(core)["target_temperature"]) == ("heat", WARM)
    assert room(core)["phase"] == "running"
    assert room(core)["sent_target"] == WARM
    assert core.history is not None
    now = int(clock.now().timestamp() * 1000)
    commands = [entry["data"] for entry in core.history.events(DEVICE, 0, now, ("command",))]
    sent = [data for data in commands if data["source"] == "room"]
    assert sent[-1]["changes"] == {"power": True, "mode": "heat", "target_temperature": WARM}
    assert sent[-1]["status"] == "confirmed"
    await minutes(core, clock, 11, 20.0)
    assert unit(core)["power"] is True
    report(core, 22.0)
    await run(clock, lambda: unit(core)["power"] is False)
    assert room(core)["phase"] == "idle"
    assert (setup.paths.data_dir / THERMOSTAT_FILE).exists()


async def test_a_command_of_the_user_pauses_and_saving_resumes(
    core: CoreRuntime, setup: Setup
) -> None:
    clock = setup.clock
    await heating(core, clock)
    await core.submit_command(DEVICE, {"target_temperature": 21}, source="supla")
    assert (room(core)["phase"], room(core)["paused_by"]) == ("paused", "manual")
    await run(clock, lambda: unit(core)["target_temperature"] == 21)
    await minutes(core, clock, 3, 15.0)
    assert unit(core)["target_temperature"] == 21
    assert core.history is not None
    now = int(clock.now().timestamp() * 1000)
    events = core.history.events(DEVICE, 0, now, ("room",))
    assert {"advice": "paused", "reason": "manual"} in [entry["data"] for entry in events]
    await core.set_room_sensor(DEVICE, SENSOR)
    await run(clock, lambda: unit(core)["target_temperature"] == WARM)
    assert room(core)["phase"] == "running"


async def test_taking_control_away_turns_the_running_unit_off(
    core: CoreRuntime, setup: Setup
) -> None:
    await heating(core, setup.clock)
    await core.set_room_sensor(DEVICE, {**SENSOR, "control": False})
    await run(setup.clock, lambda: unit(core)["power"] is False)
    assert room(core)["phase"] is None
    assert not (setup.paths.data_dir / THERMOSTAT_FILE).exists()


async def test_without_the_supla_process_the_unit_gets_a_safe_target(
    core: CoreRuntime, setup: Setup
) -> None:
    clock = setup.clock
    await heating(core, clock)
    core.bridge_probe = lambda: False
    for _ in range(16 * 6):
        clock.advance(10)
        await settle(1)
    assert room(core)["stale"] is True
    await run(clock, lambda: unit(core)["target_temperature"] == 22)


async def test_a_function_the_unit_refuses_pauses(core: CoreRuntime, setup: Setup) -> None:
    await wait_for(lambda: core.connection_states()[DEVICE] == "online")
    await core.set_room_sensor(DEVICE, SENSOR)
    await core._send_room_command(DEVICE, {"mode": "no-such-mode"})
    assert (room(core)["phase"], room(core)["paused_by"]) == ("paused", "refused")


async def test_the_phase_is_read_again_after_a_restart(setup: Setup) -> None:
    first = await setup.open()
    await heating(first, setup.clock)
    await first.close()
    second = await setup.open()
    try:
        assert room(second)["phase"] == "running"
        assert second.thermostats[DEVICE].since is not None
    finally:
        await second.close()


def test_the_source_is_known() -> None:
    assert CommandSource("room") is CommandSource.ROOM
