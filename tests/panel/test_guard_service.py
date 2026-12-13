"""Connection guard, the parser exception of S8 and ``PanelService`` (plan Step 7; S8, S10).

The service runs on 127.0.0.1 and port 0 with the real core on the fake
transport. The header deadline is lowered to a fraction of a second so the
tests do not wait 15 s; the limit of 64 connections is the real one.
"""

from __future__ import annotations

import asyncio
import contextlib
import ssl
import warnings
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from core.conftest import wait_for

from gateway.core import CoreRuntime
from gateway.panel.guard import CONNECTION_LIMIT, ConnectionGuard
from gateway.panel.secrets import PasswordInput
from gateway.panel.service import PanelService
from gateway.panel.settings import PanelSettings
from panel.conftest import DEVICE_ID, PanelSetup, make_test_secret
from panel.test_tls import _write_pair

ServiceFactory = Callable[..., Awaitable[PanelService]]


@pytest.fixture
async def start_service(
    panel_setup: PanelSetup, panel_core: CoreRuntime
) -> AsyncIterator[ServiceFactory]:
    services: list[PanelService] = []

    async def start(
        password: str | None = None, header_timeout_s: float = 0.3, **settings: Any
    ) -> PanelService:
        service = PanelService(
            panel_core,
            PanelSettings(True, "127.0.0.1", 0, **settings),
            PasswordInput(password),
            redaction=panel_setup.redaction,
            clock=panel_setup.clock,
            data_dir=panel_setup.paths.data_dir,
        )
        service.guard = ConnectionGuard(header_timeout_s=header_timeout_s)
        services.append(service)
        await service.start()
        return service

    try:
        yield start
    finally:
        for service in services:
            await service.stop()


async def _connect(service: PanelService) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    assert service.port is not None
    return await asyncio.open_connection("127.0.0.1", service.port)


async def _closed(reader: asyncio.StreamReader, timeout: float = 2.0) -> bool:
    try:
        async with asyncio.timeout(timeout):
            while await reader.read(4096):
                pass
    except (ConnectionResetError, BrokenPipeError):
        return True
    except TimeoutError:
        return False
    return True


async def test_slow_headers_are_closed_after_the_deadline(start_service: ServiceFactory) -> None:
    service = await start_service()
    reader, writer = await _connect(service)
    writer.write(b"GET /api/v1/status HTTP/1.1\r\nHo")
    await writer.drain()
    assert await _closed(reader)
    writer.close()


