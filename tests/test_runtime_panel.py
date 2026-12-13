"""The panel inside ``gateway run`` (plan Step 12; L1-L10, NFR1.1-NFR1.3, NFR8.1, NFR8.2).

- The panel starts last and answers on its port; the password is gone from
  ``os.environ`` and the environment copy, and the process is made undumpable.
- A start failure (``EADDRINUSE``, ``EADDRNOTAVAIL``, the 10 s deadline)
  is logged and reported in ``problems``; the core, the bridge and the SUPLA
  process keep running and the container stays healthy.
- On SIGTERM the panel stops first, in at most 2 s; a failing stop never
  stops the shutdown. ``GATEWAY_PANEL_ENABLED=false`` keeps the panel off.
- The health check has no panel field.
"""

from __future__ import annotations

import asyncio
import dataclasses
import io
import logging
import os
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from test_runtime import paths_for, restore_gateway_logger, stand_in, wait_until

from gateway.core import CoreRuntime
from gateway.panel.service import PanelService
from gateway.panel.settings import PASSWORD_ENV, PanelSettings
from gateway.runtime import Gateway, start_failure_kind

__all__ = ["restore_gateway_logger"]  # the autouse fixture of test_runtime applies here too

TEST_NET_ADDRESS = "192.0.2.1"  # RFC 5737: never an address of this host


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


