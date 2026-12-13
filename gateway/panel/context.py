"""``PanelContext``: the parts of one running panel, shared by middleware and handlers.

``build_app`` stores it under ``CONTEXT`` in the aiohttp application. It
holds no password: only the verifier and ``pwv`` inside ``PanelAuth``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web

from gateway.clock import Clock
from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import PanelCore
from gateway.panel.auth import FailedLoginLog, LoginGate, PanelAuth, PanelMode
from gateway.panel.ratelimit import CommandRateLimiter
from gateway.panel.settings import PublicOrigins
from gateway.panel.tokens import CookiePolicy, TokenService

if TYPE_CHECKING:
    from gateway.panel.assets import AssetTable
    from gateway.panel.capture import PanelCaptureDriver
    from gateway.panel.events import StreamRegistry
    from gateway.panel.executors import PanelExecutors
    from gateway.panel.guard import ConnectionGuard

LOGIN_DELAY_S = 1.0


@dataclass
class PanelContext:
    core: PanelCore
    redaction: RedactionList
    clock: Clock
    auth: PanelAuth
    tokens: TokenService | None
    streams: StreamRegistry
    captures: PanelCaptureDriver
    assets: AssetTable
    executors: PanelExecutors
    diagnostics_dir: Path
    tls: bool = False
    public_origins: PublicOrigins = field(default_factory=PublicOrigins)
    warnings: tuple[str, ...] = ()
    guard: ConnectionGuard | None = None
    gate: LoginGate = field(default_factory=LoginGate)
    failed_logins: FailedLoginLog = field(default_factory=FailedLoginLog)
    limiter: CommandRateLimiter = field(default_factory=CommandRateLimiter)
    login_delay_s: float = LOGIN_DELAY_S

    @property
    def mode(self) -> PanelMode:
        return self.auth.mode

    @property
    def cookies(self) -> CookiePolicy:
        return CookiePolicy(self.tls)

    def wall(self) -> float:
        return self.clock.now().timestamp()


CONTEXT = web.AppKey("panel_context", PanelContext)
