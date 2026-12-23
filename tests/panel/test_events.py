"""``/events`` Server-Sent Events (plan Step 9; M3, BR5.1-BR5.5, BR2.5, BR7.1, NFR2.12).

Streams run against the real core on the fake transport; the ping and the
token ``exp`` follow the manual clock.
"""

from __future__ import annotations

import asyncio
import gc
import json
import time
from typing import Any

import pytest
from aiohttp import ClientResponse
from core.conftest import SLOW_CALLBACK_S, slow_steps, wait_for

from gateway.core import CoreRuntime
from gateway.observability.redaction import RedactionList
from gateway.panel.events import EventMapper, FrameCache, SseStream
from gateway.panel.tokens import TOKEN_LIFETIME_S
from gateway.state.model import (
    CommandResult,
    CommandResultEvent,
    CommandStatus,
    ConnectionEvent,
    ConnectionState,
    RawDpsEvent,
    SnapshotEvent,
)
from gateway.state.statesync import Subscription
from panel.conftest import DEVICE_ID, Harness, PanelFactory


class Frames:
    """Reads SSE frames from one response."""

    def __init__(self, response: ClientResponse) -> None:
        self.response = response

    async def next(self, timeout: float = 3.0) -> str:
        async with asyncio.timeout(timeout):
            data = await self.response.content.readuntil(b"\n\n")
        return data.decode()

    async def until(self, name: str, timeout: float = 3.0) -> dict[str, Any]:
        async with asyncio.timeout(timeout):
            while True:
                frame = await self.next(timeout)
                if frame.startswith(f"event: {name}\n"):
                    data: dict[str, Any] = json.loads(frame.split("data: ", 1)[1])
                    return data

    async def ended(self, timeout: float = 3.0) -> bool:
        try:
            async with asyncio.timeout(timeout):
                while await self.response.content.read(4096):
                    pass
        except TimeoutError:
            return False
        return True


async def _open(harness: Harness, query: str = "") -> Frames:
    response = await harness.client.get("/events" + query)
    assert response.status == 200, await response.text()
    assert response.headers["Content-Type"] == "text/event-stream"
    frames = Frames(response)
    assert await frames.next() == "retry: 3000\n\n"
    return frames


def _fake(core: CoreRuntime) -> Any:
    assert core.transports is not None
    return core.transports.fakes[DEVICE_ID]


