"""``tools/dev-takeover.sh api``: the NAS pauses the unit while the command runs."""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

import pytest
from core.conftest import settle

from gateway.core import CoreRuntime
from panel.conftest import DEVICE_ID, PanelFactory

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "dev-takeover.sh"
WRONG = "not-the-" + "password"  # a made-up value for the refused login
pytestmark = pytest.mark.skipif(shutil.which("curl") is None, reason="needs curl")


async def _run(*args: str, password: str, renew_s: str = "") -> tuple[int, str]:
    env = {**os.environ, "NAS_PANEL_PASSWORD": password}
    if renew_s:
        env["DEV_TAKEOVER_RENEW_S"] = renew_s
    process = await asyncio.create_subprocess_exec(
        "bash",
        str(SCRIPT),
        *args,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    return process.returncode or 0, output.decode()


async def test_the_unit_is_paused_while_the_command_runs_and_given_back(
    make_panel: PanelFactory, panel_core: CoreRuntime, tmp_path: Path
) -> None:
    harness = await make_panel()
    nas = str(harness.client.make_url("")).rstrip("/")
    seen = tmp_path / "seen"
    run = asyncio.create_task(
        _run(
            "api",
            "--nas",
            nas,
            "--device",
            DEVICE_ID,
            "--minutes",
            "5",
            "--",
            "bash",
            "-c",
            f"touch {seen}; sleep 1",
            password=harness.setup.panel_password,
        )
    )
    for _ in range(200):
        if seen.exists():
            break
        await asyncio.sleep(0.02)
    assert panel_core.connection_states()[DEVICE_ID] == "disabled"
    code, output = await run
    assert code == 0, output
    assert "paused on the NAS" in output and "connects to living-room again" in output
    await settle()
    assert panel_core.connection_states()[DEVICE_ID] != "disabled"
    assert harness.setup.panel_password not in output


async def test_bad_arguments_and_a_wrong_password(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    nas = str(harness.client.make_url("")).rstrip("/")
    code, output = await _run("api", "--nas", nas, password=WRONG)
    assert (code, "--device" in output) == (2, True)
    code, _ = await _run(
        "api", "--nas", nas, "--device", DEVICE_ID, "--minutes", "0", password=WRONG
    )
    assert code == 2
    code, _ = await _run("nothing", password=WRONG)
    assert code == 2
    code, output = await _run(
        "api", "--nas", nas, "--device", DEVICE_ID, "--", "true", password=WRONG
    )
    assert code != 0 and "unauthorized" in output
    assert panel_core.connection_states()[DEVICE_ID] != "disabled"


async def test_the_pause_and_the_token_are_renewed_while_the_command_runs(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    nas = str(harness.client.make_url("")).rstrip("/")
    code, output = await _run(
        "api",
        "--nas",
        nas,
        "--device",
        DEVICE_ID,
        "--",
        "sleep",
        "1.5",
        password=harness.setup.panel_password,
        renew_s="0.4",
    )
    assert code == 0, output
    assert "could not renew" not in output
    await settle()
    assert panel_core.connection_states()[DEVICE_ID] != "disabled"
