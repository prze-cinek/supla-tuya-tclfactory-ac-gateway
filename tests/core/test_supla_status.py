"""SUPLA Cloud status in ``gateway status`` (U5 Step 7; BR4.1-BR4.4, NFR9.15, NFR3.24; T12).

The core runs with ``FakeTuyaTransport`` and the real admin socket; the CLI
runs in a worker thread (its client is blocking) against that socket. The
secret in ``last_error`` is generated per run. Ids are fake test values.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock
from core.test_admin_socket import running
from gateway.cli import default_context, main
from gateway.core import CorePaths, CoreRuntime
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.messages import Messages
from gateway.observability.errors import ErrorLog
from gateway.observability.health import HealthInputs, health_document
from gateway.observability.redaction import RedactionList
from gateway.observability.status import StatusBoard, registration_hint

REJECTED = {"cloud_connection": "connected", "registration": "rejected_registration_disabled"}


def offline_core(tmp_path: Path, redaction: RedactionList | None = None) -> CoreRuntime:
    redaction = redaction or RedactionList()
    return CoreRuntime(
        CorePaths(data_dir=tmp_path), {}, redaction=redaction, error_log=ErrorLog(redaction)
    )


def run_cli(arguments: list[str], run_dir: Path) -> tuple[int, str]:
    out = io.StringIO()

    def make(messages: Messages, redaction: RedactionList, environ: Any) -> CliContext:
        ctx = default_context(messages, redaction, environ)
        ctx.out = ctx.err = out
        return ctx

    code = main(arguments, environ={"GATEWAY_RUN_DIR": str(run_dir)}, make_context=make)
    return code, out.getvalue()


@pytest.mark.parametrize(
    ("registration", "hint"),
    [
        ("rejected_registration_disabled", "enable_registration"),
        ("rejected_device_removed", "device_removed"),
        ("registered", None),
        ("error", None),
    ],
)
def test_br4_2_board_keeps_the_hint_code_only_for_rejections(
    registration: str, hint: str | None
) -> None:
    board = StatusBoard()
    status = {"cloud_connection": "connected", "registration": registration}
    assert board.report_supla_status(status)
    assert board.supla.get("registration_hint") == hint
    assert registration_hint(registration) == hint
    assert registration_hint(None) is None


def test_nfr9_15_one_log_entry_per_registration_change(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    core = offline_core(tmp_path)
    with caplog.at_level(logging.DEBUG, logger="gateway.core"):
        core.report_supla_status(REJECTED)
        core.report_supla_status({**REJECTED, "last_error": "registration disabled"})
        core.report_supla_status({**REJECTED, "cloud_connection": "connecting"})
        core.report_supla_status(REJECTED)
        core.report_supla_status({"cloud_connection": "connected", "registration": "registered"})
    records = [r for r in caplog.records if r.getMessage().startswith("supla status")]
    assert [r.levelno for r in records] == [logging.WARNING, logging.INFO]
    assert "hint=enable_registration: enable device registration in SUPLA Cloud" in (
        records[0].getMessage()
    )
    assert "hint=" not in records[1].getMessage()
    assert "registration_hint" not in core.board.supla


async def test_t12_gateway_status_lang_pl_shows_the_instruction(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    async with running(tmp_path, clock) as setup:
        with caplog.at_level(logging.INFO, logger="gateway.core"):
            setup.core.report_supla_status(
                {"cloud_connection": "connected", "registration": "rejected_device_removed"}
            )
        code, text = await asyncio.to_thread(run_cli, ["status", "--lang", "pl"], setup.path.parent)
        assert code == 0
        assert "most procesu SUPLA: disconnected" in text
        assert "połączenie z SUPLA Cloud: connected" in text
        assert "rejestracja w SUPLA: rejected_device_removed" in text
        assert "co zrobić (device_removed): urządzenie usunięto w SUPLA Cloud" in text
        assert "living-room" in text
        code, text = await asyncio.to_thread(run_cli, ["status", "--json"], setup.path.parent)
        document = json.loads(text)
        assert document["supla"]["registration_hint"] == "device_removed"
        assert document["bridge_connected"] is False
        assert [device["device_id"] for device in document["devices"]] == ["living-room"]
        assert setup.local_key not in text and setup.device_id not in text
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len([m for m in warnings if "registration=rejected_device_removed" in m]) == 1


async def test_nfr3_24_last_error_secret_reaches_neither_the_status_nor_the_log(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "test-authkey-" + secrets.token_hex(8)
    async with running(tmp_path, clock) as setup:
        setup.core.register_redaction([secret])
        with caplog.at_level(logging.INFO, logger="gateway.core"):
            setup.core.report_supla_status({**REJECTED, "last_error": f"refused {secret}"})
        code, text = await asyncio.to_thread(run_cli, ["status"], setup.path.parent)
    assert code == 0
    assert "last SUPLA error: refused [REDACTED]" in text
    assert "what to do (enable_registration): enable device registration" in text
    assert secret not in text
    assert all(secret not in record.getMessage() for record in caplog.records)


def test_br4_3_rejected_registration_keeps_the_health_check_healthy(
    tmp_path: Path, clock: FakeClock
) -> None:
    core = offline_core(tmp_path)
    core.report_supla_status(REJECTED)
    inputs = HealthInputs(
        supla_process="running", bridge_connected=True, last_bridge_session=None, devices={}
    )
    started = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    document = health_document(inputs, clock, clock.monotonic(), started)
    assert document["healthy"] is True
    assert "registration" not in json.dumps(document)


def test_status_without_gateway_and_with_an_unknown_hint(tmp_path: Path) -> None:
    code, text = run_cli(["status", "--lang", "pl"], tmp_path / "missing")
    assert code == 2
    assert "bramka nie działa" in text

    class Client:
        def status(self) -> dict[str, Any]:
            return {
                "bridge_connected": True,
                "supla": {"registration": "pending", "registration_hint": "new_code"},
                "devices": [],
            }

    out = io.StringIO()
    ctx = CliContext(
        t=Messages("en"),
        environ={},
        redaction=RedactionList(),
        out=out,
        read_client=lambda _path: Client(),  # type: ignore[arg-type,return-value]
    )
    from gateway.diagnostics.commands import show_status

    assert show_status(ctx) == 0
    lines = out.getvalue().splitlines()
    assert lines[0] == "SUPLA process bridge: connected"
    assert "what to do (new_code): new_code" in lines
    assert lines[-1] == "no devices configured"
