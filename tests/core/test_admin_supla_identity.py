"""C5 ``supla_identity_reset`` and the SUPLA process in ``status`` (U6 BR5.4, SD-U6-5, OD-U6-5).

A real ``AdminServer`` on a Unix socket in ``tmp_path``; the reset is the real
``IdentityResetter`` with the real ``SuplaSupervisor`` and a fake SUPLA
process, so the answer, the files and the log are checked end to end.
GUID and AUTHKEY are generated per test.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from supla_fakes import FakeSpawner, IdentityFiles, settle

from core.conftest import FakeClock
from core.test_admin_socket import Client, running
from gateway.admin import AdminServer
from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.runtime import SuplaSupervisor
from gateway.supla_identity import IdentityResetError, IdentityResetter

NAME = "Test gateway"


@dataclass
class Setup:
    path: Path
    supla: Path
    identity: IdentityFiles
    spawner: FakeSpawner
    supervisor: SuplaSupervisor
    core: CoreRuntime

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        reader, writer = await asyncio.open_unix_connection(str(self.path))
        client = Client(reader, writer)
        try:
            return await client.request({"request_id": "r1", **message})
        finally:
            await client.close()


async def start_server(
    tmp_path: Path, clock: FakeClock, reset: Any = "real"
) -> tuple[AdminServer, Setup]:
    redaction = RedactionList()
    core = CoreRuntime(
        CorePaths(data_dir=tmp_path), {}, redaction=redaction, error_log=ErrorLog(redaction)
    )
    supla = tmp_path / "supla"
    identity = IdentityFiles.create(supla)
    spawner = FakeSpawner(clock)
    supervisor = SuplaSupervisor(
        ["supla-gateway"], {}, redaction, io.StringIO(), clock=clock, spawn=spawner
    )
    resetter = IdentityResetter(supla, supervisor, NAME, clock=clock)
    path = tmp_path / "run" / "admin.sock"
    server = AdminServer(
        path, core, redaction, identity_reset=resetter.reset if reset == "real" else reset
    )
    await server.start()
    supervisor.start()
    await settle()
    return server, Setup(path, supla, identity, spawner, supervisor, core)


@pytest.fixture
async def setup(tmp_path: Path, clock: FakeClock) -> AsyncIterator[Setup]:
    server, item = await start_server(tmp_path, clock)
    yield item
    await item.supervisor.stop(1)
    await server.close()


async def test_reset_answers_with_the_backup_name_only(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        answer = await setup.request(
            {"type": "supla_identity_reset", "confirm": NAME, "path": "../../etc", "x": 1}
        )
    assert answer["type"] == "result"
    data = answer["data"]
    assert set(data) == {"outcome", "backup_dir"} and data["outcome"] == "reset"
    assert (setup.supla / data["backup_dir"] / "identity").is_file()
    assert not (setup.supla / "identity").exists()
    assert not (setup.supla.parent / "etc").exists()
    await settle()
    assert setup.spawner.starts == 2
    text = caplog.text + str(answer)
    assert setup.identity.guid not in text and setup.identity.authkey not in text


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"confirm": "Test Gateway"}, "confirm_mismatch"),
        ({"confirm": NAME + " "}, "confirm_mismatch"),
        ({}, "invalid"),
        ({"confirm": 7}, "invalid"),
    ],
)
async def test_refusals_are_c5_errors_and_change_nothing(
    setup: Setup, message: dict[str, Any], code: str
) -> None:
    answer = await setup.request({"type": "supla_identity_reset", **message})
    assert answer["type"] == "error" and answer["code"] == code
    assert (setup.supla / "identity").is_file() and (setup.supla / "rejected").is_file()
    assert setup.spawner.processes[0].signals == []


async def test_not_rejected_gateway_gets_supla_not_rejected(setup: Setup) -> None:
    (setup.supla / "rejected").unlink()
    answer = await setup.request({"type": "supla_identity_reset", "confirm": NAME})
    assert (answer["type"], answer["code"]) == ("error", "supla_not_rejected")


@pytest.mark.parametrize("code", ["device_busy", "reset_timeout", "io_error"])
async def test_reset_error_codes_reach_the_client(
    tmp_path: Path, clock: FakeClock, code: str
) -> None:
    async def failing(confirm: object) -> dict[str, Any]:
        raise IdentityResetError(code, f"{code} for the test")

    server, item = await start_server(tmp_path, clock, failing)
    try:
        answer = await item.request({"type": "supla_identity_reset", "confirm": NAME})
        assert (answer["type"], answer["code"]) == ("error", code)
    finally:
        await item.supervisor.stop(1)
        await server.close()


async def test_without_a_resetter_the_request_is_invalid(tmp_path: Path, clock: FakeClock) -> None:
    server, item = await start_server(tmp_path, clock, None)
    try:
        answer = await item.request({"type": "supla_identity_reset", "confirm": NAME})
        assert (answer["type"], answer["code"]) == ("error", "invalid")
    finally:
        await item.supervisor.stop(1)
        await server.close()


async def test_c5_status_has_the_supla_process_state(tmp_path: Path, clock: FakeClock) -> None:
    async with running(tmp_path, clock) as setup:
        setup.core.supla_process_probe = lambda: {
            "supla_process": "blocked",
            "supla_state_age_s": 4.0,
            "channel_set_restarts": 1,
            "blocked_reason": "channel_registry_corrupt",
        }
        client = await setup.connect()
        answer = await client.request({"request_id": "s", "type": "status"})
        await client.close()
    supla = answer["data"]["supla"]
    assert supla["supla_process"] == "blocked"
    assert supla["blocked_reason"] == "channel_registry_corrupt"
    assert supla["channel_set_restarts"] == 1 and supla["registration"] == "pending"
