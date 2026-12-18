"""StateSync: a failing ``command_observer`` (the journal) never breaks a command.

The observer runs in ``_finalize`` after the waiters got their result and
before the ``CommandResultEvent`` is published; an exception there is only
logged. Time is a ``FakeClock``; the transport is a ``ManualTransport``.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

import pytest

from core.conftest import FakeClock, tick, wait_for
from core.test_state_sync import Harness, start_harness
from gateway.state.model import Command, CommandStatus, UnconfirmedFunctionError


@pytest.fixture
async def one(clock: FakeClock) -> AsyncIterator[Harness]:
    harness = await start_harness(clock, ["salon"])
    yield harness
    await harness.sync.stop()
    if harness.collector is not None:
        await harness.collector


async def test_the_observer_sees_every_finished_command(one: Harness) -> None:
    seen: list[tuple[str, CommandStatus, int]] = []
    one.sync.command_observer = lambda command, ms: seen.append(
        (command.command_id, command.status, ms)
    )
    command_id = await one.submit("salon", {"power": True}, source="panel")
    await tick(one.clock, 0.3)
    await wait_for(lambda: command_id in one.results())
    assert [(item[0], item[1]) for item in seen] == [(command_id, CommandStatus.CONFIRMED)]
    assert seen[0][2] >= 0


async def test_a_failing_observer_does_not_break_a_confirmed_command(
    one: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[str] = []

    def broken(command: Command, duration_ms: int) -> None:
        calls.append(command.command_id)
        raise RuntimeError("journal is broken")

    one.sync.command_observer = broken
    with caplog.at_level(logging.ERROR):
        command_id = await one.submit("salon", {"power": True}, source="panel")
        await tick(one.clock, 0.3)
        await wait_for(lambda: command_id in one.results())
    assert one.results()[command_id] is CommandStatus.CONFIRMED
    assert (await one.sync.wait_result(command_id)).status is CommandStatus.CONFIRMED
    assert calls == [command_id]
    assert "command observer failed device=salon" in caplog.text
    assert one.transports["salon"].writes == [{"1": True}]
    # The sync keeps working: a second command finishes too.
    second = await one.submit("salon", {"power": False}, source="panel")
    await tick(one.clock, 0.3)
    await wait_for(lambda: second in one.results())
    assert one.results()[second] is CommandStatus.CONFIRMED and calls == [command_id, second]


async def test_a_failing_observer_does_not_break_a_rejected_command(one: Harness) -> None:
    def broken(command: Command, duration_ms: int) -> None:
        raise ValueError("journal is broken")

    one.sync.command_observer = broken
    with pytest.raises(UnconfirmedFunctionError):
        await one.sync.submit_command("salon", {"mode": "heat"}, command_id="m1")
    rejected = await one.sync.wait_result("m1")
    assert rejected.status is CommandStatus.REJECTED_UNCONFIRMED_FUNCTION
    await wait_for(lambda: "m1" in one.results())
