"""Integration of ``gateway run`` with the core (plan Step 12; S10, S11, 8 devices, SIGTERM).

The gateway runs in this process (``Gateway``) or as ``python -m gateway.cli
run``, with ``FakeTuyaTransport`` and the SUPLA stand-in from
``tests/fixtures``. Every secret is a fake value generated here.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import io
import json
import logging
import os
import secrets
import signal
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from core.conftest import SLOW_CALLBACK_S
from gateway.core import CorePaths, CoreRuntime, NewDevice
from gateway.healthcheck import main_health
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.runtime import Gateway, RuntimePaths

REPO_ROOT = Path(__file__).resolve().parents[2]
STAND_IN = REPO_ROOT / "tests" / "fixtures" / "fake_supla_process.py"
HEADER = """\
gateway:
  id: test-gateway
  name: Test gateway
  supla_server: svr.example.invalid
  timeouts:
    command_confirm_s: 3
devices:
"""


def device_entry(device_id: str, index: int, *, profile: str = "test-sim-ac") -> str:
    prefix = "TEST_" + device_id.upper().replace("-", "_")
    return (
        f"  - id: {device_id}\n    name: Device {index}\n    profile: {profile}\n"
        f"    connection:\n      address: 192.0.2.{10 + index}\n"
        f"      device_id_env: {prefix}_DEVICE_ID\n      local_key_env: {prefix}_LOCAL_KEY\n"
    )


def fake_secret(kind: str) -> str:
    return f"test-{kind}-{secrets.token_hex(8)}"


@pytest.fixture(autouse=True)
def restore_gateway_logger() -> Iterator[None]:
    logger = logging.getLogger("gateway")
    handlers, level, propagate = list(logger.handlers), logger.level, logger.propagate
    yield
    logger.handlers[:] = handlers
    logger.setLevel(level)
    logger.propagate = propagate


@dataclass
class Running:
    gateway: Gateway
    paths: RuntimePaths
    environ: dict[str, str]
    output: io.StringIO
    task: asyncio.Task[int]

    @property
    def core(self) -> CoreRuntime:
        assert self.gateway.core is not None
        return self.gateway.core


async def wait_until(predicate: Callable[[], bool], timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.02)


def runtime_paths(tmp_path: Path, config_text: str) -> RuntimePaths:
    config = tmp_path / "gateway.yaml"
    config.write_text(config_text, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    return RuntimePaths(
        config=config,
        data_dir=data,
        run_dir=tmp_path / "run",
        profiles_dir=REPO_ROOT / "profiles",
        supla_command=(sys.executable, str(STAND_IN), "bridge"),
        secrets_dir=tmp_path / "run-secrets",
    )


@contextlib.asynccontextmanager
async def running(paths: RuntimePaths, environ: dict[str, str]) -> AsyncIterator[Running]:
    output = io.StringIO()
    gateway = Gateway(paths, environ, output)
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.health is not None or task.done())
    try:
        yield Running(gateway, paths, environ, output, task)
    finally:
        gateway.request_stop()
        assert await asyncio.wait_for(task, 15) == 0


async def admin_request(path: Path, message: dict[str, Any]) -> dict[str, Any]:
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write((json.dumps({"v": 1, **message}) + "\n").encode())
    await writer.drain()
    line = await asyncio.wait_for(reader.readline(), 5)
    writer.close()
    with contextlib.suppress(ConnectionError):
        await writer.wait_closed()
    answer = json.loads(line)
    assert isinstance(answer, dict)
    return answer


async def add_panel_devices(paths: RuntimePaths, environ: dict[str, str], ids: list[str]) -> None:
    """Add panel devices with a short-lived core (the store and the panel file stay)."""
    redaction = RedactionList()
    core = await CoreRuntime.open(
        CorePaths(paths.config, paths.data_dir, paths.profiles_dir, paths.secrets_dir),
        environ,
        redaction=redaction,
        error_log=ErrorLog(redaction),
    )
    for index, device_id in enumerate(ids):
        await core.add_device(
            NewDevice(
                device_id,
                f"Panel {index}",
                "test-sim-ac",
                f"192.0.2.{100 + index}",
                fake_secret("device-id"),
                fake_secret("local-key"),
            )
        )
    await core.close()


async def test_s10_injected_secrets_never_reach_any_output(tmp_path: Path) -> None:
    paths = runtime_paths(tmp_path, HEADER + device_entry("living-room", 0))
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "SUPLA_EMAIL": f"author-{secrets.token_hex(4)}@example.invalid",
        "GATEWAY_SECRET_STORE_PASSWORD": fake_secret("store-password"),
        "TEST_LIVING_ROOM_DEVICE_ID": fake_secret("device-id"),
        "TEST_LIVING_ROOM_LOCAL_KEY": fake_secret("local-key"),
        "PATH": os.environ.get("PATH", ""),
    }
    identity = paths.data_dir / "supla" / "identity"
    identity.parent.mkdir(mode=0o700)
    guid, authkey = secrets.token_hex(16), secrets.token_hex(16)
    identity.write_text(f"guid={guid}\nauthkey={authkey}\n", encoding="utf-8")
    await add_panel_devices(paths, environ, ["bedroom"])
    assert paths.data_dir.joinpath("config", "devices.panel.yaml").exists()
    store_secrets = [environ["GATEWAY_SECRET_STORE_PASSWORD"]]
    async with running(paths, environ) as run:
        core = run.core
        assert core.store is not None
        entry = core.store.get("bedroom")
        assert entry is not None
        store_secrets += [entry.tuya_device_id, entry.local_key]
        await wait_until(lambda: set(core.connection_states().values()) == {"online"})
        logging.getLogger("gateway.test").error(
            "injected failure key=%s guid=%s", environ["TEST_LIVING_ROOM_LOCAL_KEY"], guid
        )
        try:
            raise RuntimeError(entry.local_key)
        except RuntimeError:
            logging.getLogger("gateway.test").exception("injected exception")
        answers = [
            await admin_request(paths.admin_socket, {"request_id": "a", "type": "list_devices"}),
            await admin_request(
                paths.admin_socket, {"request_id": "b", "type": "read_dps", "device_id": "bedroom"}
            ),
        ]
        assert answers[1]["type"] == "result"
        status = json.dumps(core.status().to_dict(core.redaction))
        errors = json.dumps([event.to_dict() for event in core.recent_errors(100)])
        assert "[REDACTED]" in errors
    log_file = paths.log_file.read_text(encoding="utf-8")
    outputs = {
        "stdout": run.output.getvalue(),
        "log file": log_file,
        "status": status,
        "recent errors": errors,
        "admin": json.dumps(answers),
    }
    injected = [
        environ["SUPLA_EMAIL"],
        environ["TEST_LIVING_ROOM_DEVICE_ID"],
        environ["TEST_LIVING_ROOM_LOCAL_KEY"],
        guid,
        authkey,
        *store_secrets,
    ]
    for name, text in outputs.items():
        for value in injected:
            assert value not in text, f"secret found in {name}"
    assert "injected failure" in log_file


async def test_s11_bad_entry_and_unknown_profile_block_only_themselves(tmp_path: Path) -> None:
    missing_name = (
        "  - id: no-name\n    profile: test-sim-ac\n    connection:\n"
        "      address: 192.0.2.30\n      device_id_env: A_ID\n      local_key_env: A_KEY\n"
    )
    config = (
        HEADER
        + missing_name
        + device_entry("unknown-profile", 1, profile="missing-profile")
        + device_entry("living-room", 2)
    )
    paths = runtime_paths(tmp_path, config)
    async with running(paths, {"GATEWAY_TRANSPORT": "fake"}) as run:
        core = run.core
        await wait_until(lambda: core.connection_states().get("living-room") == "online")
        devices = {device.device_id: device for device in core.status().devices}
        assert devices["unknown-profile"].connection_state == "config_error"
        assert "unknown profile" in str(devices["unknown-profile"].validation_error)
        rejected = devices["no-name"]
        assert rejected.connection_state == "config_error"
        assert "name" in str(rejected.validation_error)
        assert core.connection_states() == {
            "unknown-profile": "config_error",
            "living-room": "online",
        }


async def test_eight_devices_from_two_files_without_blocking_the_loop(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    yaml_ids = [f"yaml-{n}" for n in range(5)]
    panel_ids = [f"panel-{n}" for n in range(3)]
    config = HEADER + "".join(device_entry(name, n) for n, name in enumerate(yaml_ids))
    paths = runtime_paths(tmp_path, config)
    environ = {"GATEWAY_TRANSPORT": "fake", "GATEWAY_SECRET_STORE_PASSWORD": fake_secret("pw")}
    await add_panel_devices(paths, environ, panel_ids)
    loop = asyncio.get_running_loop()
    # Garbage left by the earlier tests of a full run is collected first, so a
    # collection pause of that garbage is not counted against the core.
    gc.collect()
    loop.set_debug(True)
    loop.slow_callback_duration = SLOW_CALLBACK_S
    caplog.set_level(logging.WARNING, logger="asyncio")
    try:
        async with running(paths, environ) as run:
            core = run.core
            await wait_until(
                lambda: list(core.connection_states().values()) == ["online"] * 8, timeout=20
            )
            views = core.snapshot()
            assert [view.subdevice_id for view in views] == list(range(1, 9))
            assert {view.device_id for view in views} == set(yaml_ids + panel_ids)
            assert core.transports is not None
            for name in yaml_ids + panel_ids:
                core.transports.fakes[name].inject_external_change({"1": True})
            await wait_until(lambda: all(view.state["power"] for view in core.snapshot()))
            ids = []
            for round_number in range(3):
                for name in yaml_ids + panel_ids:
                    temperature = 18 + round_number
                    ids.append(await core.submit_command(name, {"target_temperature": temperature}))
                await asyncio.sleep(0.1)
            results = [await core.wait_result(command_id, 10) for command_id in ids]
            assert {result.status.value for result in results} <= {"confirmed", "superseded"}
            assert all(
                core.sync is not None
                and core.sync.device_state(name).confirmed_state["target_temperature"] == 20
                for name in yaml_ids + panel_ids
            )
    finally:
        slow = [record.getMessage() for record in caplog.records if "took" in record.getMessage()]
        # the probe proves that the check sees a slow callback
        loop.call_soon(time.sleep, SLOW_CALLBACK_S + 0.01)
        await asyncio.sleep(SLOW_CALLBACK_S + 0.05)
        probe = [record.getMessage() for record in caplog.records if "took" in record.getMessage()]
        loop.set_debug(False)
    assert slow == []
    assert len(probe) == 1


async def test_admin_reset_and_gateway_health_in_a_running_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = runtime_paths(tmp_path, HEADER + device_entry("living-room", 0))
    async with running(paths, {"GATEWAY_TRANSPORT": "fake"}) as run:
        await wait_until(lambda: run.core.connection_states()["living-room"] == "online")
        reset = await admin_request(
            paths.admin_socket,
            {"request_id": "r", "type": "reset_device", "device_id": "living-room"},
        )
        assert reset["data"]["supervisor_generation"] == 2
        await wait_until(lambda: run.core.connection_states()["living-room"] == "online")
        await wait_until(lambda: run.gateway.health_document()["healthy"])
        assert run.gateway.health is not None
        await run.gateway.health.write_once()
        monkeypatch.setenv("GATEWAY_RUN_DIR", str(paths.run_dir))
        assert main_health(os.environ) == 0
        document = json.loads(capsys.readouterr().out)
        assert document["devices"] == {"living-room": "online"}
        assert document["started_at"] and document["bridge_connection"] == "connected"
        assert oct(paths.run_dir.stat().st_mode & 0o777) == "0o700"


async def test_sigterm_stops_gateway_run(tmp_path: Path) -> None:
    paths = runtime_paths(tmp_path, HEADER + device_entry("living-room", 0))
    environ = {
        "PATH": os.environ.get("PATH", ""),
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_CONFIG": str(paths.config),
        "GATEWAY_DATA_DIR": str(paths.data_dir),
        "GATEWAY_RUN_DIR": str(paths.run_dir),
        "GATEWAY_PROFILES_DIR": str(paths.profiles_dir),
        "GATEWAY_SUPLA_COMMAND": f"{sys.executable} {STAND_IN} bridge",
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "gateway.cli",
        "run",
        env=environ,
        cwd=str(REPO_ROOT),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    lines: list[str] = []

    async def collect() -> None:
        assert process.stdout is not None
        while line := await process.stdout.readline():
            lines.append(line.decode("utf-8", errors="replace"))

    reader = asyncio.create_task(collect())
    try:
        await wait_until(lambda: any("stand-in connected" in line for line in lines), 20)
        process.send_signal(signal.SIGTERM)
        await asyncio.wait_for(process.wait(), 20)
        await asyncio.wait_for(reader, 5)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    text = "".join(lines)
    assert process.returncode == 0, text
    assert "gateway stopping" in text
    assert "supla INFO test stand-in stopping" in text
    assert "gateway stopped" in text
    assert not paths.admin_socket.exists()
    assert not paths.bridge_socket.exists()
