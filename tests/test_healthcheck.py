"""``gateway health`` stays light: Docker starts it every 5 s (gateway/healthcheck.py)."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gateway import entry

RUN = (
    "import sys; from gateway.entry import main; sys.argv = ['gateway', 'health']; code = main(); "
)


def write_health(run_dir: Path, age_s: float = 0.0) -> None:
    checked = datetime.now(UTC) - timedelta(seconds=age_s)
    document = {
        "supla_process": "running",
        "bridge_gap_s": 0.0,
        "started_at": (checked - timedelta(hours=1)).isoformat(),
        "checked_at": checked.isoformat(),
    }
    (run_dir / "health.json").write_text(json.dumps(document), encoding="utf-8")


def test_health_loads_no_other_part_of_the_gateway(tmp_path: Path) -> None:
    write_health(tmp_path)
    show = "print(sorted(sys.modules), file=sys.stderr); raise SystemExit(code)"
    done = subprocess.run(
        [sys.executable, "-c", RUN + show],
        env={"GATEWAY_RUN_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["healthy"] is True
    loaded = {name.strip("' ") for name in done.stderr.strip("[]\n").split(",")}
    ours = {name for name in loaded if name.startswith("gateway")}
    assert ours == {"gateway", "gateway.entry", "gateway.healthcheck"}
    assert not loaded & {"asyncio", "aiohttp", "tinytuya", "importlib.metadata", "logging"}


@pytest.mark.parametrize(("age_s", "code"), [(0.0, 0), (120.0, 1)])
def test_health_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    age_s: float,
    code: int,
) -> None:
    write_health(tmp_path, age_s)
    monkeypatch.setenv("GATEWAY_RUN_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["gateway", "health"])
    assert entry.main() == code
    assert json.loads(capsys.readouterr().out)["healthy"] is (code == 0)


def test_other_commands_go_to_the_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["gateway"])
    assert entry.main() == 0
    assert "health" in capsys.readouterr().out
