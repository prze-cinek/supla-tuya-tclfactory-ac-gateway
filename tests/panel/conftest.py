"""Fixtures of the panel tests (plan Step 2; NFR4.1-NFR4.3, unit-test-instructions.md).

- ``panel_setup``: ``gateway.yaml`` with one simulated device, a data
  directory in ``tmp_path``, and generated test secrets: the panel password,
  the secret store password and the fake device values (``test-ac-*``,
  shorter than 16 characters) and a 32-byte JWT key in
  ``<data>/panel/jwt.key`` (0600 in a 0700 directory). Nothing comes from
  ``helpers/`` or from a real device.
- ``panel_core``: a started ``CoreRuntime`` on ``FakeTuyaTransport``
  (``GATEWAY_TRANSPORT=fake``) with the manual clock of the core tests.
- ``panel_app`` and ``panel_client``: an aiohttp application that holds the
  core under ``CORE_KEY``, served by ``aiohttp.test_utils`` on 127.0.0.1 and
  port 0. The panel routes join it in plan Step 8 (``build_app``).
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from aiohttp import ClientResponse, web
from aiohttp.test_utils import TestClient, TestServer
from core.conftest import FakeClock, settle, wait_for

from gateway.core import CorePaths, CoreRuntime
from gateway.observability.errors import ErrorLog
from gateway.observability.redaction import RedactionList
from gateway.panel import auth as auth_module
from gateway.panel.assets import AssetTable
from gateway.panel.auth import PanelAuth
from gateway.panel.capture import PanelCaptureDriver
from gateway.panel.context import PanelContext
from gateway.panel.events import StreamRegistry
from gateway.panel.executors import PanelExecutors
from gateway.panel.routes import build_app
from gateway.panel.secrets import PasswordInput
from gateway.panel.settings import PublicOrigins
from gateway.panel.tokens import RevocationList, TokenService
from gateway.state.model import ConnectionState

REPO_ROOT = Path(__file__).resolve().parents[2]
JWT_KEY_BYTES = 32
CORE_KEY = web.AppKey("core", CoreRuntime)
DEVICE_ID = "living-room"
GATEWAY_YAML = """\
gateway:
  id: test-gateway
  name: Test gateway
  supla_server: ${SUPLA_SERVER}
  rate_limit:
    min_interval_ms: 0
devices:
  - id: living-room
    name: Living room
    profile: test-sim-ac
    connection:
      address: 192.0.2.10
      device_id_env: TEST_LIVING_DEVICE_ID
      local_key_env: TEST_LIVING_LOCAL_KEY
"""


def make_test_secret() -> str:
    """A generated test value: ``test-ac-`` and 6 hex digits (14 characters)."""
    return "test-ac-" + secrets.token_hex(3)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@dataclass
class PanelSetup:
    paths: CorePaths
    environ: dict[str, str]
    clock: FakeClock
    panel_password: str
    jwt_key_path: Path
    redaction: RedactionList

    async def open_core(self) -> CoreRuntime:
        core = await CoreRuntime.open(
            self.paths,
            self.environ,
            redaction=self.redaction,
            error_log=ErrorLog(self.redaction),
            clock=self.clock,
        )
        core.start()
        await settle()
        return core


def write_jwt_key(data_dir: Path) -> Path:
    """A random 32-byte HS256 key in ``<data>/panel/jwt.key`` (0600, directory 0700)."""
    panel_dir = data_dir / "panel"
    panel_dir.mkdir(mode=0o700)
    key_path = panel_dir / "jwt.key"
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(secrets.token_bytes(JWT_KEY_BYTES))
    return key_path


@pytest.fixture
def panel_setup(tmp_path: Path, clock: FakeClock) -> PanelSetup:
    config = tmp_path / "gateway.yaml"
    config.write_text(GATEWAY_YAML, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    environ = {
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_SECRET_STORE_PASSWORD": make_test_secret(),
        "TEST_LIVING_DEVICE_ID": make_test_secret(),
        "TEST_LIVING_LOCAL_KEY": make_test_secret(),
    }
    paths = CorePaths(
        config=config,
        data_dir=data,
        profiles_dir=REPO_ROOT / "profiles",
        secrets_dir=tmp_path / "run-secrets",
    )
    return PanelSetup(
        paths, environ, clock, make_test_secret(), write_jwt_key(data), RedactionList()
    )


@pytest.fixture
async def panel_core(panel_setup: PanelSetup) -> AsyncIterator[CoreRuntime]:
    core = await panel_setup.open_core()
    try:
        yield core
    finally:
        await core.close()


@pytest.fixture
def panel_app(panel_core: CoreRuntime) -> web.Application:
    app = web.Application()
    app[CORE_KEY] = panel_core
    return app


@pytest.fixture
async def panel_client(
    panel_app: web.Application,
) -> AsyncIterator[TestClient[web.Request, web.Application]]:
    client = TestClient(TestServer(panel_app, host="127.0.0.1", port=0))
    await client.start_server()
    try:
        yield client
    finally:
        await client.close()


# --- the panel itself (plan Steps 7 and 9) ------------------------------------------------

Client = TestClient[web.Request, web.Application]


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cheap scrypt cost in the panel tests; ``test_scrypt_parameters`` checks the real one."""
    monkeypatch.setattr(auth_module, "SCRYPT_N", 2**4)