async def test_stream_order_snapshot_then_events(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel(mode="open")
    frames = await _open(harness)
    devices = await (await harness.client.get("/api/v1/devices")).json()
    known = devices[0]["state_revision"]
    _fake(panel_core).inject_external_change({"1": True})
    update = await frames.until("state_update")
    assert update["device_id"] == DEVICE_ID and update["state"]["power"] is True
    assert update["state_revision"] > known
    assert update["source"] == "external" and update["last_change_at"]
    assert "kind" not in update


async def test_ping_after_fifteen_quiet_seconds(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    frames = await _open(harness)
    await asyncio.sleep(0.05)
    harness.setup.clock.advance(15.0)
    assert await frames.next() == ": ping\nevent: ping\ndata: {}\n\n"


async def test_overflow_closes_the_stream(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel(mode="open")
    frames = await _open(harness)
    await wait_for(lambda: len(harness.context.streams) == 1)
    [stream] = harness.context.streams.streams
    stream.subscription.capacity = 0
    _fake(panel_core).inject_external_change({"1": True})
    assert await frames.ended()
    await wait_for(lambda: len(harness.context.streams) == 0)
    assert stream.reason == "overflow"


async def test_seventeenth_stream_gets_503(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    streams = [await _open(harness) for _ in range(16)]
    refused = await harness.client.get("/events")
    assert (refused.status, (await refused.json())["code"]) == (503, "too_many_streams")
    streams[0].response.close()
    await wait_for(lambda: len(harness.context.streams) < 16, timeout=5)


async def test_logout_and_token_expiry_close_the_stream(make_panel: PanelFactory) -> None:
    harness = await make_panel()
    await harness.login()
    frames = await _open(harness)
    await wait_for(lambda: len(harness.context.streams) == 1)
    assert (await harness.post("/api/v1/auth/logout")).status == 204
    assert await frames.ended(timeout=1.0)
    await harness.login()
    second = await _open(harness)
    await wait_for(lambda: len(harness.context.streams) == 1)
    harness.setup.clock.advance(TOKEN_LIFETIME_S + 1)
    assert await second.ended()


async def test_raw_device_stream_adds_raw_dps(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    plain = await _open(harness)
    raw = await _open(harness, f"?raw_device={DEVICE_ID}")
    _fake(panel_core).inject_external_change({"3": 27})
    event = await raw.until("raw_dps")
    assert event["device_id"] == DEVICE_ID and event["changed"] == {"3": 27}
    update = await plain.until("state_update")
    assert update["device_id"] == DEVICE_ID
    missing = await harness.client.get("/events?raw_device=none")
    assert missing.status == 404


async def test_device_list_and_capture_frames(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    frames = await _open(harness)
    body = {
        "id": "bedroom",
        "name": "Bedroom",
        "address": "192.0.2.21",
        "profile_id": "test-sim-ac",
        "device_id": "test-ac-0a0a0a",
        "local_key": "test-ac-0b0b0b",
    }
    assert (await harness.post("/api/v1/devices", body)).status == 201
    listed = await frames.until("device_list")
    assert {item["id"] for item in listed["devices"]} == {DEVICE_ID, "bedroom"}
    started = await harness.post(f"/api/v1/diagnostics/{DEVICE_ID}/capture")
    capture_id = (await started.json())["capture_id"]
    await harness.post(f"/api/v1/diagnostics/capture/{capture_id}/step", {"action": "abort"})
    progress = await frames.until("capture")
    assert progress["capture_id"] == capture_id and progress["status"] == "aborted"


def test_mapper_and_frame_cache_run_once_per_event(panel_core: CoreRuntime) -> None:
    redaction = RedactionList(["test-ac-secret1"])
    cache = FrameCache(EventMapper(panel_core), redaction, size=2)
    result = CommandResult(
        "c-2", CommandStatus.SUPERSEDED, {"power": True}, "c-3", "test-ac-secret1"
    )
    event = CommandResultEvent(DEVICE_ID, result)
    frame = cache.frame(event, None)
    assert frame is not None and cache.frame(event, None) is frame
    data = json.loads(frame.decode().split("data: ", 1)[1])
    assert data["superseded_by"] == "c-3" and data["reason"] == "[REDACTED]"
    raw = RawDpsEvent(DEVICE_ID, {"9": 1}, {"9": 1}, "t")
    assert cache.frame(raw, None) is None and cache.frame(raw, "other") is None
    assert cache.frame(raw, DEVICE_ID) is not None
    assert cache.frame(SnapshotEvent(()), None) is None
    connection = ConnectionEvent(DEVICE_ID, ConnectionState.OFFLINE, None, None, "later")
    mapped = EventMapper(panel_core).map(connection, None)
    assert mapped == (
        "connection",
        {"device_id": DEVICE_ID, "connection_state": "offline", "retry_at": "later"},
    )


async def test_panel_calls_never_block_the_loop(
    make_panel: PanelFactory, panel_core: CoreRuntime, caplog: pytest.LogCaptureFixture
) -> None:
    async def scenario(attempt: int) -> None:
        harness = await make_panel()
        await harness.login()
        frames = await _open(harness)
        for _ in range(5):
            await harness.client.get("/api/v1/status")
            await harness.client.get("/api/v1/devices")
        await harness.post(f"/api/v1/devices/{DEVICE_ID}/commands", {"changes": {"power": True}})
        _fake(panel_core).inject_external_change({"3": 26 + attempt})
        await frames.until("state_update")
        logins = [harness.login() for _ in range(2)]
        await asyncio.gather(*logins)

    assert await slow_steps(scenario, caplog) == []


async def test_slow_steps_reports_only_what_blocks_every_time(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def always(_attempt: int) -> None:
        time.sleep(SLOW_CALLBACK_S + 0.02)

    async def once(attempt: int) -> None:
        if attempt == 0:
            time.sleep(SLOW_CALLBACK_S + 0.02)
        await asyncio.sleep(0)

    assert len(await slow_steps(always, caplog, attempts=3)) == 1
    assert await slow_steps(once, caplog, attempts=3) == []
    assert len(await slow_steps(once, caplog, attempts=1)) == 1


class _Sink:
    def __init__(self) -> None:
        self.written: list[bytes] = []

    async def write(self, data: bytes) -> None:
        self.written.append(data)


@pytest.mark.parametrize("pending", [False, True])
async def test_a_closed_stream_leaves_no_unretrieved_task(
    panel_core: CoreRuntime, pending: bool
) -> None:
    """Closing ends the subscription too: the finished read must not be logged as an error."""
    loop = asyncio.get_running_loop()
    reported: list[dict[str, Any]] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: reported.append(context))
    try:
        subscription = Subscription(8)
        sink = _Sink()
        stream = SseStream(
            sink,  # type: ignore[arg-type]
            subscription,
            FrameCache(EventMapper(panel_core), RedactionList()),
            panel_core.clock,
            None,
            None,
        )
        running = asyncio.create_task(stream.run())
        await asyncio.sleep(0)
        if pending:
            stream.push(b": extra\n\n")
        stream.close("logout")
        await asyncio.wait_for(running, 3.0)
        del running
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous)
    assert stream.reason == "logout"
    assert sink.written[0].startswith(b"retry:")
    assert [item.get("message") for item in reported] == []


async def test_left_out_events_do_not_put_the_ping_off(
    make_panel: PanelFactory, panel_core: CoreRuntime
) -> None:
    harness = await make_panel()
    await harness.login()
    frames = await _open(harness, f"?raw_device={DEVICE_ID}")
    await asyncio.sleep(0.05)
    [stream] = harness.context.streams.streams
    for _ in range(4):
        harness.setup.clock.advance(5.0)
        stream.subscription.offer(RawDpsEvent("test-ac-other", {"1": True}, {"1": True}, "t"))
        await asyncio.sleep(0.02)
    assert await frames.next() == ": ping\nevent: ping\ndata: {}\n\n"
