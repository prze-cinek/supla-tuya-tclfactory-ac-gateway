"""SuplaSupervisor in U6: exit codes 3 and 4, pause and resume (RD-U6-3, RD-U6-11, OD-U6-3).

The process is ``FakeProcess`` on ``FakeClock`` (``supla_fakes``), so delays
and the 20 s pause timer are exact; two tests run the real stand-in process
(``tests/fixtures/fake_supla_process.py``) for the exit codes.
"""

from __future__ import annotations

import asyncio
import io
import logging
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from core.conftest import FakeClock, wait_for
from supla_fakes import Behaviour, FakeSpawner, advance, settle

from gateway.observability.redaction import RedactionList
from gateway.runtime import (
    ProcessStatus,
    SupervisorBlockedError,
    SuplaSupervisor,
    read_blocked_reason,
)

STAND_IN = str(Path(__file__).parent / "fixtures" / "fake_supla_process.py")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


async def until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    """Wait in real time (worker-thread work does not follow the fake clock)."""
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.005)


class Hold:
    """The resetter's transaction flag (``TransactionHold``)."""

    def __init__(self, held: bool = True) -> None:
        self.held = held


def make(
    clock: FakeClock,
    spawner: FakeSpawner,
    tmp_path: Path | None = None,
    backoff: tuple[float, float] = (1.0, 60.0),
    environment: dict[str, str] | None = None,
) -> SuplaSupervisor:
    async def before_start() -> None:
        spawner.order.append("read identity")

    return SuplaSupervisor(
        ["supla-gateway"],
        environment or {"TZ": "Europe/Warsaw"},
        RedactionList(),
        io.StringIO(),
        backoff=backoff,
        clock=clock,
        spawn=spawner,
        blocked_reason_file=(tmp_path / "supla" / "blocked-reason") if tmp_path else None,
        before_start=before_start,
        grace_s=10.0,
    )


async def test_exit_3_restarts_at_once_and_keeps_the_backoff(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    spawner = FakeSpawner(
        clock,
        [Behaviour(exit_code=1), Behaviour(exit_code=3), Behaviour(exit_code=3), Behaviour(1)],
    )
    supervisor = make(clock, spawner)
    with caplog.at_level(logging.INFO, logger="gateway.runtime"):
        supervisor.start()
        await settle()
        assert spawner.starts == 1 and supervisor.restart_count == 1
        await advance(clock, 1.0)  # first backoff: 1 s
        assert spawner.starts == 4  # the two code-3 restarts came without any delay
        assert supervisor.channel_set_restarts == 2
        assert supervisor.restart_count == 2
        await advance(clock, 1.9)
        assert spawner.starts == 4  # the delay doubled to 2 s; code 3 neither reset nor grew it
        await advance(clock, 0.1)
        assert spawner.starts == 5
        await supervisor.stop(1)
    delays = [r.getMessage().rsplit("=", 1)[1] for r in caplog.records if "next_restart_s" in r.msg]
    assert delays == ["1", "2"]
    reasons = [r for r in caplog.records if "reason=channel_set_changed" in r.getMessage()]
    assert [r.levelno for r in reasons] == [logging.INFO, logging.INFO]
    assert reasons[-1].getMessage().endswith("channel_set_restarts=2")


async def test_restarting_state_is_reported_with_its_start_time(clock: FakeClock) -> None:
    spawner = FakeSpawner(clock, [Behaviour(exit_code=3, run_s=5)])
    supervisor = make(clock, spawner)
    supervisor.start()
    await settle()
    assert supervisor.supla_process == "running"
    spawner.hold = hold = asyncio.Event()
    await advance(clock, 5.0)
    assert supervisor.supla_process == "restarting"
    since = supervisor.state_since
    assert since == clock.monotonic()
    await advance(clock, 9.0)
    assert supervisor.supla_process == "restarting" and supervisor.state_since == since
    assert supervisor.state_age_s() == pytest.approx(9.0)
    assert not supervisor.at_rest_point
    hold.set()
    await settle()
    assert supervisor.supla_process == "running" and supervisor.at_rest_point
    assert spawner.environments[0] == spawner.environments[1] == {"TZ": "Europe/Warsaw"}
    await supervisor.stop(1)


async def test_exit_4_blocks_without_restart_and_reads_the_reason(
    clock: FakeClock, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    spawner = FakeSpawner(
        clock,
        [Behaviour(exit_code=4, blocked_reason="identity_corrupt")],
        supla_dir=tmp_path / "supla",
    )
    supervisor = make(clock, spawner, tmp_path)
    with caplog.at_level(logging.ERROR, logger="gateway.runtime"):
        supervisor.start()
        await until(lambda: supervisor.blocked)  # the file is read in a worker thread
        await advance(clock, 300.0, step=5.0)
    assert spawner.starts == 1
    assert supervisor.status is ProcessStatus.BLOCKED
    assert supervisor.supla_process == "blocked"
    assert supervisor.blocked_reason == "identity_corrupt"
    assert supervisor.restart_count == 0
    assert "supla process blocked reason=identity_corrupt" in caplog.text
    assert (tmp_path / "supla" / "blocked-reason").exists()  # the next process start removes it
    with pytest.raises(SupervisorBlockedError):
        await supervisor.pause(Hold())
    await supervisor.stop(1)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, "unknown"),
        (b"", "unknown"),
        (b"identity_corrupt\n", "identity_corrupt"),
        (b"channel_registry_corrupt", "channel_registry_corrupt"),
        (b"reset_in_progress\nextra\n", "reset_in_progress"),
        (b"something_else\n", "unknown"),
        (b"identity_corrupt" + b" " * 60 + b"\n", "unknown"),  # longer than 64 B
    ],
)
def test_blocked_reason_file_is_read_strictly(
    tmp_path: Path, content: bytes | None, expected: str
) -> None:
    path = tmp_path / "blocked-reason"
    if content is not None:
        path.write_bytes(content)
    assert read_blocked_reason(path) == expected


