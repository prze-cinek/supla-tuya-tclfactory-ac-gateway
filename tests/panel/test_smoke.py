"""Smoke test of the panel test fixtures (plan Step 2): the core on the fake transport,
generated test secrets and an aiohttp server on 127.0.0.1.
"""

from __future__ import annotations

import stat

from aiohttp import web
from aiohttp.test_utils import TestClient
from core.conftest import wait_for

from gateway.core import CoreRuntime
from gateway.state.model import ConnectionState
from panel.conftest import CORE_KEY, DEVICE_ID, JWT_KEY_BYTES, PanelSetup


async def test_core_runs_the_simulated_device(panel_core: CoreRuntime) -> None:
    await wait_for(
        lambda: panel_core.connection_states().get(DEVICE_ID) == ConnectionState.ONLINE.value
    )
    assert [view.device_id for view in panel_core.snapshot()] == [DEVICE_ID]


async def test_app_holds_the_core_and_answers_404_without_routes(
    panel_client: TestClient[web.Request, web.Application], panel_core: CoreRuntime
) -> None:
    assert panel_client.app is not None
    assert panel_client.app[CORE_KEY] is panel_core
    assert panel_client.server.host == "127.0.0.1"
    response = await panel_client.get("/api/v1/status")
    assert response.status == 404


def test_generated_secrets_are_short_test_values(panel_setup: PanelSetup) -> None:
    values = [
        panel_setup.panel_password,
        panel_setup.environ["TEST_LIVING_DEVICE_ID"],
        panel_setup.environ["TEST_LIVING_LOCAL_KEY"],
    ]
    assert all(value.startswith("test-ac-") and len(value) < 16 for value in values)
    assert len(set(values)) == len(values)


def test_jwt_key_is_private(panel_setup: PanelSetup) -> None:
    key = panel_setup.jwt_key_path
    assert len(key.read_bytes()) == JWT_KEY_BYTES
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(key.parent.stat().st_mode) == 0o700