async def test_deadline_applies_again_on_a_keep_alive_connection(
    start_service: ServiceFactory,
) -> None:
    service = await start_service()
    reader, writer = await _connect(service)
    writer.write(b"GET /api/v1/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    length = int(head.split(b"Content-Length: ")[1].split(b"\r\n")[0])
    await reader.readexactly(length)
    writer.write(b"GET /api/v1/sta")
    await writer.drain()
    assert await _closed(reader)
    writer.close()


async def test_connection_limit_counts_only_accepted_connections(
    start_service: ServiceFactory,
) -> None:
    service = await start_service(header_timeout_s=30.0)
    guard = service.guard
    held = [await _connect(service) for _ in range(CONNECTION_LIMIT)]
    await wait_for(lambda: guard.active == CONNECTION_LIMIT)
    rejected = [await _connect(service) for _ in range(200)]
    for reader, _ in rejected:
        assert await _closed(reader)
    assert guard.active == CONNECTION_LIMIT and guard.rejected == 200
    for _, writer in held + rejected:
        writer.close()
    await wait_for(lambda: guard.active == 0)
    again = [await _connect(service) for _ in range(CONNECTION_LIMIT)]
    await wait_for(lambda: guard.active == CONNECTION_LIMIT)
    extra_reader, extra_writer = await _connect(service)
    assert await _closed(extra_reader)
    assert guard.active == CONNECTION_LIMIT
    for _, writer in [*again, (extra_reader, extra_writer)]:
        writer.close()


async def test_sse_stream_outlives_the_header_deadline_and_ends_on_disconnect(
    start_service: ServiceFactory, panel_core: CoreRuntime
) -> None:
    service = await start_service(header_timeout_s=0.2)
    reader, writer = await _connect(service)
    writer.write(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    assert b"text/event-stream" in head
    await asyncio.sleep(0.6)
    assert panel_core.transports is not None
    panel_core.transports.fakes[DEVICE_ID].inject_external_change({"1": True})
    data = b""
    async with asyncio.timeout(3):
        while b"event: state_update" not in data:
            data += await reader.read(4096)
    assert service.context is not None
    assert len(service.context.streams) == 1
    writer.close()
    await wait_for(lambda: service.context is not None and len(service.context.streams) == 0)


async def test_parser_error_is_plain_400_without_panel_headers(
    start_service: ServiceFactory,
) -> None:
    service = await start_service()
    for request in (b"NOT A REQUEST\r\n\r\n", b"GET / HTTP/1.1\r\nBad\x01Header: x\r\n\r\n"):
        reader, writer = await _connect(service)
        writer.write(request)
        await writer.drain()
        answer = await reader.read(65536)
        head = answer.split(b"\r\n\r\n")[0].lower()
        assert answer.split(b"\r\n")[0].split(b" ")[1] == b"400"
        assert b"content-type: text/plain" in head
        assert b"set-cookie" not in head and b"access-control-allow" not in head
        assert b"content-security-policy" not in head
        assert await _closed(reader)
        writer.close()


async def test_https_service_and_a_tls_11_client_is_refused(
    start_service: ServiceFactory, tmp_path: Path
) -> None:
    cert, key = _write_pair(tmp_path)
    service = await start_service(tls_cert_file=cert, tls_key_file=key)
    assert service.context is not None and service.context.tls
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.check_hostname = False
    client.verify_mode = ssl.CERT_NONE
    assert service.port is not None
    reader, writer = await asyncio.open_connection("127.0.0.1", service.port, ssl=client)
    writer.write(b"GET /api/v1/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    await writer.drain()
    assert (await reader.readuntil(b"\r\n")).startswith(b"HTTP/1.1 200")
    writer.close()
    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    old.check_hostname = False
    old.verify_mode = ssl.CERT_NONE
    old.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
    with warnings.catch_warnings(), contextlib.suppress(ValueError, ssl.SSLError):
        warnings.simplefilter("ignore", DeprecationWarning)
        old.maximum_version = ssl.TLSVersion.TLSv1_1
    with pytest.raises((ssl.SSLError, ConnectionError)):
        await asyncio.open_connection("127.0.0.1", service.port, ssl=old)


async def test_service_reports_warnings_and_clears_them(
    start_service: ServiceFactory, panel_core: CoreRuntime
) -> None:
    short = make_test_secret()[:7]
    service = await start_service(password=short, public_origin="https://panel.lan/bad")
    problems = panel_core.status().problems
    assert "panel: password_short; public_origin_invalid GATEWAY_PANEL_PUBLIC_ORIGIN" in problems
    assert service.context is not None and service.context.warnings == ("password_short",)
    assert service.context.public_origins.origins == ()
    await service.stop()
    clean = await start_service(password=make_test_secret())
    assert not [p for p in panel_core.status().problems if p.startswith("panel:")]
    assert clean.context is not None and clean.context.tokens is not None


async def test_failed_start_cleans_up_and_raises(
    start_service: ServiceFactory, panel_setup: PanelSetup, panel_core: CoreRuntime
) -> None:
    first = await start_service()
    assert first.port is not None
    second = PanelService(
        panel_core,
        PanelSettings(True, "127.0.0.1", first.port),
        PasswordInput(None),
        redaction=panel_setup.redaction,
        clock=panel_setup.clock,
        data_dir=panel_setup.paths.data_dir,
    )
    with pytest.raises(OSError):
        await second.start()
    assert second.runner is None and second.executors is None


async def test_stop_closes_streams_and_captures(
    start_service: ServiceFactory,
) -> None:
    service = await start_service()
    reader, writer = await _connect(service)
    writer.write(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    await writer.drain()
    await reader.readuntil(b"\r\n\r\n")
    assert service.context is not None
    await wait_for(lambda: service.context is not None and len(service.context.streams) == 1)
    await service.stop(timeout_s=2.0)
    assert await _closed(reader)
    assert service.runner is None
    writer.close()