async def test_old_blocked_reason_is_not_read_after_exit_1(
    clock: FakeClock, tmp_path: Path
) -> None:
    (tmp_path / "supla").mkdir()
    (tmp_path / "supla" / "blocked-reason").write_text("identity_corrupt\n")
    spawner = FakeSpawner(clock, [Behaviour(exit_code=1)])
    supervisor = make(clock, spawner, tmp_path)
    supervisor.start()
    await settle()
    assert supervisor.blocked_reason is None
    assert supervisor.supla_process == "down"
    assert supervisor.at_rest_point  # backoff without a process
    await advance(clock, 1.0)
    assert spawner.starts == 2 and supervisor.running
    await supervisor.stop(1)


async def test_pause_stops_the_process_and_the_timer_never_resumes_a_held_transaction(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    spawner = FakeSpawner(clock)
    supervisor = make(clock, spawner)
    supervisor.start()
    await settle()
    hold = Hold(held=True)
    await supervisor.pause(hold)
    assert spawner.processes[0].signals == [signal.SIGTERM]
    assert not spawner.alive
    assert supervisor.supla_process == "paused"
    with caplog.at_level(logging.WARNING, logger="gateway.runtime"):
        await advance(clock, 25.0)
    assert spawner.starts == 1  # the timer fired but the reset holds the transaction
    assert caplog.text.count("pause exceeded 20s, reset still holds the transaction") == 1
    await supervisor.resume()  # the resetter still holds it: no start
    await settle()
    assert spawner.starts == 1 and supervisor.paused
    hold.held = False
    await supervisor.resume(cleared_by_reset=True)
    await settle()
    assert supervisor.running and spawner.starts == 2
    assert spawner.order == ["spawn", "read identity", "spawn"]  # identity read before start
    await supervisor.stop(1)


async def test_timer_resumes_by_itself_when_the_transaction_is_released(clock: FakeClock) -> None:
    spawner = FakeSpawner(clock)
    supervisor = make(clock, spawner)
    supervisor.start()
    await settle()
    await supervisor.pause(Hold(held=False))
    await advance(clock, 19.5)
    assert spawner.starts == 1
    await advance(clock, 1.0)
    assert spawner.starts == 2 and supervisor.running
    assert spawner.order == ["spawn", "read identity", "spawn"]
    await supervisor.stop(1)


async def test_resume_and_stop_cancel_the_pause_timer(clock: FakeClock) -> None:
    spawner = FakeSpawner(clock)
    supervisor = make(clock, spawner)
    supervisor.start()
    await settle()
    await supervisor.pause(Hold(held=False))
    await supervisor.resume()
    await supervisor.resume()  # a second resume does nothing
    await settle()
    assert spawner.starts == 2
    await advance(clock, 60.0, step=5.0)
    assert spawner.starts == 2 and len(spawner.alive) == 1
    assert [len(process.signals) for process in spawner.processes] == [1, 0]
    await supervisor.pause(Hold(held=False))
    await supervisor.stop(1)
    await advance(clock, 60.0, step=5.0)
    assert spawner.starts == 2


@pytest.mark.parametrize(
    ("reason", "expected"), [("reset_in_progress", "running"), ("identity_corrupt", "blocked")]
)
async def test_resume_after_reset_clears_only_reset_in_progress(
    clock: FakeClock, tmp_path: Path, reason: str, expected: str
) -> None:
    spawner = FakeSpawner(
        clock, [Behaviour(exit_code=4, blocked_reason=reason)], supla_dir=tmp_path / "supla"
    )
    supervisor = make(clock, spawner, tmp_path)
    supervisor.start()
    await until(lambda: supervisor.blocked)
    await supervisor.resume(cleared_by_reset=True)
    await settle()
    assert supervisor.supla_process == expected
    assert spawner.starts == (2 if expected == "running" else 1)
    await supervisor.stop(1)


async def test_pause_during_crash_loop_backoff_starts_nothing_and_keeps_the_count(
    clock: FakeClock,
) -> None:
    spawner = FakeSpawner(clock, [Behaviour(exit_code=1)])
    supervisor = make(clock, spawner, backoff=(60.0, 60.0))
    supervisor.start()
    await settle()
    assert supervisor.restart_count == 1 and supervisor.at_rest_point
    started = clock.monotonic()
    hold = Hold()
    await supervisor.pause(hold)
    assert clock.monotonic() == started  # no process: pause returns at once
    await advance(clock, 70.0, step=5.0)
    assert spawner.starts == 1 and supervisor.restart_count == 1
    hold.held = False
    await supervisor.resume(cleared_by_reset=True)
    await settle()
    assert spawner.starts == 2 and supervisor.restart_count == 1
    await supervisor.stop(1)


# --- the real stand-in process --------------------------------------------------------


async def test_real_process_exit_codes_3_and_4(tmp_path: Path) -> None:
    async def wait_until(predicate: object, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while not predicate():  # type: ignore[operator]
            assert time.monotonic() < deadline, "condition not reached"
            await asyncio.sleep(0.02)

    restarting = SuplaSupervisor(
        [sys.executable, STAND_IN, "exit3"], {}, RedactionList(), io.StringIO(), backoff=(10, 10)
    )
    restarting.start()
    await wait_until(lambda: restarting.channel_set_restarts >= 3)
    await restarting.stop(1)
    assert restarting.restart_count == 0

    blocked = SuplaSupervisor(
        [sys.executable, STAND_IN, "exit4"],
        {"GATEWAY_DATA_DIR": str(tmp_path)},
        RedactionList(),
        io.StringIO(),
        blocked_reason_file=tmp_path / "supla" / "blocked-reason",
    )
    blocked.start()
    await wait_until(lambda: blocked.blocked)
    assert blocked.blocked_reason == "identity_corrupt"
    assert blocked.restart_count == 0
    await blocked.stop(1)


async def test_a_very_long_line_is_dropped_and_the_process_goes_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    script = "print('first'); print('x' * 300_000); print('y' * 65_536); print('last', end='')"
    output = io.StringIO()
    supervisor = SuplaSupervisor((sys.executable, "-c", script), {}, RedactionList(), output)
    with caplog.at_level(logging.WARNING, logger="gateway.runtime"):
        supervisor.start()
        await wait_for(lambda: supervisor.restart_count == 1, 10)
        await supervisor.stop(1)
    assert output.getvalue().split("\n")[:3] == ["first", "y" * 65_536, "last"]
    assert "xx" not in output.getvalue()
    assert sum("dropped" in record.getMessage() for record in caplog.records) == 1