@pytest.fixture
def panel_password(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A generated panel password, also in ``os.environ`` like in the container."""
    value = "test-ac-" + os.urandom(3).hex()
    monkeypatch.setenv(PASSWORD_ENV, value)
    yield value


def environ_for(
    port: int, *, bind: str = "127.0.0.1", password: str | None = None
) -> dict[str, str]:
    values = {
        "GATEWAY_TRANSPORT": "fake",
        "GATEWAY_PANEL_ENABLED": "true",
        "GATEWAY_PANEL_BIND": bind,
        "GATEWAY_PANEL_PORT": str(port),
        "PATH": os.environ.get("PATH", ""),
    }
    if password is not None:
        values[PASSWORD_ENV] = password
    return values


async def started(gateway: Gateway) -> asyncio.Task[int]:
    task = asyncio.create_task(gateway.run())
    await wait_until(lambda: gateway.health_document()["healthy"], timeout=10.0)
    return task


def problems(gateway: Gateway) -> list[str]:
    assert gateway.core is not None
    return list(gateway.core.status().problems)


async def stop(gateway: Gateway, task: asyncio.Task[int]) -> int:
    gateway.request_stop()
    return await asyncio.wait_for(task, 15)


async def test_panel_starts_last_answers_and_takes_the_password(
    tmp_path: Path, panel_password: str
) -> None:
    port = free_port()
    output = io.StringIO()
    calls: list[str] = []

    def undumpable(log: logging.Logger) -> bool:
        calls.append(log.name)
        return True

    gateway = Gateway(
        paths_for(tmp_path, stand_in("bridge")),
        environ_for(port, password=panel_password),
        output,
        undumpable=undumpable,
    )
    task = await started(gateway)
    try:
        await wait_until(lambda: gateway.panel is not None, timeout=10.0)
        assert calls == ["gateway.panel"]
        assert PASSWORD_ENV not in os.environ
        assert PASSWORD_ENV not in gateway.environ
        assert gateway.panel_password.value is None
        async with aiohttp.ClientSession() as client:
            async with client.get(f"http://127.0.0.1:{port}/api/v1/status") as answer:
                assert answer.status == 401
            async with client.get(f"http://127.0.0.1:{port}/") as answer:
                assert answer.status == 200
                assert "Content-Security-Policy" in answer.headers
        document = gateway.health_document()
        assert document["healthy"] is True
        assert not any("panel" in key for key in document)
        assert problems(gateway) == []
    finally:
        assert await stop(gateway, task) == 0
    log = output.getvalue()
    assert log.index("gateway started") < log.index("panel started mode=protected")
    assert panel_password not in log


async def test_panel_stops_first_and_within_two_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[tuple[str, float]] = []
    panel_stop = PanelService.stop
    core_close = CoreRuntime.close

    async def stop_panel(self: PanelService, timeout_s: float = 2.0) -> None:
        began = time.monotonic()
        await panel_stop(self, timeout_s)
        order.append(("panel", time.monotonic() - began))
        assert timeout_s <= 2.0

    async def close_core(self: CoreRuntime) -> None:
        order.append(("core", 0.0))
        await core_close(self)

    monkeypatch.setattr(PanelService, "stop", stop_panel)
    monkeypatch.setattr(CoreRuntime, "close", close_core)
    gateway = Gateway(
        paths_for(tmp_path, stand_in("bridge")), environ_for(free_port()), io.StringIO()
    )
    task = await started(gateway)
    await wait_until(lambda: gateway.panel is not None, timeout=10.0)
    assert await stop(gateway, task) == 0
    assert [name for name, _ in order] == ["panel", "core"]
    assert order[0][1] <= 2.0
    assert gateway.panel is None


async def test_busy_port_keeps_the_core_and_supla_running(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        output = io.StringIO()
        gateway = Gateway(paths_for(tmp_path, stand_in("bridge")), environ_for(port), output)
        task = await started(gateway)
        try:
            await wait_until(lambda: "panel: start_failed kind=EADDRINUSE" in problems(gateway))
            assert gateway.panel is None
            assert gateway.supervisor is not None and gateway.supervisor.running
            assert gateway.health_document()["healthy"] is True
            assert gateway.core is not None
            assert gateway.core.connection_states()["living-room"] in {"online", "connecting"}
        finally:
            assert await stop(gateway, task) == 0
    assert "panel start_failed class=OSError kind=EADDRINUSE" in output.getvalue()


async def test_address_not_on_this_host_is_reported(tmp_path: Path) -> None:
    gateway = Gateway(
        paths_for(tmp_path, stand_in("bridge")),
        environ_for(free_port(), bind=TEST_NET_ADDRESS),
        io.StringIO(),
    )
    task = await started(gateway)
    try:
        await wait_until(lambda: any("start_failed" in item for item in problems(gateway)))
        assert "panel: start_failed kind=EADDRNOTAVAIL" in problems(gateway), problems(gateway)
        assert gateway.health_document()["healthy"] is True
    finally:
        assert await stop(gateway, task) == 0


async def test_start_deadline_gives_kind_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from_config = PanelSettings.from_config

    def short(config: Any, environ: Any) -> PanelSettings:
        return dataclasses.replace(from_config(config, environ), start_timeout_s=0.2)

    async def hang(self: PanelService) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr(PanelSettings, "from_config", staticmethod(short))
    monkeypatch.setattr(PanelService, "start", hang)
    output = io.StringIO()
    gateway = Gateway(paths_for(tmp_path, stand_in("bridge")), environ_for(free_port()), output)
    task = await started(gateway)
    try:
        await wait_until(lambda: "panel: start_failed kind=timeout" in problems(gateway))
        assert gateway.panel is None
    finally:
        assert await stop(gateway, task) == 0
    assert "panel start_failed kind=timeout" in output.getvalue()


async def test_disabled_panel_does_not_listen(tmp_path: Path, panel_password: str) -> None:
    port = free_port()
    environ = environ_for(port, password=panel_password)
    environ["GATEWAY_PANEL_ENABLED"] = "false"
    output = io.StringIO()
    gateway = Gateway(paths_for(tmp_path, stand_in("bridge")), environ, output)
    task = await started(gateway)
    try:
        assert gateway.panel is None
        assert gateway.panel_password.value is None
        assert PASSWORD_ENV not in os.environ
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            assert probe.connect_ex(("127.0.0.1", port)) != 0
        assert problems(gateway) == []
    finally:
        assert await stop(gateway, task) == 0
    assert "panel disabled" in output.getvalue()


async def test_failing_panel_stop_does_not_stop_the_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(self: PanelService, timeout_s: float = 2.0) -> None:
        raise RuntimeError("stop failed")

    monkeypatch.setattr(PanelService, "stop", broken)
    output = io.StringIO()
    paths = paths_for(tmp_path, stand_in("bridge"))
    gateway = Gateway(paths, environ_for(free_port()), output)
    task = await started(gateway)
    await wait_until(lambda: gateway.panel is not None, timeout=10.0)
    assert await stop(gateway, task) == 0
    assert "panel stop failed class=RuntimeError" in output.getvalue()
    assert "gateway stopped" in output.getvalue()
    assert not paths.admin_socket.exists()


def test_start_failure_kind_names_errno_or_class() -> None:
    assert start_failure_kind(OSError(98, "in use")) == "EADDRINUSE"
    assert start_failure_kind(OSError(99999, "odd")) == "99999"
    assert start_failure_kind(OSError("no errno")) == "OSError"
    assert (
        start_failure_kind(OSError("could not bind on any address out of [...]")) == "EADDRNOTAVAIL"
    )
    assert start_failure_kind(PermissionError(13, "denied")) == "EACCES"
    assert start_failure_kind(ValueError("x")) == "ValueError"
