"""Identity reset as a transaction with a journal (T12, T18; RD-U6-9, RD-U6-10, SD-U6-5).

The real ``SuplaSupervisor`` runs ``FakeProcess`` on ``FakeClock``; the files
are real files in ``tmp_path`` behind ``RecordingFileOps``, which writes every
operation into the same timeline as the process starts and exits. Every test
checks that no file operation happened while a SUPLA process was alive.
GUID and AUTHKEY are generated per test.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import shutil
import stat
import sys
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from core.conftest import FakeClock
from supla_fakes import (
    Behaviour,
    FakeSpawner,
    IdentityFiles,
    RecordingFileOps,
    Timeline,
    advance,
    digests,
    settle,
)

from gateway.observability.redaction import RedactionList
from gateway.runtime import Gateway, RuntimePaths, SuplaSupervisor
from gateway.supla_identity import (
    JOURNAL_NAME,
    RESET_FILES,
    IdentityResetError,
    IdentityResetter,
    Journal,
)

NAME = "Test gateway"
FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@dataclass
class Setup:
    clock: FakeClock
    supla: Path
    spawner: FakeSpawner
    supervisor: SuplaSupervisor
    files: RecordingFileOps
    resetter: IdentityResetter
    identity: IdentityFiles
    timeline: Timeline


@pytest.fixture
async def setup(clock: FakeClock, tmp_path: Path) -> AsyncIterator[Setup]:
    s = make_setup(clock, tmp_path)
    s.supervisor.start()
    await settle()
    yield s
    await s.supervisor.stop(1)
    s.timeline.check_never_together()


def make_setup(
    clock: FakeClock,
    tmp_path: Path,
    script: list[Behaviour] | None = None,
    backoff: tuple[float, float] = (1.0, 60.0),
    names: list[str] | None = None,
) -> Setup:
    supla = tmp_path / "supla"
    identity = IdentityFiles.create(supla, names)
    timeline = Timeline()
    spawner = FakeSpawner(clock, script or [], timeline=timeline, supla_dir=supla)
    supervisor = SuplaSupervisor(
        ["supla-gateway"],
        {},
        RedactionList(),
        io.StringIO(),
        backoff=backoff,
        clock=clock,
        spawn=spawner,
        grace_s=10.0,
    )
    files = RecordingFileOps(clock, timeline)
    resetter = IdentityResetter(supla, supervisor, NAME, clock=clock, files=files)
    return Setup(clock, supla, spawner, supervisor, files, resetter, identity, timeline)


async def run_reset(
    s: Setup, confirm: object = NAME, step: float = 0.5
) -> asyncio.Task[dict[str, Any]]:
    task = asyncio.create_task(s.resetter.reset(confirm))
    await settle()
    for _ in range(400):
        if task.done():
            break
        await advance(s.clock, step, step=step)
    assert task.done(), "reset did not finish"
    return task


def backups(supla: Path) -> list[Path]:
    return sorted(path for path in supla.iterdir() if path.name.startswith("identity-backup-"))


# --- the successful reset ---------------------------------------------------------------


async def test_t12_reset_moves_the_files_in_order_and_starts_a_new_process(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    before = digests(setup.supla)
    with caplog.at_level(logging.INFO, logger="gateway.supla_identity"):
        task = await run_reset(setup)
    result = task.result()
    assert isinstance(result, dict) and result["outcome"] == "reset"
    [backup] = backups(setup.supla)
    assert result["backup_dir"] == backup.name
    assert stat.S_IMODE(backup.stat().st_mode) == 0o700
    assert {name: digest for name, digest in digests(backup).items()} == before
    assert not (setup.supla / JOURNAL_NAME).exists()
    assert [name for name in RESET_FILES if (setup.supla / name).exists()] == []
    renames = [call for call in setup.files.calls if call.startswith("rename:")]
    assert renames == [f"rename:{name}" for name in RESET_FILES]
    await settle()
    assert setup.spawner.starts == 2 and setup.supervisor.running
    stopped, started = setup.timeline.times("exit")[0], setup.timeline.times("start")[1]
    assert started - stopped <= 20.0
    steps = [r.getMessage() for r in caplog.records]
    assert sum("step=moved" in message for message in steps) == 4
    assert any("step=journal_written" in message for message in steps)
    assert any("result=reset" in message for message in steps)
    text = "\n".join(steps)
    assert setup.identity.guid not in text and setup.identity.authkey not in text


@pytest.mark.parametrize(
    ("confirm", "code"),
    [(None, "invalid"), ("", "invalid"), (5, "invalid"), ("test gateway", "confirm_mismatch")],
)
async def test_refused_requests_change_nothing(setup: Setup, confirm: object, code: str) -> None:
    before = digests(setup.supla)
    with pytest.raises(IdentityResetError) as caught:
        await setup.resetter.reset(confirm)
    assert caught.value.code == code
    assert digests(setup.supla) == before
    assert setup.spawner.processes[0].signals == []
    assert setup.files.changes == []


async def test_without_the_rejected_marker_the_reset_is_refused(setup: Setup) -> None:
    (setup.supla / "rejected").unlink()
    before = digests(setup.supla)
    with pytest.raises(IdentityResetError) as caught:
        await setup.resetter.reset(f"{NAME}")
    assert caught.value.code == "supla_not_rejected"
    assert digests(setup.supla) == before and setup.files.changes == []


async def test_two_resets_at_once_and_two_in_the_same_second(setup: Setup) -> None:
    first = asyncio.create_task(setup.resetter.reset(NAME))
    second = asyncio.create_task(setup.resetter.reset(NAME))
    await settle()
    for _ in range(20):
        if first.done() and second.done():
            break
        await advance(setup.clock, 0.1, step=0.1)
    assert first.done() and second.done()
    outcomes = sorted(
        "reset" if task.exception() is None else getattr(task.exception(), "code", "?")
        for task in (first, second)
    )
    assert outcomes == ["device_busy", "reset"]
    IdentityFiles.create(setup.supla)  # rejected again with a new identity, same second
    third = await run_reset(setup, step=0.1)
    names = [path.name for path in backups(setup.supla)]
    assert len(names) == 2 and names[1] == names[0] + "-1"
    assert third.result() == {"outcome": "reset", "backup_dir": names[1]}


# --- failures and limits ----------------------------------------------------------------


@pytest.mark.parametrize("failing", RESET_FILES)
async def test_t18_rename_failure_rolls_back_every_moved_file(setup: Setup, failing: str) -> None:
    before = digests(setup.supla)
    setup.files.fail[f"rename:{failing}"] = 1
    task = await run_reset(setup)
    with pytest.raises(IdentityResetError) as caught:
        task.result()
    assert caught.value.code == "io_error"
    assert {k: v for k, v in digests(setup.supla).items() if "/" not in k} == before
    assert not (setup.supla / JOURNAL_NAME).exists()
    await settle()
    assert setup.supervisor.running and setup.spawner.starts == 2


@pytest.mark.parametrize(
    ("after_kill_s", "warnings"), [(9.0, 0), (10.0, 1), (11.0, 1)]
)  # the old process ends 19, 20 and 21 s after pause()
async def test_slow_stop_ends_with_reset_timeout_and_no_file_operation(
    clock: FakeClock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    after_kill_s: float,
    warnings: int,
) -> None:
    s = make_setup(clock, tmp_path, [Behaviour(ignore_term=True, exit_after_kill_s=after_kill_s)])
    s.supervisor.start()
    await settle()
    before = digests(s.supla)
    with caplog.at_level(logging.WARNING, logger="gateway.runtime"):
        task = await run_reset(s, step=0.25)
    with pytest.raises(IdentityResetError) as caught:
        task.result()
    assert caught.value.code == "reset_timeout"
    assert s.files.changes == [] and digests(s.supla) == before
    await settle()
    exit_at = s.timeline.times("exit")[0]
    assert exit_at - s.timeline.times("start")[0] == pytest.approx(10.0 + after_kill_s)
    assert s.timeline.times("start")[1] >= exit_at
    assert s.supervisor.running
    assert caplog.text.count("pause exceeded 20s, reset still holds the transaction") == warnings
    await s.supervisor.stop(1)
    s.timeline.check_never_together()


async def test_slow_fsync_rolls_back_when_the_limit_comes_in_step_5(setup: Setup) -> None:
    before = digests(setup.supla)
    setup.files.delay_s = {"fsync_dir": 3.0, "write_atomic": 3.0}
    task = await run_reset(setup)
    with pytest.raises(IdentityResetError) as caught:
        task.result()
    assert caught.value.code == "reset_timeout"
    assert {k: v for k, v in digests(setup.supla).items() if "/" not in k} == before
    assert not (setup.supla / JOURNAL_NAME).exists()
    renames = [call for call in setup.files.calls if call.startswith("rename:")]
    assert renames == [
        "rename:config.json",
        "rename:channels-registered.json",
        "rename:channels-registered.json",
        "rename:config.json",
    ]
    await settle()
    assert setup.supervisor.running  # started only after the rollback


async def test_slow_fsync_with_the_commit_point_before_the_limit_completes(
    clock: FakeClock, tmp_path: Path
) -> None:
    s = make_setup(clock, tmp_path, names=["rejected", "identity"])
    s.supervisor.start()
    await settle()
    s.files.delay_s = {"fsync_dir": 3.0, "write_atomic": 3.0}
    task = await run_reset(s)
    assert task.result()["outcome"] == "reset"
    assert not (s.supla / "identity").exists() and not (s.supla / "rejected").exists()
    assert sorted(digests(backups(s.supla)[0])) == ["identity", "rejected"]
    await s.supervisor.stop(1)
    s.timeline.check_never_together()


async def test_crash_loop_reset_runs_in_the_backoff(clock: FakeClock, tmp_path: Path) -> None:
    s = make_setup(clock, tmp_path, [Behaviour(exit_code=1)], backoff=(60.0, 60.0))
    s.supervisor.start()
    await settle()
    assert s.supervisor.restart_count == 1
    started = clock.monotonic()
    task = await run_reset(s)
    assert task.result()["outcome"] == "reset"
    await settle()
    assert s.spawner.starts == 2 and s.supervisor.restart_count == 1
    assert s.timeline.times("start")[1] - started <= 20.0
    await s.supervisor.stop(1)
    s.timeline.check_never_together()


async def test_process_starting_for_61_s_gives_device_busy(
    clock: FakeClock, tmp_path: Path
) -> None:
    s = make_setup(clock, tmp_path, [Behaviour(spawn_s=1000.0)])
    s.supervisor.start()
    await settle()
    task = asyncio.create_task(s.resetter.reset(NAME))
    await advance(clock, 61.0, step=1.0)
    assert task.done()
    with pytest.raises(IdentityResetError) as caught:
        task.result()
    assert caught.value.code == "device_busy"
    assert "Try again in a minute" in str(caught.value)
    assert s.files.changes == []
    await advance(clock, 1000.0, step=100.0)  # let the slow start finish
    await s.supervisor.stop(1)


async def test_reset_waits_for_a_code_3_restart(clock: FakeClock, tmp_path: Path) -> None:
    s = make_setup(clock, tmp_path, [Behaviour(exit_code=3, run_s=1.0), Behaviour(spawn_s=8.0)])
    s.supervisor.start()
    await advance(clock, 1.0)
    assert s.supervisor.supla_process == "restarting"
    task = asyncio.create_task(s.resetter.reset(NAME))
    await advance(clock, 7.0)
    assert not task.done() and s.files.changes == []
    await advance(clock, 3.0)
    assert task.done() and task.result()["outcome"] == "reset"
    await s.supervisor.stop(1)
    s.timeline.check_never_together()


async def test_abort_rolls_back_and_does_not_resume(setup: Setup) -> None:
    before = digests(setup.supla)
    setup.files.delay_s = {"fsync_dir": 3.0}
    task = asyncio.create_task(setup.resetter.reset(NAME))
    await advance(setup.clock, 4.0)  # journal written, moving files
    assert (setup.supla / JOURNAL_NAME).exists()
    aborting = asyncio.create_task(setup.resetter.abort())
    for _ in range(40):
        await advance(setup.clock, 1.0)
        if aborting.done():
            break
    assert aborting.done() and task.done()
    with pytest.raises(IdentityResetError):
        task.result()
    assert {k: v for k, v in digests(setup.supla).items() if "/" not in k} == before
    assert not (setup.supla / JOURNAL_NAME).exists()
    assert setup.spawner.starts == 1 and not setup.spawner.alive  # no resume


# --- the whole gateway: recovery failure and the redaction refresh (SD-U6-1) ------------------


def gateway_paths(tmp_path: Path) -> RuntimePaths:
    config = tmp_path / "gateway.yaml"
    shutil.copy(FIXTURES / "gateway-valid.yaml", config)
    (tmp_path / "data").mkdir(exist_ok=True)
    return RuntimePaths(
        config=config,
        data_dir=tmp_path / "data",
        run_dir=tmp_path / "run",
        profiles_dir=REPO_ROOT / "profiles",
        supla_command=(sys.executable, str(FIXTURES / "fake_supla_process.py"), "bridge"),
        secrets_dir=tmp_path / "run-secrets",
    )


async def wait_until(predicate: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.02)


async def test_failed_recovery_blocks_the_process_with_io_error(tmp_path: Path) -> None:
    paths = gateway_paths(tmp_path)
    supla = paths.data_dir / "supla"
    IdentityFiles.create(supla)
    (supla / JOURNAL_NAME).write_bytes(b"{broken")
    gateway = Gateway(paths, {"GATEWAY_TRANSPORT": "fake"}, io.StringIO())
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.health is not None)
    supervisor = gateway.supervisor
    assert supervisor is not None
    assert supervisor.blocked and supervisor.blocked_reason == "io_error"
    assert supervisor.process is None  # never started
    document = gateway.health_document()
    assert document["supla_process"] == "blocked" and document["blocked_reason"] == "io_error"
    assert gateway.core is not None
    assert gateway.core.status().supla["blocked_reason"] == "io_error"
    assert (supla / JOURNAL_NAME).read_bytes() == b"{broken"
    gateway.request_stop()
    assert await asyncio.wait_for(task, 10) == 0


async def test_redaction_is_refreshed_on_registered_and_before_resume(tmp_path: Path) -> None:
    paths = gateway_paths(tmp_path)
    supla = paths.data_dir / "supla"
    old = IdentityFiles.create(supla)
    gateway = Gateway(paths, {"GATEWAY_TRANSPORT": "fake"}, io.StringIO())
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.supervisor is not None and gateway.supervisor.running)
    assert old.guid in gateway.redaction and old.authkey in gateway.redaction
    (supla / "identity").unlink()
    new = IdentityFiles.create(supla, ["identity"])
    gateway._on_supla_status({"cloud_connection": "connected", "registration": "registered"})
    await wait_until(lambda: new.guid in gateway.redaction)
    third = IdentityFiles.create(supla, ["identity"])
    supervisor = gateway.supervisor
    assert supervisor is not None
    hold = Hold()
    await supervisor.pause(hold)
    hold.held = False
    await supervisor.resume(cleared_by_reset=True)  # reads the file before the start
    assert third.guid in gateway.redaction and old.guid in gateway.redaction
    gateway.request_stop()
    assert await asyncio.wait_for(task, 10) == 0


class Hold:
    held = True


# --- recover() at start (RD-U6-10) ------------------------------------------------------


def interrupted(supla: Path, moved: int, journal: bool = True, backup_dir: bool = True) -> str:
    """The state after the reset stopped with ``moved`` files in the backup."""
    name = "identity-backup-20261211T090000Z"
    if journal:
        moves = tuple((file, True) for file in RESET_FILES)
        (supla / JOURNAL_NAME).write_bytes(Journal(name, moves).to_bytes())
    if backup_dir:
        (supla / name).mkdir(mode=0o700)
    for file in RESET_FILES[:moved]:
        (supla / file).rename(supla / name / file)
    return name


@pytest.mark.parametrize(
    ("moved", "backup_dir", "expected"),
    [
        (0, False, "rolled_back"),  # after step 3 (journal)
        (0, True, "rolled_back"),  # after step 4 (backup directory)
        (1, True, "rolled_back"),
        (2, True, "rolled_back"),
        (3, True, "rolled_back"),
        (4, True, "completed"),  # identity moved: the commit point
    ],
)
async def test_recover_completes_or_rolls_back(
    clock: FakeClock, tmp_path: Path, moved: int, backup_dir: bool, expected: str
) -> None:
    s = make_setup(clock, tmp_path)
    before = digests(s.supla)
    name = interrupted(s.supla, moved, backup_dir=backup_dir)
    assert await s.resetter.recover() == expected
    assert not (s.supla / JOURNAL_NAME).exists()
    top = {k: v for k, v in digests(s.supla).items() if "/" not in k}
    if expected == "completed":
        assert top == {} and digests(s.supla / name) == before
    else:
        assert top == before


async def test_recover_without_journal_and_after_step_6(clock: FakeClock, tmp_path: Path) -> None:
    s = make_setup(clock, tmp_path)
    assert await s.resetter.recover() == "none"
    interrupted(s.supla, 4, journal=False)
    assert await s.resetter.recover() == "none"


@pytest.mark.parametrize("damage", ["journal", "missing_file", "rename"])
async def test_recover_failure_keeps_journal_and_backup(
    clock: FakeClock, tmp_path: Path, caplog: pytest.LogCaptureFixture, damage: str
) -> None:
    s = make_setup(clock, tmp_path)
    name = interrupted(s.supla, 2)
    if damage == "journal":
        (s.supla / JOURNAL_NAME).write_bytes(b'{"format": 1, "backup_dir": "../x"')
    elif damage == "missing_file":
        (s.supla / name / "config.json").unlink()
    else:
        s.files.fail["rename:channels-registered.json"] = 1
    journal = (s.supla / JOURNAL_NAME).read_bytes()
    with caplog.at_level(logging.ERROR, logger="gateway.supla_identity"):
        assert await s.resetter.recover() == "failed"
    assert (s.supla / JOURNAL_NAME).read_bytes() == journal
    assert (s.supla / name).is_dir()
    assert "docs/next-steps/" in caplog.text
    assert s.identity.guid not in caplog.text


@pytest.mark.parametrize(
    "document",
    [
        {"format": 2, "backup_dir": "identity-backup-20261211T090000Z", "moves": []},
        {"format": 1, "backup_dir": "../etc", "moves": []},
        {"format": 1, "backup_dir": "identity-backup-20261211T090000Z", "moves": []},
        {
            "format": 1,
            "backup_dir": "identity-backup-20261211T090000Z",
            "moves": [{"file": name, "present": "yes"} for name in RESET_FILES],
        },
    ],
)
def test_journal_format_is_strict(document: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        Journal.parse(json.dumps(document).encode())
    with pytest.raises(ValueError):
        Journal.parse(b"\xff")
