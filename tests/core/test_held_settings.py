"""Settings of a unit that is off: held, shown, written after it is turned on."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock, settle, tick, turn_on, wait_for
from core.test_state_sync import FAST, Harness, start_harness
from gateway.bridge import command_result_message
from gateway.held import HeldStore
from gateway.state.model import CommandSource, CommandStatus, HeldValue
from gateway.state.statesync import RUNS_WHEN_OFF, StateSync

TARGET = "target_temperature"


@pytest.fixture
async def one(clock: FakeClock) -> AsyncIterator[Harness]:
    harness = await start_harness(clock, ["salon"])
    yield harness
    await harness.sync.stop()


def saved(sync: StateSync) -> list[dict[str, dict[str, HeldValue]]]:
    calls: list[dict[str, dict[str, HeldValue]]] = []
    sync.held_observer = calls.append
    return calls


async def test_a_setting_of_a_unit_that_is_off_is_held_and_not_written(one: Harness) -> None:
    calls = saved(one.sync)
    command_id = await one.submit("salon", {TARGET: 22}, source="panel")
    await tick(one.clock, 5)
    result = await one.sync.wait_result(command_id)
    assert result.status is CommandStatus.HELD
    assert one.transports["salon"].writes == []
    view = one.sync.snapshot()[0]
    assert dict(view.held) == {TARGET: 22}
    assert view.to_dict()["state"][TARGET] == 24
    assert dict(one.updates("salon")[-1].held) == {TARGET: 22}
    assert calls == [{"salon": {TARGET: HeldValue(22, CommandSource.PANEL)}}]


async def test_supla_shows_the_held_setting_and_gets_a_known_status(one: Harness) -> None:
    command_id = await one.submit("salon", {TARGET: 22})
    message = command_result_message(await one.sync.wait_result(command_id))
    assert message["status"] == "confirmed"
    assert message["state"][TARGET] == 22
    assert message["state"]["power"] is False
    assert one.sync.snapshot()[0].bridge_entry()["state"][TARGET] == 22


async def test_held_settings_are_written_after_the_unit_is_turned_on(one: Harness) -> None:
    transport = one.transports["salon"]
    calls = saved(one.sync)
    await one.submit("salon", {TARGET: 22}, source="panel")
    await turn_on(one.sync, transport)  # the remote
    await tick(one.clock, 1.9)
    assert transport.writes == []
    await tick(one.clock, 0.2)
    await tick(one.clock, 0.3)
    await wait_for(lambda: not one.sync.held("salon"))
    assert transport.writes == [{"2": 22}]
    assert one.sync.device_state("salon").confirmed_state[TARGET] == 22
    assert one.sync.snapshot()[0].last_change_source.value == "panel"
    assert calls[-1] == {"salon": {}}


async def test_turning_on_sends_mode_and_temperature_with_the_power(one: Harness) -> None:
    transport = one.transports["salon"]
    await one.submit("salon", {TARGET: 20})
    await one.submit("salon", {"power": True, TARGET: 22})
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"1": True, "2": 22}])
    assert one.sync.held("salon") == {}  # the newer value won
    await tick(one.clock, 3)
    assert len(transport.writes) == 1


async def test_turning_on_through_the_gateway_takes_the_held_temperature_along(
    one: Harness,
) -> None:
    transport = one.transports["salon"]
    await one.submit("salon", {TARGET: 22}, source="panel")
    transport.echo = False
    command_id = await one.submit("salon", {"power": True})
    assert set(one.sync.held("salon")) == {TARGET}  # shown until the unit confirms
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"1": True, "2": 22}])
    transport.push({"1": True, "2": 22})
    await wait_for(lambda: command_id in one.results())
    assert one.results()[command_id] is CommandStatus.CONFIRMED
    assert one.sync.held("salon") == {}
    await tick(one.clock, 3)
    assert len(transport.writes) == 1


async def test_the_newest_value_wins_and_the_units_own_value_clears_it(one: Harness) -> None:
    await one.submit("salon", {TARGET: 22})
    await one.submit("salon", {TARGET: 21}, source="panel")
    assert one.sync.held("salon") == {TARGET: HeldValue(21, CommandSource.PANEL)}
    back = await one.submit("salon", {TARGET: 24})
    assert one.sync.held("salon") == {}
    assert (await one.sync.wait_result(back)).status is CommandStatus.CONFIRMED


async def test_cancelled_settings_are_not_written(one: Harness) -> None:
    await one.submit("salon", {TARGET: 22})
    one.sync.drop_held("salon")
    await settle()
    assert dict(one.updates("salon")[-1].held) == {}
    await turn_on(one.sync, one.transports["salon"])
    await tick(one.clock, 3)
    assert one.transports["salon"].writes == []


async def test_a_unit_turned_off_again_keeps_its_held_settings(one: Harness) -> None:
    transport = one.transports["salon"]
    await one.submit("salon", {TARGET: 22})
    await turn_on(one.sync, transport)
    transport.dps["1"] = False
    transport.push({"1": False})
    await settle()
    await tick(one.clock, 3)
    assert transport.writes == []
    assert set(one.sync.held("salon")) == {TARGET}


async def test_a_setting_after_turn_off_is_held_before_the_unit_confirms(one: Harness) -> None:
    transport = one.transports["salon"]
    await turn_on(one.sync, transport)
    await one.submit("salon", {"power": False})
    await one.submit("salon", {TARGET: 22})
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"1": False}])
    assert set(one.sync.held("salon")) == {TARGET}


async def test_a_write_without_an_answer_gives_the_held_setting_up(one: Harness) -> None:
    transport = one.transports["salon"]
    await one.submit("salon", {TARGET: 22})
    await turn_on(one.sync, transport)
    transport.echo = False
    await tick(one.clock, 2)
    await tick(one.clock, 0.3)
    await wait_for(lambda: transport.writes == [{"2": 22}])
    assert set(one.sync.held("salon")) == {TARGET}  # shown until the command ends
    await tick(one.clock, 10)
    await wait_for(lambda: not one.sync.held("salon"))


async def test_restored_settings_wait_and_a_stop_keeps_them(clock: FakeClock) -> None:
    harness = await start_harness(clock, ["salon"], FAST)
    kept: Mapping[str, HeldValue] = {
        TARGET: HeldValue(22, CommandSource.SUPLA),
        "features.not_here": HeldValue(True, CommandSource.PANEL),
    }
    harness.sync.restore_held({"salon": kept, "attic": kept})
    assert set(harness.sync.held("salon")) == {TARGET}
    transport = harness.transports["salon"]
    await turn_on(harness.sync, transport)
    transport.echo = False
    await tick(clock, 2)
    calls = saved(harness.sync)
    await harness.sync.stop()
    assert set(harness.sync.held("salon")) == {TARGET}
    assert calls == []


async def test_a_value_the_unit_refuses_now_is_dropped(one: Harness) -> None:
    one.sync.restore_held({"salon": {TARGET: HeldValue(99, CommandSource.PANEL)}})
    await turn_on(one.sync, one.transports["salon"])
    await tick(one.clock, 2)
    await tick(one.clock, 0.5)
    assert one.sync.held("salon") == {}
    assert one.transports["salon"].writes == []


def test_a_running_fresh_air_fan_can_be_stopped_while_the_unit_is_off(one: Harness) -> None:
    fan = "features.fresh_fan"
    assert {fan: "off"} == RUNS_WHEN_OFF
    record = one.sync._devices["salon"]
    record.state.confirmed_state[fan] = "medium"
    assert one.sync._to_hold(record, {fan: "off"}) == {}
    assert one.sync._to_hold(record, {fan: "low"}) == {fan: "low"}


def test_the_file_keeps_values_and_sources_and_goes_when_empty(tmp_path: Path) -> None:
    store = HeldStore(tmp_path)
    assert store.load() == {}
    content = {"salon": {"features.eco": HeldValue(True, CommandSource.PANEL)}, "office": {}}
    store.save(content)
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert store.load() == {"salon": content["salon"]}
    store.save({"salon": {}})
    assert not store.path.exists()


@pytest.mark.parametrize(
    "text", ["{", "[]", json.dumps({"format": 9}), '{"format":1,"devices":[]}']
)
def test_an_unusable_file_is_ignored(tmp_path: Path, text: Any) -> None:
    store = HeldStore(tmp_path)
    store.path.write_text(text, encoding="utf-8")
    assert store.load() == {}
