"""Tests for the diagnostic CLI commands (plan Step 7; T6, T7, T12, NFR3.17).

The device commands run through the real C5 client against ``FakeGateway``
on a Unix socket in ``tmp_path``. No device, real gateway or real id is used.
"""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import pytest
from core.conftest import FakeClock

from diagnostics.conftest import (
    DEVICE,
    DEVICE_HASH,
    FakeAdmin,
    FakeGateway,
    Session,
    make_context,
)
from gateway import cli
from gateway.diagnostics import commands
from gateway.diagnostics.capture import CaptureOptions, run_capture
from gateway.diagnostics.client import ReadOnlyAdminClient
from gateway.diagnostics.errors import RemoteError


def run(session: Session, environ: dict[str, str], *argv: str, **overrides: Any) -> int:
    return cli.main(list(argv), environ=environ, make_context=session.factory(**overrides))


def saved_files(environ: dict[str, str], kind: str) -> list[Path]:
    return sorted((Path(environ["GATEWAY_DATA_DIR"]) / "diagnostics").glob(f"{kind}-*.json"))


# --- T6, T12: no gateway, languages ------------------------------------------------------


def test_device_command_without_gateway_exits_2(session: Session, environ: dict[str, str]) -> None:
    assert run(session, environ, "list-devices") == 2
    assert "gateway is not running; start it with docker compose up" in session.err.getvalue()


def test_polish_messages_with_flag_and_environment(
    session: Session, environ: dict[str, str]
) -> None:
    assert run(session, environ, "inspect", "--device", DEVICE, "--lang", "pl") == 2
    assert "bramka nie działa" in session.err.getvalue()
    polish = Session()
    assert (
        run(
            polish,
            environ | {"GATEWAY_CLI_LANG": "pl"},
            "--lang",
            "en",
            "monitor",
            "--device",
            DEVICE,
        )
        == 2
    )
    assert "gateway is not running" in polish.err.getvalue()


def test_unknown_command_is_a_usage_error(session: Session, environ: dict[str, str]) -> None:
    with pytest.raises(SystemExit) as caught:
        run(session, environ, "no-such-command")
    assert caught.value.code == 2


# --- read-only commands through the socket -------------------------------------------------


