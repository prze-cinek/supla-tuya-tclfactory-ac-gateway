"""Smoke test of the browser setup (plan Step 2): the browser in the container reaches
a server on 127.0.0.1 of the host and runs a script there.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import Browser

pytestmark = pytest.mark.browser

PAGE = (
    "<!doctype html><html lang='en'><head><title>panel smoke</title>"
    "<script type='module' src='/app.js'></script></head><body></body></html>"
)
SCRIPT = "document.body.dataset.ready = 'yes';"


async def _page(_: web.Request) -> web.Response:
    return web.Response(text=PAGE, content_type="text/html")


async def _script(_: web.Request) -> web.Response:
    return web.Response(text=SCRIPT, content_type="text/javascript")


@pytest.fixture
async def host_server() -> AsyncIterator[TestServer]:
    app = web.Application()
    app.router.add_get("/", _page)
    app.router.add_get("/app.js", _script)
    server = TestServer(app, host="127.0.0.1", port=0)
    await server.start_server()
    try:
        yield server
    finally:
        await server.close()


async def test_browser_loads_a_page_from_the_host(
    browser: Browser, host_server: TestServer
) -> None:
    page = await browser.new_page()
    try:
        response = await page.goto(str(host_server.make_url("/")))
        assert response is not None
        assert response.status == 200
        await page.wait_for_function("document.body.dataset.ready === 'yes'")
        assert await page.title() == "panel smoke"
    finally:
        await page.close()


async def test_missing_page_is_reported_as_404(browser: Browser, host_server: TestServer) -> None:
    page = await browser.new_page()
    try:
        response = await page.goto(str(host_server.make_url("/missing")))
        assert response is not None
        assert response.status == 404
    finally:
        await page.close()
