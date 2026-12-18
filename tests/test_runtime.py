"""Tests for gateway run: child process, restarts, shutdown, health, redaction (plan Step 20)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import shutil
import stat
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gateway import cli
from gateway.backup import BackupOptions, create_backup, stage_restore
from gateway.clock import isoformat
from gateway.observability.health import read_health
from gateway.observability.logs import configure_logging, forward_line
from gateway.observability.redaction import REDACTED, RedactionList
from gateway.registry.storage import write_atomic
from gateway.runtime import (
    CHILD_ENVIRONMENT,
    EXIT_CONFIG,
    DataDirError,
    Gateway,
    ProcessStatus,
    RuntimePaths,
    SuplaSupervisor,
    check_data_dir,
    child_environment,
)

FIXTURES = Path(__file__).parent / "fixtures"
STAND_IN = str(FIXTURES / "fake_supla_process.py")
REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def restore_gateway_logger() -> Iterator[None]:
    """``configure_logging`` replaces the handlers of the ``gateway`` logger; undo it."""
    logger = logging.getLogger("gateway")
    handlers, level, propagate = list(logger.handlers), logger.level, logger.propagate
    yield
    logger.handlers[:] = handlers
    logger.setLevel(level)
    logger.propagate = propagate


def stand_in(mode: str) -> list[str]:
    return [sys.executable, STAND_IN, mode]


async def wait_until(predicate: object, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():  # type: ignore[operator]
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.02)


# --- child environment (SD2) ---------------------------------------------------


def test_child_environment_keeps_only_the_allowed_variables(
    test_local_key: str, test_device_id: str
) -> None:
    environ = {
        "SUPLA_EMAIL": "author@example.invalid",
        "TEST_LOCAL_KEY": test_local_key,
        "TEST_DEVICE_ID": test_device_id,
        "PATH": "/usr/bin",
        "TZ": "Europe/Warsaw",
        "LANG": "",
    }
    result = child_environment(environ, {"SUPLA_SERVER": "svr.example.invalid"})
    assert result == {
        "SUPLA_EMAIL": "author@example.invalid",
        "SUPLA_SERVER": "svr.example.invalid",
        "TZ": "Europe/Warsaw",
    }
    assert set(result) <= set(CHILD_ENVIRONMENT)


async def test_child_process_sees_only_the_allowed_variables(
    test_local_key: str, test_device_id: str
) -> None:
    environ = {**os.environ, "TEST_LOCAL_KEY": test_local_key, "TEST_DEVICE_ID": test_device_id}
    output = io.StringIO()
    supervisor = SuplaSupervisor(
        stand_in("env"),
        child_environment(environ, {"GATEWAY_DATA_DIR": "/data"}),
        RedactionList(),
        output,
        backoff=(10, 10),
    )
    supervisor.start()
    await wait_until(lambda: supervisor.restart_count == 1)
    await supervisor.stop(1)
    seen = json.loads(output.getvalue().splitlines()[0])
    assert set(seen) - {"LC_CTYPE"} <= set(CHILD_ENVIRONMENT)  # CPython may add LC_CTYPE
    assert test_local_key not in output.getvalue()
    assert test_device_id not in output.getvalue()


# --- restarts and stopping (BR7.1, BR7.2) ------------------------------------------


async def test_restart_delay_doubles_up_to_the_maximum(caplog: pytest.LogCaptureFixture) -> None:
    supervisor = SuplaSupervisor(
        stand_in("exit"), {}, RedactionList(), io.StringIO(), backoff=(0.05, 0.2)
    )
    with caplog.at_level(logging.WARNING, logger="gateway.runtime"):
        supervisor.start()
        await wait_until(lambda: supervisor.restart_count >= 4)
        await supervisor.stop(1)
    delays = [
        record.getMessage().rsplit("next_restart_s=", 1)[1]
        for record in caplog.records
        if "next_restart_s=" in record.getMessage()
    ]
    assert delays[:4] == ["0.05", "0.1", "0.2", "0.2"]
    assert supervisor.last_exit_code == 1
    assert supervisor.status is ProcessStatus.STOPPED


async def test_sigterm_then_sigkill_after_the_grace_time() -> None:
    output = io.StringIO()
    stubborn = SuplaSupervisor(stand_in("ignore-term"), {}, RedactionList(), output)
    stubborn.start()
    await wait_until(lambda: "ready" in output.getvalue())
    started = time.monotonic()
    await stubborn.stop(0.3)
    assert 0.25 <= time.monotonic() - started < 3
    assert stubborn.status is ProcessStatus.FAILED
    assert stubborn.restart_count == 0


async def test_stop_while_the_process_is_starting_still_stops_it() -> None:
    # stop() right after start(): the child does not exist yet when stop() looks for it.
    # The supervisor must still signal it (SIGKILL after the grace time) instead of
    # waiting for a child that runs on.
    supervisor = SuplaSupervisor(stand_in("ignore-term"), {}, RedactionList(), io.StringIO())
    supervisor.start()
    await asyncio.sleep(0)  # the task now waits inside create_subprocess_exec
    started = time.monotonic()
    await asyncio.wait_for(supervisor.stop(0.3), 5)
    assert time.monotonic() - started < 3
    assert supervisor.process is not None
    assert supervisor.process.returncode is not None
    assert supervisor.status in {ProcessStatus.STOPPED, ProcessStatus.FAILED}
    assert supervisor.restart_count == 0
    assert not supervisor.running


async def test_missing_binary_is_logged_and_retried(caplog: pytest.LogCaptureFixture) -> None:
    supervisor = SuplaSupervisor(
        ["/nonexistent/supla-gateway"], {}, RedactionList(), io.StringIO(), backoff=(0.05, 0.05)
    )
    with caplog.at_level(logging.ERROR, logger="gateway.runtime"):
        supervisor.start()
        await wait_until(lambda: supervisor.restart_count >= 2)
        await supervisor.stop(1)
    assert "supla process cannot start" in caplog.text
    assert not supervisor.running


# --- data directory (SD5) ------------------------------------------------------


def test_unwritable_data_dir_explains_chown(tmp_path: Path) -> None:
    check_data_dir(tmp_path)
    assert list(tmp_path.iterdir()) == []
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    try:
        if os.access(locked, os.W_OK):  # running as root: permissions do not apply
            pytest.skip("permission checks do not apply to root")
        with pytest.raises(DataDirError, match=r"chown -R 10001:10001"):
            check_data_dir(locked)
    finally:
        locked.chmod(0o700)


def paths_for(tmp_path: Path, command: list[str], data_dir: Path | None = None) -> RuntimePaths:
    config = tmp_path / "gateway.yaml"
    shutil.copy(FIXTURES / "gateway-valid.yaml", config)
    data = data_dir or tmp_path / "data"
    data.mkdir(exist_ok=True)
    return RuntimePaths(
        config=config,
        data_dir=data,
        run_dir=tmp_path / "run",
        profiles_dir=REPO_ROOT / "profiles",
        supla_command=tuple(command),
        secrets_dir=tmp_path / "run-secrets",  # /run/secrets of the host must not leak in
    )


async def test_gateway_run_exits_78_on_unwritable_data_dir(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("permission checks do not apply to root")
    data = tmp_path / "data"
    data.mkdir(mode=0o500)
    output = io.StringIO()
    try:
        code = await Gateway(paths_for(tmp_path, stand_in("bridge"), data), {}, output).run()
    finally:
        data.chmod(0o700)
    assert code == EXIT_CONFIG
    assert "chown -R 10001:10001" in output.getvalue()


async def test_gateway_run_exits_78_on_bad_configuration(tmp_path: Path) -> None:
    output = io.StringIO()
    environ = {"GATEWAY_TRANSPORT": "serial"}
    code = await Gateway(paths_for(tmp_path, stand_in("bridge")), environ, output).run()
    assert code == EXIT_CONFIG
    assert "GATEWAY_TRANSPORT: expected one of tinytuya, fake" in output.getvalue()


# --- health (BR7.3 of U1, replaced by NFR8.10 / RD-U4-4 in U4) ---------------------------


def write_health(path: Path, document: dict[str, object]) -> None:
    write_atomic(path, (json.dumps(document) + "\n").encode("utf-8"))


def test_health_document_and_gateway_health(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    document = {
        "checked_at": isoformat(now),
        "started_at": isoformat(now - timedelta(seconds=90)),
        "supla_process": "down",
        "bridge_connection": "disconnected",
        "bridge_gap_s": 45.0,
        "devices": {"test-sim": "online"},
    }
    path = tmp_path / "health.json"
    write_health(path, document)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    code, read_back = read_health(path, now)
    assert code == 1
    assert "supla process is down" in read_back["reasons"]
    assert any("no bridge session" in reason for reason in read_back["reasons"])


def test_health_file_age_and_bad_files(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    now = datetime.now(UTC)
    fresh = {
        "checked_at": isoformat(now),
        "started_at": isoformat(now - timedelta(seconds=5)),
        "supla_process": "running",
        "bridge_gap_s": 1.0,
    }
    write_health(path, fresh)
    assert read_health(path, now)[0] == 0
    assert read_health(path, now + timedelta(seconds=20))[0] == 0  # the limit is 30 s now
    code, document = read_health(path, now + timedelta(seconds=35))
    assert code == 1
    assert document["reasons"] == ["health file older than 30s"]
    path.write_text("[]", encoding="utf-8")
    assert read_health(path, now)[0] == 1
    path.write_text("{}", encoding="utf-8")
    assert read_health(path, now)[1]["reasons"] == [
        "health file has no valid checked_at or started_at"
    ]
    assert read_health(tmp_path / "missing.json", now)[0] == 1


def test_gateway_health_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GATEWAY_RUN_DIR", str(tmp_path))
    assert cli.main(["health"]) == 1
    assert json.loads(capsys.readouterr().out)["healthy"] is False
    assert cli.main([]) == 0


# --- redaction (SD4) ------------------------------------------------------------


def test_log_lines_are_formatted_and_redacted(test_local_key: str) -> None:
    redaction = RedactionList([test_local_key])
    stream = io.StringIO()
    configure_logging("INFO", redaction, stream)
    log = logging.getLogger("gateway.test")
    log.info("connecting key=%s", test_local_key)
    try:
        raise ValueError(test_local_key)
    except ValueError:
        log.exception("failed")
    log.debug("not shown")
    lines = stream.getvalue().splitlines()
    assert len(lines) == 2
    timestamp, process, level, module, *rest = lines[0].split(" ")
    assert timestamp.endswith("Z")
    assert (process, level, module) == ("core", "INFO", "gateway.test")
    assert rest == ["connecting", f"key={REDACTED}"]
    assert test_local_key not in stream.getvalue()
    forward_line(f"supla INFO guid={test_local_key}\n", redaction, stream)
    assert stream.getvalue().splitlines()[-1] == f"supla INFO guid={REDACTED}"


# --- the whole core process ----------------------------------------------------------


async def test_gateway_runs_with_stand_in_and_stops_cleanly(
    tmp_path: Path, test_local_key: str, test_device_id: str
) -> None:
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "SUPLA_EMAIL": "author@example.invalid",
        "TEST_LIVING_DEVICE_ID": test_device_id,
        "TEST_LIVING_LOCAL_KEY": test_local_key,
        "PATH": os.environ.get("PATH", ""),
    }
    output = io.StringIO()
    paths = paths_for(tmp_path, stand_in("bridge"))
    (tmp_path / "gateway.yaml").write_text(
        (FIXTURES / "gateway-valid.yaml").read_text(encoding="utf-8")
        + "  - id: broken\n    name: Broken\n    profile: missing-profile\n"
        "    connection: {address: 192.0.2.13, device_id_env: X_ID, local_key_env: X_KEY}\n",
        encoding="utf-8",
    )
    gateway = Gateway(paths, environ, output)
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.health_document()["healthy"])
    document = gateway.health_document()
    assert document["devices"]["living-room"] in {"online", "connecting"}
    assert document["devices"]["office"] == "disabled"
    assert document["devices"]["broken"] == "config_error"
    assert gateway.core is not None
    numbers = {view.device_id: view.subdevice_id for view in gateway.core.snapshot()}
    assert numbers == {"living-room": 1, "bedroom": 2, "office": 3, "broken": 4}
    core = gateway.core
    await wait_until(lambda: core.board.supla.get("registration") == "error")
    await wait_until(lambda: paths.health_file.exists())
    assert gateway.health is not None
    await gateway.health.write_once()  # the loop writes every 5 s
    assert read_health(paths.health_file, datetime.now(UTC))[0] == 0
    gateway.request_stop()
    assert await asyncio.wait_for(task, 10) == 0
    assert not paths.bridge_socket.exists()
    assert not paths.admin_socket.exists()
    assert not paths.fake_control_socket.exists()
    log = output.getvalue()
    assert "supla INFO test stand-in stopping" in log
    assert "author@example.invalid" not in log
    assert test_local_key not in log
    assert test_device_id not in log
    assert "supla status cloud_connection=disconnected registration=error" in log
    channels = json.loads((paths.data_dir / "channels.json").read_text(encoding="utf-8"))
    assert [entry["device_id"] for entry in channels["allocations"]] == [
        "living-room",
        "bedroom",
        "office",
        "broken",
    ]


async def test_gateway_with_damaged_channel_file_starts_no_devices(tmp_path: Path) -> None:
    output = io.StringIO()
    paths = paths_for(tmp_path, stand_in("bridge"))
    (paths.data_dir / "channels.json").write_text("{damaged", encoding="utf-8")
    gateway = Gateway(paths, {"GATEWAY_TRANSPORT": "fake"}, output)
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.health is not None)
    states = gateway.health_document()["devices"]
    assert states == {
        "living-room": "config_error",
        "bedroom": "config_error",
        "office": "disabled",
    }
    assert gateway.core is not None
    assert any("channels.json" in problem for problem in gateway.core.status().problems)
    gateway.request_stop()
    assert await asyncio.wait_for(task, 10) == 0
    assert "channel ranges unavailable, no device is started" in output.getvalue()
    assert (paths.data_dir / "channels.json").read_text(encoding="utf-8") == "{damaged"


async def test_tinytuya_transport_blocks_devices_in_u1(tmp_path: Path) -> None:
    output = io.StringIO()
    gateway = Gateway(paths_for(tmp_path, stand_in("bridge")), {}, output)
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.health is not None)
    states = gateway.health_document()["devices"]
    assert states == {
        "living-room": "config_error",
        "bedroom": "config_error",
        "office": "disabled",
    }
    gateway.request_stop()
    assert await asyncio.wait_for(task, 10) == 0
    log = output.getvalue()
    assert "supla cloud not configured missing=SUPLA_EMAIL,SUPLA_SERVER" in log


def test_runtime_paths_from_environment() -> None:
    paths = RuntimePaths.from_environment(
        {
            "GATEWAY_RUN_DIR": "/srv/gateway-run",
            "GATEWAY_SUPLA_COMMAND": "python3 stand_in.py bridge",
        }
    )
    assert paths.bridge_socket == Path("/srv/gateway-run/bridge.sock")
    assert paths.supla_command == ("python3", "stand_in.py", "bridge")
    assert RuntimePaths.from_environment({}).data_dir == Path("/data")


# --- a restore staged by gateway backup restore -----------------------------------------


async def test_gateway_start_puts_a_staged_restore_in_place_first(tmp_path: Path) -> None:
    source = tmp_path / "old-data"
    source.mkdir()
    (source / "channels.json").write_text('{"from": "backup"}\n', encoding="utf-8")
    password = "test-backup-pass"  # noqa: S105 - a test value
    made = create_backup(source, tmp_path / "b.gwbk", password, BackupOptions(), version="0")
    paths = paths_for(tmp_path, stand_in("bridge"))
    (paths.data_dir / "channels.json").write_text('{"from": "now"}\n', encoding="utf-8")
    stage_restore(paths.data_dir, made.path, password)
    output = io.StringIO()
    # A bad configuration stops the start right after the restore (no core runs).
    code = await Gateway(paths, {"GATEWAY_TRANSPORT": "serial"}, output).run()
    assert code == EXIT_CONFIG
    restored = (paths.data_dir / "channels.json").read_text(encoding="utf-8")
    assert restored == '{"from": "backup"}\n'
    assert "data restored from the backup" in output.getvalue()
    assert not (paths.data_dir / "restore-pending").exists()


async def test_a_restore_that_cannot_be_applied_stops_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(data_dir: Path) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr("gateway.runtime.apply_pending_restore", broken)
    output = io.StringIO()
    code = await Gateway(paths_for(tmp_path, stand_in("bridge")), {}, output).run()
    assert code == EXIT_CONFIG
    assert "restore-pending not applied: read-only file system" in output.getvalue()