def test_list_devices_and_inspect_save_an_anonymous_snapshot(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    assert run(session, environ, "list-devices") == 0
    assert DEVICE_HASH in session.out.getvalue()
    assert run(session, environ, "list-devices", "--json") == 0
    assert "192.0.2.10" not in session.out.getvalue()
    assert run(session, environ, "inspect", "--device", DEVICE, "--lang", "pl") == 0
    [path] = saved_files(environ, "snapshot")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    document = json.loads(path.read_text())
    assert document["device"] == DEVICE_HASH
    assert document["dps"]["4"] == "cold"
    assert set(document) >= {"kind", "taken_at", "protocol_version", "device_info"}
    assert "zapisano" in session.out.getvalue()
    assert "raw_write" not in gateway.kinds()


def test_test_read_shows_chosen_dps(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    assert run(session, environ, "test-read", "--device", DEVICE, "--dp", "2") == 0
    printed = session.out.getvalue()
    assert '"2": 230' in printed and '"4"' not in printed
    assert run(session, environ, "test-read", "--device", "other") == 1
    assert "unknown_device" in session.err.getvalue()


def test_monitor_discover_and_reset(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    gateway.events = [{"kind": "raw_dps", "device_id": DEVICE, "changed": {"101": 8}, "at": "t"}]
    gateway.discovered = [
        {"address": "192.0.2.30", "protocol_version": "3.3", "device_id_hash": "dev-11"}
    ]
    assert run(session, environ, "monitor", "--device", DEVICE, "--duration", "0.3") == 0
    assert '{"changed": {"101": 8}, "at": "t"}' in session.out.getvalue()
    assert run(session, environ, "discover", "--timeout", "1") == 0
    assert "192.0.2.30" in session.out.getvalue()
    assert run(session, environ, "discover", "--timeout", "1", "--json") == 0
    assert run(session, environ, "discover", "--timeout", "61") == 2
    assert saved_files(environ, "*") == []
    assert run(session, environ, "reset-device", "--device", DEVICE) == 0
    assert "raw_write" not in gateway.kinds()


def test_read_only_commands_never_write(tmp_path: Path, session: Session) -> None:
    """NFR3.17: inspect, monitor, capture, test-read, discover, list-devices, reset-device."""
    admin = FakeAdmin(FakeClock())
    ctx = make_context(tmp_path, admin, session)
    commands.list_devices(ctx)
    commands.inspect(ctx, DEVICE)
    commands.read_device(ctx, DEVICE)
    commands.monitor(ctx, DEVICE, duration_s=5)
    commands.discover(ctx, 1)
    commands.reset_device(ctx, DEVICE)
    session.answers = ["q"]
    run_capture(ctx, CaptureOptions(DEVICE, ("power",), 5, 5))
    assert "raw_write" not in admin.calls
    assert "writable_client" not in admin.calls
    assert not hasattr(ReadOnlyAdminClient, "raw_write")


def test_compare_snapshots(tmp_path: Path, session: Session, environ: dict[str, str]) -> None:
    first = tmp_path / "a.json"
    second = tmp_path / "b.json"
    first.write_text(json.dumps({"device": "dev-1", "dps": {"1": True, "2": 230, "9": 1}}))
    second.write_text(json.dumps({"device": "dev-1", "dps": {"1": False, "2": 230, "7": "x"}}))
    assert run(session, environ, "compare-snapshots", str(first), str(second)) == 0
    table = session.out.getvalue()
    assert "added" in table and "removed" in table and "changed" in table
    assert run(session, environ, "compare-snapshots", str(first), str(first)) == 0
    assert "no DP changed" in session.out.getvalue()
    assert run(session, environ, "compare-snapshots", str(first), str(second), "--json") == 0
    assert '"before": true' in session.out.getvalue()
    broken = tmp_path / "c.json"
    broken.write_text("[1, 2]")
    assert run(session, environ, "compare-snapshots", str(first), str(broken)) == 1
    assert "is not a snapshot file" in session.err.getvalue()


# --- T7: test-write ------------------------------------------------------------------------------


def write_args(*extra: str) -> list[str]:
    return ["test-write", "--device", DEVICE, "--dp", "1", "--value", "false", *extra]


def test_test_write_without_confirmation_sends_nothing(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    session.answers = ["wrong-device"]
    assert run(session, environ, *write_args()) == 3
    assert run(session, environ, *write_args()) == 3  # no input at all (no terminal)
    assert "raw_write" not in gateway.kinds()
    assert "read_dps" not in gateway.kinds()
    assert "write not confirmed" in session.err.getvalue()


def test_test_write_confirmed_writes_diffs_and_restores(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    session.answers = [""]  # Restore previous value? [Y/n] -> default yes
    assert run(session, environ, *write_args("--confirm")) == 0
    writes = [r for r in gateway.requests if r["type"] == "raw_write"]
    assert [(w["dp"], w["value"], w["confirmed"]) for w in writes] == [
        ("1", False, True),
        ("1", True, True),
    ]
    [path] = saved_files(environ, "testwrite")
    record = json.loads(path.read_text())
    assert record["outcome"] == "written"
    assert record["restore"] == "restored"
    assert record["diff"]["changed"] == {"1": {"before": True, "after": False}}
    assert "Restore previous value? [Y/n]" in session.prompts[-1]


def test_test_write_typed_confirmation_and_keep(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    session.answers = [DEVICE]
    assert run(session, environ, *write_args("--keep")) == 0
    assert gateway.kinds().count("raw_write") == 1
    assert json.loads(saved_files(environ, "testwrite")[0].read_text())["restore"] == "kept"
    session.answers = ["n"]
    gateway.dps["1"] = True
    assert run(session, environ, *write_args("--confirm")) == 0
    assert gateway.kinds().count("raw_write") == 2


def test_test_write_refused_by_gateway(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    gateway.write_error = "device_busy"
    assert run(session, environ, *write_args("--confirm")) == 1
    record = json.loads(saved_files(environ, "testwrite")[0].read_text())
    assert (record["outcome"], record["restore"]) == ("write_failed", None)
    gateway.write_error = "not_confirmed"
    assert run(session, environ, *write_args("--confirm")) == 3


def test_test_write_not_needed_and_restore_failed(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    gateway.apply_writes = 0  # the device ignores the write
    assert run(session, environ, *write_args("--confirm")) == 0
    assert "nothing to restore" in session.out.getvalue()
    gateway.apply_writes = 1  # the first write works, the restore does not
    session.answers = ["y"]
    assert run(session, environ, *write_args("--confirm")) == 1
    outcomes = {json.loads(p.read_text())["restore"] for p in saved_files(environ, "testwrite")}
    assert outcomes == {"not_needed", "restore_failed"}


RESTORE_COMMAND = "gateway test-write --device salon --dp 1 --value true --confirm --keep"


@pytest.mark.parametrize("code", ["device_busy", "device_offline", "gateway_timeout"])
def test_test_write_restore_write_refused_saves_restore_command(
    gateway: FakeGateway, session: Session, environ: dict[str, str], code: str
) -> None:
    gateway.errors_after_write = {"raw_write": code}  # the test write works, the restore not
    session.answers = ["y"]
    assert run(session, environ, *write_args("--confirm")) == 1
    assert gateway.kinds().count("raw_write") == 2
    [path] = saved_files(environ, "testwrite")
    record = json.loads(path.read_text())
    assert (record["outcome"], record["restore"]) == ("written", "restore_failed")
    assert record["error"] == code
    assert record["restore_command"] == RESTORE_COMMAND
    out = session.out.getvalue()
    assert f"restore failed ({code}); DP 1 may keep the test value" in out
    assert f"restore with: {RESTORE_COMMAND}" in out


def test_test_write_read_after_write_fails_saves_restore_command_in_polish(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    gateway.errors_after_write = {"read_dps": "device_offline"}
    assert run(session, environ, *write_args("--confirm", "--lang", "pl")) == 1
    assert gateway.kinds().count("raw_write") == 1  # nothing is written blindly
    record = json.loads(saved_files(environ, "testwrite")[0].read_text())
    assert (record["outcome"], record["restore"]) == ("written", "restore_failed")
    assert record["error"] == "device_offline"
    assert record["restore_command"] == RESTORE_COMMAND
    out = session.out.getvalue()
    assert "przywracanie nieudane (device_offline); DP 1 może mieć wartość testową" in out
    assert f"przywróć poleceniem: {RESTORE_COMMAND}" in out


def test_test_write_validation_errors_write_nothing(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    assert (
        run(
            session,
            environ,
            "test-write",
            "--device",
            DEVICE,
            "--dp",
            "77",
            "--value",
            "1",
            "--confirm",
        )
        == 1
    )
    assert "unknown DP 77" in session.err.getvalue()
    assert (
        run(
            session,
            environ,
            "test-write",
            "--device",
            DEVICE,
            "--dp",
            "4",
            "--value",
            "3",
            "--confirm",
        )
        == 1
    )
    assert "type string" in session.err.getvalue()
    assert "raw_write" not in gateway.kinds()


def test_test_write_ctrl_c_saves_and_prints_restore_command(
    gateway: FakeGateway, session: Session, environ: dict[str, str]
) -> None:
    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    session.sleep = interrupt
    assert run(session, environ, *write_args("--confirm")) == 1
    record = json.loads(saved_files(environ, "testwrite")[0].read_text())
    assert record["outcome"] == "interrupted"
    command = "gateway test-write --device salon --dp 1 --value true --confirm --keep"
    assert record["restore_command"] == command
    assert command in session.out.getvalue()


def test_client_maps_gateway_errors(gateway: FakeGateway) -> None:
    client = ReadOnlyAdminClient(gateway.path, timeout_s=2)
    client.ping()
    with pytest.raises(RemoteError) as caught:
        client.read_dps("other")
    assert caught.value.code == "unknown_device"
    assert caught.value.exit_code == 1