@dataclass
class Harness:
    """One running panel application on ``aiohttp.test_utils`` and its parts."""

    setup: PanelSetup
    core: Any
    context: PanelContext
    client: Client

    @property
    def origin(self) -> str:
        return f"http://{self.client.host}:{self.client.port}"

    def csrf(self, **extra: str) -> dict[str, str]:
        return {"X-Requested-With": "gateway-panel", "Origin": self.origin, **extra}

    async def post(self, path: str, body: Any = None, **headers: str) -> ClientResponse:
        return await self.client.post(path, json=body, headers=self.csrf(**headers))

    async def delete(self, path: str, **headers: str) -> ClientResponse:
        return await self.client.delete(path, headers=self.csrf(**headers))

    async def login(self, password: str | None = None) -> dict[str, Any]:
        response = await self.post(
            "/api/v1/auth/login", {"password": password or self.setup.panel_password}
        )
        assert response.status == 200, await response.text()
        body: dict[str, Any] = await response.json()
        return body


PanelFactory = Callable[..., Awaitable[Harness]]


def build_context(
    setup: PanelSetup,
    core: Any,
    *,
    mode: str = "protected",
    password: str | None = None,
    password_file: str | None = None,
    tls: bool = False,
    public_origin: str | None = None,
    static_dir: Path | None = None,
    stream_limit: int = 16,
) -> PanelContext:
    """A ``PanelContext`` like ``PanelService`` builds, without the site."""
    key = setup.jwt_key_path.read_bytes()
    value: str | None = password if password is not None else setup.panel_password
    if mode == "open":
        value = None
    if mode == "misconfigured":
        value, password_file = None, str(setup.paths.data_dir / "missing-password")
    auth = PanelAuth.build(PasswordInput(value), password_file, key, setup.redaction)
    tokens = None
    if auth.pwv is not None:
        tokens = TokenService(key, auth.pwv, setup.clock, RevocationList())
    streams = StreamRegistry(core, setup.redaction, setup.clock, limit=stream_limit)
    diagnostics = setup.paths.data_dir / "diagnostics"
    captures = PanelCaptureDriver(
        core,
        setup.redaction,
        setup.clock,
        diagnostics,
        publish=lambda data: streams.broadcast("capture", data, password_only=True),
    )
    return PanelContext(
        core=core,
        redaction=setup.redaction,
        clock=setup.clock,
        auth=auth,
        tokens=tokens,
        streams=streams,
        captures=captures,
        assets=AssetTable.load(static_dir) if static_dir else AssetTable(),
        executors=PanelExecutors(),
        diagnostics_dir=diagnostics,
        tls=tls,
        public_origins=PublicOrigins.parse(public_origin),
        warnings=auth.warnings,
        login_delay_s=0.0,
    )


@pytest.fixture
async def make_panel(
    panel_setup: PanelSetup, panel_core: CoreRuntime
) -> AsyncIterator[PanelFactory]:
    """``await make_panel(mode=..., core=...)``: a started panel app; closed at the end."""
    clients: list[tuple[Client, PanelContext]] = []

    async def make(core: Any = None, **options: Any) -> Harness:
        target = panel_core if core is None else core
        context = build_context(panel_setup, target, **options)
        client = TestClient(TestServer(build_app(context), host="127.0.0.1", port=0))
        await client.start_server()
        clients.append((client, context))
        return Harness(panel_setup, target, context, client)

    await wait_for(
        lambda: panel_core.connection_states().get(DEVICE_ID) == ConnectionState.ONLINE.value
    )
    try:
        yield make
    finally:
        for client, context in clients:
            context.streams.close_all()
            await context.captures.stop()
            await client.close()
            context.executors.shutdown()


@pytest.fixture
async def panel(make_panel: PanelFactory) -> Harness:
    """A ``protected`` panel on the real core."""
    return await make_panel()


class ScriptedCore:
    """The real core, with chosen C7 methods replaced by a failure or a value."""

    def __init__(self, core: CoreRuntime) -> None:
        self._core = core
        self.failures: dict[str, BaseException] = {}
        self.values: dict[str, Any] = {}
        self.calls: list[str] = []

    @property
    def library(self) -> Any:
        return self._core.library

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._core, name)
        if not callable(target):
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            if name in self.failures:
                failure = self.failures[name]
                if asyncio.iscoroutinefunction(target):
                    return _raise_async(failure)
                raise failure
            if name in self.values:
                value = self.values[name]
                if asyncio.iscoroutinefunction(target):
                    return _value_async(value)
                return value
            return target(*args, **kwargs)

        return call


async def _raise_async(error: BaseException) -> Any:
    raise error


async def _value_async(value: Any) -> Any:
    return value
