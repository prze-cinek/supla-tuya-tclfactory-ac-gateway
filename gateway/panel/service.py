"""``PanelService``: builds the panel, starts and stops it, reports its problems (L1, L5).

``start`` (``logical-components.md`` section 5, step 3): pools, public
origins, the JWT key, ``PanelAuth`` (password file, scrypt once), TLS, the
static files, the aiohttp runner and the guarded site; every blocking step
runs in ``panel-io``. At the end it reports the panel's warnings through
``report_problem("panel", ...)`` (E7) or clears them. A failure cleans up
what was started and is raised to the caller, which keeps the core running
(the wiring into ``gateway run`` is plan Step 12).

``stop`` closes the site, every SSE stream and every capture session (with
a last write), then the runner and the pools.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from aiohttp import web

from gateway.clock import Clock
from gateway.diagnostics.snapshots import DIAGNOSTICS_SUBDIR
from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import PanelCore
from gateway.panel.assets import STATIC_DIR, AssetTable
from gateway.panel.auth import PanelAuth, PanelMode
from gateway.panel.capture import PanelCaptureDriver
from gateway.panel.context import PanelContext
from gateway.panel.events import StreamRegistry
from gateway.panel.executors import PanelExecutors
from gateway.panel.guard import ConnectionGuard, GuardedTCPSite
from gateway.panel.ratelimit import CommandRateLimiter
from gateway.panel.routes import build_app
from gateway.panel.secrets import PasswordInput
from gateway.panel.settings import (
    BIND_ENV,
    PASSWORD_ENV,
    PUBLIC_ORIGIN_ENV,
    PanelSettings,
    PublicOrigins,
)
from gateway.panel.tls import TlsLoader
from gateway.panel.tokens import JwtKeyStore, RevocationList, TokenService
from gateway.registry.config import OPEN_PANEL_BIND

LOG = logging.getLogger("gateway.panel")
PANEL_SOURCE = "panel"
KEEPALIVE_S = 15.0
RUNNER_SHUTDOWN_S = 1.0
STOP_TIMEOUT_S = 2.0


def effective_bind(settings: PanelSettings, mode: PanelMode) -> str:
    """The address the panel listens on: loopback for an open panel on the default bind."""
    if mode is PanelMode.OPEN and settings.bind_is_default:
        return OPEN_PANEL_BIND
    return settings.bind


class PanelService:
    """One panel: ``start`` once, ``stop`` once."""

    def __init__(
        self,
        core: PanelCore,
        settings: PanelSettings,
        password: PasswordInput,
        *,
        redaction: RedactionList,
        clock: Clock,
        data_dir: Path,
        static_dir: Path = STATIC_DIR,
    ) -> None:
        self.core = core
        self.settings = settings
        self.password = password
        self.redaction = redaction
        self.clock = clock
        self.data_dir = data_dir
        self.static_dir = static_dir
        self.executors: PanelExecutors | None = None
        self.runner: web.AppRunner | None = None
        self.site: GuardedTCPSite | None = None
        self.context: PanelContext | None = None
        self.guard = ConnectionGuard()

    @property
    def port(self) -> int | None:
        return self.site.port if self.site is not None else None

    async def start(self) -> None:
        try:
            await self._start()
        except BaseException:
            await self._cleanup()
            raise

    async def _start(self) -> None:
        executors = PanelExecutors()
        self.executors = executors
        origins = PublicOrigins.parse(self.settings.public_origin)
        problems: list[str] = []
        if origins.invalid_index is not None:
            LOG.error(
                "public_origin_invalid var=%s index=%d", PUBLIC_ORIGIN_ENV, origins.invalid_index
            )
            problems.append(f"public_origin_invalid {PUBLIC_ORIGIN_ENV}")
        key = await executors.run_io(JwtKeyStore(self.data_dir / "panel").load, self.redaction)
        auth = await executors.run_io(
            PanelAuth.build, self.password, self.settings.password_file, key, self.redaction
        )
        auth.run_scrypt = executors.run_scrypt
        tls = await executors.run_io(TlsLoader.load, self.settings)
        assets = await executors.run_io(AssetTable.load, self.static_dir)
        context = self._context(auth, key, tls.enabled, origins, assets, executors)
        context.warnings = tuple(w for w in (*auth.warnings, tls.warning) if w)
        problems[:0] = [p for p in (auth.problem, tls.warning) if p]
        self.context = context
        self.runner = web.AppRunner(
            build_app(context),
            access_log=None,
            handle_signals=False,
            keepalive_timeout=KEEPALIVE_S,
            shutdown_timeout=RUNNER_SHUTDOWN_S,
        )
        await self.runner.setup()
        bind = effective_bind(self.settings, auth.mode)
        if bind != self.settings.bind:
            LOG.warning(
                "panel without password listens on %s only; set %s or %s to open it to the network",
                bind,
                PASSWORD_ENV,
                BIND_ENV,
            )
            context.warnings = (*context.warnings, "open_loopback_only")
        self.site = GuardedTCPSite(self.runner, bind, self.settings.port, self.guard, tls.context)
        await self.site.start()
        self.core.report_problem(PANEL_SOURCE, "; ".join(problems) if problems else None)
        LOG.info(
            "panel started mode=%s tls=%s public_origins=%d warnings=%s bind=%s port=%d",
            auth.mode.value,
            "on" if tls.enabled else "off",
            len(origins.origins),
            ",".join(context.warnings) or "-",
            bind,
            self.site.port,
        )

    def _context(
        self,
        auth: PanelAuth,
        key: bytes,
        tls: bool,
        origins: PublicOrigins,
        assets: AssetTable,
        executors: PanelExecutors,
    ) -> PanelContext:
        tokens = None
        if auth.mode is PanelMode.PROTECTED and auth.pwv is not None:
            tokens = TokenService(key, auth.pwv, self.clock, RevocationList())
        streams = StreamRegistry(self.core, self.redaction, self.clock, guard=self.guard)
        captures = PanelCaptureDriver(
            self.core,
            self.redaction,
            self.clock,
            self.data_dir / DIAGNOSTICS_SUBDIR,
            run_io=executors.run_io,
            publish=lambda data: streams.broadcast("capture", data, password_only=True),
        )
        return PanelContext(
            core=self.core,
            redaction=self.redaction,
            clock=self.clock,
            auth=auth,
            tokens=tokens,
            streams=streams,
            captures=captures,
            assets=assets,
            executors=executors,
            diagnostics_dir=self.data_dir / DIAGNOSTICS_SUBDIR,
            tls=tls,
            public_origins=origins,
            guard=self.guard,
            limiter=CommandRateLimiter(),
        )

    async def stop(self, timeout_s: float = STOP_TIMEOUT_S) -> None:
        try:
            async with asyncio.timeout(timeout_s):
                await self._stop_parts()
        except TimeoutError:
            LOG.warning("panel stop took longer than %.1f s", timeout_s)
        finally:
            await self._cleanup()

    async def _stop_parts(self) -> None:
        site, self.site = self.site, None
        if site is not None:
            await site.stop()
        context, self.context = self.context, None
        if context is not None:
            context.streams.close_all()
            await context.captures.stop()

    async def _cleanup(self) -> None:
        runner, self.runner = self.runner, None
        if runner is not None:
            try:
                await runner.cleanup()
            except Exception as error:
                LOG.warning("panel runner cleanup failed class=%s", type(error).__name__)
        executors, self.executors = self.executors, None
        if executors is not None:
            executors.shutdown()
