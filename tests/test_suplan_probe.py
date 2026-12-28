"""Tests for tools/suplan_probe.py: a SupLAN test device apart from the gateway."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tools import suplan_probe

SETTINGS = "SUPLA_EMAIL=test@example.invalid\nSUPLA_SERVER=192.0.2.1\nOTHER_KEY=made-up\n"


@pytest.fixture
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An .env file with made-up values, and no build and no container."""
    for name in ("SUPLA_EMAIL", "SUPLA_SERVER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(suplan_probe, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(suplan_probe, "build_command", lambda: [sys.executable, "-c", ""])
    env_file = tmp_path / "settings.env"
    env_file.write_text(SETTINGS, encoding="utf-8")
    return env_file


def test_only_the_lines_of_the_probe_reach_the_screen() -> None:
    line = "2026-03-01T10:20:30.123Z supla INFO probe odczyt: 21.50 °C, sprzed 2 s\n"
    assert suplan_probe.screen_text(line) == "10:20:30 UTC  odczyt: 21.50 °C, sprzed 2 s"
    library = "2026-03-01T10:20:30.123Z supla INFO supla-device GUID: [REDACTED]\n"
    assert suplan_probe.screen_text(library) is None


def test_the_command_has_no_secret_and_uses_the_host_network() -> None:
    command = suplan_probe.run_command("reader", 123, "server")
    text = " ".join(command)
    assert "--network host" in text
    assert "-e SUPLA_EMAIL -e SUPLA_SERVER" in text
    assert "PROBE_CHANNEL_ID=123" in text
    assert "PROBE_VIA=server" in text


def test_both_roles_have_their_own_identity_and_port() -> None:
    reader, source = (suplan_probe.run_command(role, None, "lan") for role in ("reader", "source"))
    for name in ("PROBE_DATA_DIR", "PROBE_UDP_PORT"):
        values = [next(p for p in c if p.startswith(name)) for c in (reader, source)]
        assert values[0] != values[1]


def test_a_run_shows_the_probe_and_logs_everything(
    environment: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    code = (
        "import os\n"
        "print('2026-03-01T10:20:30.123Z supla INFO supla-device library')\n"
        "print('2026-03-01T10:20:31.123Z supla INFO probe', os.environ['SUPLA_SERVER'])\n"
        "raise SystemExit(3)"
    )
    monkeypatch.setattr(suplan_probe, "run_command", lambda *_: [sys.executable, "-c", code])
    arguments = ["--role", "source", "--env-file", str(environment)]
    assert suplan_probe.main(arguments) == 3
    output = capfd.readouterr().out
    assert "10:20:31 UTC  192.0.2.1" in output
    assert "library" not in output
    directory = tmp_path / "build" / "suplan-probe" / "source"
    assert "library" in (directory / "probe.log").read_text(encoding="utf-8")
    assert directory.stat().st_mode & 0o777 == 0o700


def test_missing_settings_stop_before_the_build(
    environment: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--role", "reader", "--env-file", str(environment)]
    assert suplan_probe.main(arguments) == 2
    assert "CHANNEL=" in capsys.readouterr().err
    environment.write_text("SUPLA_EMAIL=test@example.invalid\n", encoding="utf-8")
    assert suplan_probe.main([*arguments, "--channel", "5"]) == 2
    error = capsys.readouterr().err
    assert "SUPLA_SERVER" in error
    assert "example.invalid" not in error
