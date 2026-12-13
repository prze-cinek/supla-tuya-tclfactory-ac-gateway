"""``ConnectionGuard``, ``GuardedProtocol`` and ``GuardedTCPSite`` (S10).

aiohttp has no deadline for complete request headers and no limit of open
connections, so every connection goes through ``GuardedProtocol``, a thin
``asyncio.Protocol`` around aiohttp's ``RequestHandler`` (created by
``runner.server``, the public low-level ``web.Server``):

- at most ``limit`` (64) accepted connections; one more is aborted at once
  and never counted, with a WARNING at most once per 60 s;
- a 15 s deadline from the connection (and again after every request) to
  the next complete request headers; ``deadline_middleware`` disarms it while
  a request runs, so a long SSE stream is never cut. When the deadline
  passes while a response is still flowing out (the write buffer shrinks),
  it is extended; 30 s without progress or an empty buffer aborts;
- ``on_lost`` callbacks (an SSE stream) run as soon as the connection is lost.

``GuardedTCPSite`` is a ``web.BaseSite``, so ``runner.cleanup()`` stops it
like a ``TCPSite``.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
import time
from collections.abc import Callable
from typing import cast

from aiohttp import web

LOG = logging.getLogger("gateway.panel")

CONNECTION_LIMIT = 64
HEADER_TIMEOUT_S = 15.0
STALL_LIMIT_S = 30.0
REJECT_LOG_INTERVAL_S = 60.0
HANDSHAKE_TIMEOUT_S = 15.0
BACKLOG = 128


class ConnectionGuard:
    """Shared state of the guarded connections of one site."""

    def __init__(
        self,
        limit: int = CONNECTION_LIMIT,
        header_timeout_s: float = HEADER_TIMEOUT_S,
        stall_limit_s: float = STALL_LIMIT_S,
    ) -> None:
        self.limit = limit
        self.header_timeout_s = header_timeout_s
        self.stall_limit_s = stall_limit_s
        self.active = 0
        self.rejected = 0
        self.by_transport: dict[int, GuardedProtocol] = {}
        self._last_warning: float | None = None
        self._unlogged = 0

    def protocol_of(self, transport: asyncio.BaseTransport | None) -> GuardedProtocol | None:
        return None if transport is None else self.by_transport.get(id(transport))

    def reject(self) -> None:
        self.rejected += 1
        self._unlogged += 1
        now = time.monotonic()
        if self._last_warning is None or now - self._last_warning >= REJECT_LOG_INTERVAL_S:
            LOG.warning(
                "panel connection rejected over the limit limit=%d rejected=%d",
                self.limit,
                self._unlogged,
            )
            self._last_warning = now
            self._unlogged = 0


class GuardedProtocol(asyncio.Protocol):
    """Delegates to aiohttp's ``RequestHandler``; counts, limits and times connections."""

    def __init__(self, guard: ConnectionGuard, factory: Callable[[], asyncio.Protocol]) -> None:
        self.guard = guard
        self.factory = factory
        self.inner: asyncio.Protocol | None = None
        self.transport: asyncio.Transport | None = None
        self.accepted = False
        self._timer: asyncio.TimerHandle | None = None
        self._stalled_since: float | None = None
        self._last_size = 0
        self._on_lost: list[Callable[[], None]] = []

    # --- asyncio.Protocol -----------------------------------------------------------

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.Transport, transport)
        if self.guard.active >= self.guard.limit:
            self.guard.reject()
            self.transport.abort()
            return
        self.accepted = True
        self.guard.active += 1
        self.guard.by_transport[id(transport)] = self
        self.inner = self.factory()
        self.arm()
        self.inner.connection_made(transport)

    def data_received(self, data: bytes) -> None:
        if self.inner is not None:
            self.inner.data_received(data)

    def eof_received(self) -> bool | None:
        return self.inner.eof_received() if self.inner is not None else None

    def pause_writing(self) -> None:
        if self.inner is not None:
            self.inner.pause_writing()

    def resume_writing(self) -> None:
        if self.inner is not None:
            self.inner.resume_writing()

    def connection_lost(self, exc: Exception | None) -> None:
        if not self.accepted:
            return
        self.accepted = False
        self.guard.active -= 1
        if self.transport is not None:
            self.guard.by_transport.pop(id(self.transport), None)
        self.disarm()
        if self.inner is not None:
            self.inner.connection_lost(exc)
        callbacks, self._on_lost = self._on_lost, []
        for callback in callbacks:
            callback()

    # --- deadline --------------------------------------------------------------------

    def arm(self) -> None:
        self.disarm()
        self._stalled_since = None
        self._last_size = 0
        loop = asyncio.get_running_loop()
        self._timer = loop.call_later(self.guard.header_timeout_s, self._expire)

    def disarm(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def on_lost(self, callback: Callable[[], None]) -> None:
        self._on_lost.append(callback)

    def _expire(self) -> None:
        self._timer = None
        transport = self.transport
        if transport is None or transport.is_closing():
            return
        size = transport.get_write_buffer_size()
        now = time.monotonic()
        if size > 0:
            if self._stalled_since is None or size < self._last_size:
                self._stalled_since = now
            self._last_size = size
            if now - self._stalled_since < self.guard.stall_limit_s:
                loop = asyncio.get_running_loop()
                self._timer = loop.call_later(self.guard.header_timeout_s, self._expire)
                return
        transport.abort()


class GuardedTCPSite(web.BaseSite):
    """A TCP site whose connections go through ``GuardedProtocol``."""

    def __init__(
        self,
        runner: web.BaseRunner,
        host: str,
        port: int,
        guard: ConnectionGuard,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        super().__init__(runner, ssl_context=ssl_context, backlog=BACKLOG)
        self._host = host
        self._port = port
        self._guard = guard
        self._bound_port: int | None = None

    @property
    def port(self) -> int:
        return self._bound_port if self._bound_port is not None else self._port

    @property
    def name(self) -> str:
        scheme = "https" if self._ssl_context else "http"
        return f"{scheme}://{self._host}:{self.port}"

    async def start(self) -> None:
        await super().start()
        loop = asyncio.get_running_loop()
        server = self._runner.server
        if server is None:  # pragma: no cover - BaseSite checks it in __init__
            raise RuntimeError("runner is not set up")
        guard = self._guard

        def factory() -> GuardedProtocol:
            return GuardedProtocol(guard, server)

        self._server = await loop.create_server(
            factory,
            self._host,
            self._port,
            ssl=self._ssl_context,
            ssl_handshake_timeout=HANDSHAKE_TIMEOUT_S if self._ssl_context else None,
            backlog=self._backlog,
            reuse_address=True,
        )
        sockets = self._server.sockets
        self._bound_port = sockets[0].getsockname()[1] if sockets else self._port
