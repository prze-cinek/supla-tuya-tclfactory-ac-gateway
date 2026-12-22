"""Fixtures of the panel browser tests (``-m browser``, cicd-pipeline.md section 2.1).

The browser runs in ``PLAYWRIGHT_IMAGE`` (``make panel-browser`` starts
``playwright run-server`` there); the tests run on the host and connect to
it. A missing server is a test error, never a skip.

``panel_server`` starts the real panel (``build_app`` with the real static
files) on a real ``CoreRuntime`` with ``FakeTuyaTransport`` and the real
clock, on 127.0.0.1 and port 0. The browser container uses the host
network, so it opens the same address. Test secrets are generated
(``test-ac-*``); nothing comes from ``helpers/`` or a real device.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from core.conftest import wait_for
from panel.conftest import REPO_ROOT, PanelSetup, build_context, make_test_secret, write_jwt_key
from playwright.async_api import Browser, BrowserContext, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

from gateway.clock import SystemClock
from gateway.core import CorePaths, CoreRuntime
from gateway.history import JournalEvent
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.panel.assets import STATIC_DIR
from gateway.panel.context import PanelContext
from gateway.panel.routes import build_app
from gateway.state.model import ConnectionState

CONNECT_TIMEOUT_MS = 30_000
NO_SERVER = "start the browser server with make panel-browser"
AXE_PATH = Path(__file__).parent / "vendor" / "axe.min.js"
VENDORED = Path(__file__).parent / "vendor" / "VENDORED.json"
XSS_NAME = "<img src=x onerror=alert(1)>"


def _old_journal_entries(core: CoreRuntime) -> None:
    """A journal entry from half an hour ago for every device.

    The entries of the start are only seconds old. When the system clock
    steps back (WSL does it), they lie in the future, the window up to now
    does not hold them and the journal is empty.
    """
    assert core.history is not None
    half_hour_ago = int(core.clock.now().timestamp() * 1000) - 1_800_000
    for device_id in core.connection_states():
        core.history.add_event(
            JournalEvent(device_id, half_hour_ago, "connection", {"state": "online"})
        )


@pytest.fixture
async def browser(request: pytest.FixtureRequest) -> AsyncIterator[Browser]:
    endpoint = str(request.config.getoption("--browser-ws-endpoint"))
    if not endpoint:
        pytest.fail(f"no --browser-ws-endpoint: {NO_SERVER}")
    async with async_playwright() as playwright:
        try:
            connected = await playwright.chromium.connect(endpoint, timeout=CONNECT_TIMEOUT_MS)
        except PlaywrightError as error:
            reason = f"browser server at {endpoint} not reachable ({error.message})"
            pytest.fail(f"{reason}: {NO_SERVER}")
        try:
            yield connected
        finally:
            await connected.close()


def gateway_yaml(
    names: list[str], profile: str = "test-sim-ac", range_size: int | None = None
) -> str:
    """``gateway.yaml`` with simulated devices ``ac-1`` ... (env names per device)."""
    lines = [
        "gateway:",
        "  id: test-gateway",
        "  name: Test gateway",
        "  supla_server: ${SUPLA_SERVER}",
        *(["  channels:", f"    range_size: {range_size}"] if range_size else []),
        "  rate_limit:",
        "    min_interval_ms: 0",
        "devices:",
    ]
    for index, name in enumerate(names, start=1):
        lines += [
            f"  - id: ac-{index}",
            f"    name: {json.dumps(name)}",
            f"    profile: {profile}",
            "    connection:",
            f"      address: 192.0.2.{10 + index}",
            f"      device_id_env: TEST_AC{index}_DEVICE_ID",
            f"      local_key_env: TEST_AC{index}_LOCAL_KEY",
        ]
    return "\n".join(lines) + "\n"


@dataclass
class PanelServer:
    """One running panel for the browser and its parts."""

    url: str
    password: str
    core: CoreRuntime
    context: PanelContext


PanelServerFactory = Callable[..., Awaitable[PanelServer]]


@pytest.fixture
async def panel_server(tmp_path: Path) -> AsyncIterator[PanelServerFactory]:
    """``await panel_server(mode="open", names=[...])``: a started panel; closed at the end.

    ``profiles`` (id -> YAML) go to the volume; ``profile`` is the devices' profile.
    """
    started: list[tuple[TestServer, PanelContext, CoreRuntime]] = []

    async def start(
        mode: str = "open",
        names: list[str] | None = None,
        profile: str = "test-sim-ac",
        profiles: dict[str, str] | None = None,
        range_size: int | None = None,
    ) -> PanelServer:
        root = tmp_path / f"panel-{len(started)}"
        root.mkdir()
        devices = names if names is not None else ["Living room"]
        text = gateway_yaml(devices, profile, range_size)
        (root / "gateway.yaml").write_text(text, encoding="utf-8")
        data = root / "data"
        data.mkdir(mode=0o700)
        if profiles:
            (data / "profiles").mkdir(mode=0o700)
            for profile_id, text in profiles.items():
                (data / "profiles" / f"{profile_id}.yaml").write_text(text, encoding="utf-8")
        environ = {"GATEWAY_TRANSPORT": "fake", "GATEWAY_SECRET_STORE_PASSWORD": make_test_secret()}
        for index in range(1, len(devices) + 1):
            environ[f"TEST_AC{index}_DEVICE_ID"] = make_test_secret()
            environ[f"TEST_AC{index}_LOCAL_KEY"] = make_test_secret()
        paths = CorePaths(
            config=root / "gateway.yaml",
            data_dir=data,
            profiles_dir=REPO_ROOT / "profiles",
            secrets_dir=root / "run-secrets",
        )
        clock: Any = SystemClock()
        setup = PanelSetup(
            paths, environ, clock, make_test_secret(), write_jwt_key(data), RedactionList()
        )
        core = await CoreRuntime.open(
            paths, environ, redaction=setup.redaction, error_log=ErrorLog(setup.redaction)
        )
        core.start()
        await wait_for(
            lambda: all(
                state == ConnectionState.ONLINE.value for state in core.connection_states().values()
            ),
            timeout=10.0,
        )
        _old_journal_entries(core)
        context = build_context(setup, core, mode=mode, static_dir=STATIC_DIR)
        server = TestServer(build_app(context), host="127.0.0.1", port=0)
        await server.start_server()
        started.append((server, context, core))
        return PanelServer(str(server.make_url("/")), setup.panel_password, core, context)

    try:
        yield start
    finally:
        for server, context, core in reversed(started):
            context.streams.close_all()
            await context.captures.stop()
            await server.close()
            context.executors.shutdown()
            await core.close()


async def new_page(
    browser: Browser, *, width: int = 1280, theme: str = "dark", lang: str = "pl"
) -> tuple[BrowserContext, Page]:
    """A fresh browser context with the theme and language stored like the panel does."""
    context = await browser.new_context(
        viewport={"width": width, "height": 900}, locale="pl-PL" if lang == "pl" else "en-US"
    )
    await context.add_init_script(
        f"localStorage.setItem('gw.theme', {json.dumps(theme)});"
        f"localStorage.setItem('gw.lang', {json.dumps(lang)});"
    )
    page = await context.new_page()
    return context, page


async def wait_live(page: Page, timeout_ms: float = 15_000) -> None:
    await page.wait_for_function(
        "() => document.documentElement.dataset.stream === 'Live'", timeout=timeout_ms
    )


async def login(page: Page, server: PanelServer) -> None:
    await page.goto(server.url)
    await page.get_by_test_id("login-password").fill(server.password)
    await page.get_by_test_id("login-submit").click()
    await wait_live(page)


def axe_source() -> str:
    return AXE_PATH.read_text(encoding="utf-8")


async def run_axe(page: Page, source: str) -> list[dict[str, Any]]:
    """axe-core WCAG 2.1 A/AA on the whole page; the violations it reports."""
    if not await page.evaluate("typeof window.axe !== 'undefined'"):
        await page.evaluate(source)
    result: dict[str, Any] = await page.evaluate(
        """async () => {
          const report = await window.axe.run(document, {
            runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
            resultTypes: ['violations'],
          });
          return { passes: report.passes.length, violations: report.violations.map(v => ({
            id: v.id, impact: v.impact, nodes: v.nodes.map(n => n.target.join(' ')).slice(0, 5),
          })) };
        }"""
    )
    assert result["passes"] > 0, "axe checked no rule"
    violations: list[dict[str, Any]] = result["violations"]
    return violations
