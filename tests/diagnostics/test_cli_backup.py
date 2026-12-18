"""``gateway backup create | list | verify | restore`` and the restore at the gateway start."""

from __future__ import annotations

import io
from collections.abc import Iterator
from pathlib import Path

import pytest

from gateway.backup import PENDING_DIR
from gateway.cli import build_parser, dispatch, main
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import CliError, DeviceError, UsageError
from gateway.diagnostics.messages import Messages
from gateway.observability.redaction import RedactionList

PASSWORD = "test-backup-pass"  # noqa: S105 - a test value


@pytest.fixture
def data(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    (root / "supla").mkdir(parents=True)
    (root / "supla" / "identity").write_text("guid=<guid>\n", encoding="utf-8")
    (root / "channels.json").write_text('{"format": 3}\n', encoding="utf-8")
    return root


def _ctx(data: Path, answers: list[str | None] | None = None, lang: str = "en") -> CliContext:
    replies: Iterator[str | None] = iter(answers if answers is not None else [PASSWORD, PASSWORD])
    return CliContext(
        t=Messages(lang),
        environ={"GATEWAY_DATA_DIR": str(data)},
        redaction=RedactionList(),
        out=io.StringIO(),
        err=io.StringIO(),
        ask_secret=lambda prompt: next(replies, None),
    )


def _run(ctx: CliContext, *argv: str) -> int:
    return dispatch(build_parser().parse_args(["backup", *argv]), ctx)


def _out(ctx: CliContext) -> str:
    assert isinstance(ctx.out, io.StringIO)
    return ctx.out.getvalue()


def test_create_list_verify_and_restore(data: Path) -> None:
    ctx = _ctx(data)
    assert _run(ctx, "create") == 0
    printed = _out(ctx)
    assert "backup written" in printed and PASSWORD not in printed
    assert "secret store" in printed  # no store in this backup: said so
    [made] = list((data / "backups").iterdir())

    listing = _ctx(data)
    assert _run(listing, "list") == 0
    assert made.name in _out(listing)

    password_file = data.parent / "password.txt"
    password_file.write_text(PASSWORD + "\n", encoding="utf-8")
    checked = _ctx(data, answers=[])
    assert _run(checked, "verify", "--file", str(made), "--password-file", str(password_file)) == 0
    assert "every file matches" in _out(checked)

    (data / "channels.json").write_text("{}", encoding="utf-8")
    restoring = _ctx(data, answers=[PASSWORD], lang="pl")
    assert _run(restoring, "restore", "--file", str(made), "--confirm") == 0
    assert "docker compose restart" in _out(restoring)
    assert (data / PENDING_DIR / "data" / "channels.json").exists()
    assert (data / "channels.json").read_text(encoding="utf-8") == "{}"  # only at the start


def test_create_with_options_and_an_own_output(data: Path) -> None:
    (data / "diagnostics").mkdir()
    (data / "diagnostics" / "capture-dev-1.json").write_text("{}", encoding="utf-8")
    target = data.parent / "elsewhere.gwbk"
    ctx = _ctx(data)
    assert _run(ctx, "create", "--diagnostics", "--output", str(target)) == 0
    assert target.exists() and not (data / "backups").exists()
    assert "diagnostics" in _out(ctx)


@pytest.mark.parametrize(
    ("answers", "key"),
    [
        ([None], "backup_password_needed"),
        ([PASSWORD, "another-password"], "backup_password_mismatch"),
        (["short", "short"], "backup_password_length"),
    ],
)
def test_bad_passwords_write_nothing(data: Path, answers: list[str | None], key: str) -> None:
    with pytest.raises(UsageError) as error:
        _run(_ctx(data, answers), "create")
    assert error.value.key == key
    assert not (data / "backups").exists()


def test_restore_needs_confirm_the_right_password_and_a_readable_file(data: Path) -> None:
    _run(_ctx(data), "create")
    [made] = list((data / "backups").iterdir())
    with pytest.raises(UsageError, match="backup_restore_confirm"):
        _run(_ctx(data), "restore", "--file", str(made))
    with pytest.raises(DeviceError) as wrong:
        _run(_ctx(data, ["another-password"]), "restore", "--file", str(made), "--confirm")
    assert wrong.value.key == "backup_wrong_password"
    assert not (data / PENDING_DIR).exists()
    with pytest.raises(UsageError, match="backup_password_file"):
        _run(_ctx(data), "verify", "--file", str(made), "--password-file", str(data / "none"))
    with pytest.raises(CliError, match="unknown_command"):
        _run(_ctx(data))


def test_main_renders_backup_errors_in_polish(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    password_file = data.parent / "password.txt"
    password_file.write_text(PASSWORD, encoding="utf-8")
    missing = data / "none.gwbk"
    argv = ["backup", "verify", "--file", str(missing), "--password-file", str(password_file)]
    code = main([*argv, "--lang", "pl"], environ={"GATEWAY_DATA_DIR": str(data)})
    assert code == 1
    assert "nie można odczytać kopii" in capsys.readouterr().err
