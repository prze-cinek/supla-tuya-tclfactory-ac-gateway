"""Server-Sent Events: ``StreamRegistry``, ``SseStream``, ``FrameCache``, ``EventMapper`` (M3).

Every ``/events`` stream has its own C7 subscription (queue of 1000), so a
slow or stopped browser affects only its own stream (NFR2.11). C7 events
become C4 frames (``state_update``, ``command_result``, ``connection``,
``device_list``, ``raw_dps``; ``capture`` frames come from the capture
driver); the mapping and the redaction run once per event and variant
(``FrameCache``). A stream:

- sends ``retry: 3000`` first and ``: ping`` with a ``ping`` event after 15 s
  without a frame (the browser cannot see comments, BR5.2);
- ends at the ``exp`` of the token that opened it, at logout
  (``close_sid``), on a subscription overflow, when the connection is lost
  and when the panel stops (``close_all``); a frame that cannot be written
  in 30 s aborts the connection;
- at most 16 streams; the 17th gets 503 ``too_many_streams`` before
  anything is sent (BR2.5).

Time for the ping and the ``exp`` comes from the panel clock, so tests with
the manual clock decide when they pass.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import OrderedDict
from typing import Any

from aiohttp import web

from gateway.clock import Clock
from gateway.observability.redaction import RedactionList
from gateway.panel.adapter import ApiError, PanelCore, devices_dto
from gateway.panel.context import CONTEXT
from gateway.panel.guard import ConnectionGuard
from gateway.panel.tokens import Session
from gateway.state.model import (
    CommandResultEvent,
    ConnectionEvent,
    DeviceAddedEvent,
    DeviceRemovedEvent,
    DeviceUpdatedEvent,
    Event,
    RawDpsEvent,
    StateUpdateEvent,
    SubscriptionOverflowError,
)
from gateway.state.statesync import Subscription

LOG = logging.getLogger("gateway.panel")

STREAM_LIMIT = 16
PING_S = 15.0
WRITE_STALL_S = 30.0
RETRY_MS = 3000
FRAME_CACHE_SIZE = 256
PING = b": ping\nevent: ping\ndata: {}\n\n"
"""A comment for scripts and a ``ping`` event: EventSource never shows comments to
the page, so the browser needs the event to see a live, quiet stream (BR5.2)."""


def frame(name: str, data: Any, redaction: RedactionList) -> bytes:
    text = json.dumps(redaction.redact_obj(data), ensure_ascii=False, separators=(",", ":"))
    return f"event: {name}\ndata: {text}\n\n".encode()


class EventMapper:
    """C7 event -> ``(C4 event name, data)``; ``None`` for events the panel does not send."""

    def __init__(self, core: PanelCore) -> None:
        self.core = core

    def map(self, event: Event, raw_device: str | None) -> tuple[str, Any] | None:
        if isinstance(event, StateUpdateEvent):
            data = event.to_dict()
            data.pop("kind")
            return "state_update", data
        if isinstance(event, CommandResultEvent):
            data = event.to_dict()
            data.pop("kind")
            return "command_result", data
        if isinstance(event, ConnectionEvent):
            return "connection", {
                "device_id": event.device_id,
                "connection_state": event.connection_state.value,
                "retry_at": event.next_retry_at,
            }
        if isinstance(event, DeviceAddedEvent | DeviceRemovedEvent | DeviceUpdatedEvent):
            return "device_list", {"devices": devices_dto(self.core)}
        if isinstance(event, RawDpsEvent):
            if raw_device is None or event.device_id != raw_device:
                return None
            return "raw_dps", {
                "device_id": event.device_id,
                "changed": dict(event.changed),
                "at": event.at,
            }
        return None


class FrameCache:
    """The encoded frame of the last events, per variant (``plain`` or ``raw:<id>``)."""

    def __init__(
        self, mapper: EventMapper, redaction: RedactionList, size: int = FRAME_CACHE_SIZE
    ) -> None:
        self.mapper = mapper
        self.redaction = redaction
        self.size = size
        self._frames: OrderedDict[tuple[int, str], tuple[Event, bytes | None]] = OrderedDict()

    def frame(self, event: Event, raw_device: str | None) -> bytes | None:
        variant = "plain" if raw_device is None else f"raw:{raw_device}"
        key = (id(event), variant)
        cached = self._frames.get(key)
        if cached is not None and cached[0] is event:
            return cached[1]
        mapped = self.mapper.map(event, raw_device)
        encoded = None if mapped is None else frame(mapped[0], mapped[1], self.redaction)
        self._frames[key] = (event, encoded)
        while len(self._frames) > self.size:
            self._frames.popitem(last=False)
        return encoded


class SseStream:
    """One open ``/events`` response and its subscription."""

    def __init__(
        self,
        response: web.StreamResponse,
        subscription: Subscription,
        cache: FrameCache,
        clock: Clock,
        session: Session | None,
        raw_device: str | None,
        transport: asyncio.Transport | None = None,
    ) -> None:
        self.response = response
        self.subscription = subscription
        self.cache = cache
        self.clock = clock
        self.session = session
        self.raw_device = raw_device
        self.transport = transport
        self.closed = asyncio.Event()
        self.extra: asyncio.Queue[bytes] = asyncio.Queue()
        self.reason = "open"
        self._ping_at = clock.monotonic() + PING_S

    @property
    def sid(self) -> str | None:
        return self.session.sid if self.session is not None else None

    def close(self, reason: str) -> None:
        if not self.closed.is_set():
            self.reason = reason
            self.closed.set()
            self.subscription.close()

    def push(self, data: bytes) -> None:
        if not self.closed.is_set():
            self.extra.put_nowait(data)

    def _wait_s(self) -> float:
        wait = self._ping_at - self.clock.monotonic()
        if self.session is not None:
            wait = min(wait, self.session.expires_at - self.clock.now().timestamp())
        return max(0.0, wait)

    async def _write(self, data: bytes) -> None:
        try:
            async with asyncio.timeout(WRITE_STALL_S):
                await self.response.write(data)
            self._ping_at = self.clock.monotonic() + PING_S
        except TimeoutError:
            if self.transport is not None:
                self.transport.abort()
            self.close("write_stall")
            raise ConnectionResetError("stalled") from None

    def _expired(self) -> bool:
        return self.session is not None and self.session.expires_at <= self.clock.now().timestamp()

    async def run(self) -> None:
        await self._write(f"retry: {RETRY_MS}\n\n".encode())
        next_event: asyncio.Task[Event] | None = None
        extra: asyncio.Task[bytes] | None = None
        closed = asyncio.ensure_future(self.closed.wait())
        try:
            while not self.closed.is_set():
                if self._expired():
                    self.close("expired")
                    break
                if self.clock.monotonic() >= self._ping_at:
                    # Counted from the last write: events that this stream leaves out
                    # (raw values of other devices) must not put the ping off.
                    await self._write(PING)
                if next_event is None:
                    next_event = asyncio.ensure_future(anext(self.subscription))
                if extra is None:
                    extra = asyncio.ensure_future(self.extra.get())
                timer = asyncio.ensure_future(self.clock.sleep(self._wait_s()))
                done, _ = await asyncio.wait(
                    {next_event, extra, closed, timer}, return_when=asyncio.FIRST_COMPLETED
                )
                timer.cancel()
                if closed in done:
                    break
                if extra in done:
                    data, extra = extra.result(), None
                    await self._write(data)
                    continue
                if next_event in done:
                    finished, next_event = next_event, None
                    await self._send_event(finished)
        finally:
            pending: list[asyncio.Future[Any] | None] = [next_event, extra, closed]
            for waiting in pending:
                if waiting is None:
                    continue
                if not waiting.done():
                    waiting.cancel()
                elif not waiting.cancelled():
                    # A stream closed while its subscription ended: read the end so
                    # asyncio does not log "Task exception was never retrieved".
                    waiting.exception()
            self.subscription.close()

    async def _send_event(self, task: asyncio.Task[Event]) -> None:
        try:
            event = task.result()
        except SubscriptionOverflowError:
            self.close("overflow")
            return
        except StopAsyncIteration:
            self.close("closed")
            return
        data = self.cache.frame(event, self.raw_device)
        if data is not None:
            await self._write(data)


class StreamRegistry:
    """Open streams: the limit of 16 and the index by ``sid``."""

    def __init__(
        self,
        core: PanelCore,
        redaction: RedactionList,
        clock: Clock,
        limit: int = STREAM_LIMIT,
        guard: ConnectionGuard | None = None,
    ) -> None:
        self.core = core
        self.redaction = redaction
        self.clock = clock
        self.limit = limit
        self.guard = guard
        self.cache = FrameCache(EventMapper(core), redaction)
        self.streams: set[SseStream] = set()

    def __len__(self) -> int:
        return len(self.streams)

    async def serve(
        self, request: web.Request, session: Session | None, raw_device: str | None
    ) -> web.StreamResponse:
        if len(self.streams) >= self.limit:
            raise ApiError(503, "too_many_streams")
        if raw_device is not None and raw_device not in self.core.connection_states():
            raise ApiError(404, "not_found")
        response = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "X-Accel-Buffering": "no"}
        )
        subscription = self.core.subscribe(raw=raw_device is not None)
        transport = request.transport
        stream = SseStream(
            response, subscription, self.cache, self.clock, session, raw_device, transport
        )
        self.streams.add(stream)
        protocol = self.guard.protocol_of(transport) if self.guard is not None else None
        if protocol is not None:
            protocol.on_lost(lambda: stream.close("connection_lost"))
        try:
            await response.prepare(request)
            await stream.run()
        except (ConnectionResetError, ConnectionError):
            stream.close("connection_lost")
        finally:
            self.streams.discard(stream)
            subscription.close()
        with contextlib.suppress(ConnectionResetError, ConnectionError, RuntimeError):
            await response.write_eof()
        return response

    def close_sid(self, sid: str) -> int:
        closing = [stream for stream in self.streams if stream.sid == sid]
        for stream in closing:
            stream.close("logout")
        return len(closing)

    def close_all(self) -> None:
        for stream in list(self.streams):
            stream.close("shutdown")

    def broadcast(self, name: str, data: Any, *, password_only: bool = False) -> None:
        """A frame for every stream (the capture progress goes to streams with a session)."""
        encoded = frame(name, data, self.redaction)
        for stream in self.streams:
            if not password_only or stream.session is not None:
                stream.push(encoded)


async def events_handler(request: web.Request) -> web.StreamResponse:
    """``GET /events`` and ``GET /events?raw_device={id}`` (WF3, BR5, BR7.1)."""
    from gateway.panel.middleware import SESSION

    context = request.app[CONTEXT]
    raw_device = request.query.get("raw_device") if "raw_device" in request.query else None
    session = request.get(SESSION)
    return await context.streams.serve(request, session, raw_device)
