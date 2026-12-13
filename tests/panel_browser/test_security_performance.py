"""CSP, XSS, page weight and time to data (plan Step 11; NFR3.11, NFR3.14,
NFR2.5, NFR2.6, NFR2.7, BR3.1).

- A device named ``<img src=x onerror=alert(1)>`` is shown as text on S1-S7,
  no CSP violation is reported and no dialog opens.
- First load of S2: at most 250 KiB of static files without compression,
  100 KiB sent with gzip, 150 KiB of JS, 40 requests, nothing from other
  origins; a reload sends at most 10 KiB of static files (304).
- Time from navigation to the ``Live`` stream with 8 devices and the CPU
  slowed down 4x: p95 of 10 runs at most 1.5 s.
"""

from __future__ import annotations

import math
import time
from typing import Any
from urllib.parse import urlsplit

import pytest
from playwright.async_api import Browser, Response, expect

from panel_browser.conftest import (
    XSS_NAME,
    PanelServerFactory,
    axe_source,
    login,
    new_page,
    run_axe,
    wait_live,
)

pytestmark = pytest.mark.browser

KIB = 1024
RAW_LIMIT = 250 * KIB
GZIP_LIMIT = 100 * KIB
JS_LIMIT = 150 * KIB
REQUEST_LIMIT = 40
RELOAD_LIMIT = 10 * KIB
LIVE_P95_MS = 1500.0
CSP_PROBE = """
window.__cspViolations = [];
document.addEventListener('securitypolicyviolation', (event) => {
  window.__cspViolations.push(event.violatedDirective + ' ' + event.blockedURI);
});
"""


async def test_xss_name_is_text_and_csp_is_never_violated(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected", names=[XSS_NAME, "Bedroom"])
    context, page = await new_page(browser)
    await context.add_init_script(CSP_PROBE)
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: dialogs.append(dialog.message))
    try:
        response = await page.goto(server.url)
        assert response is not None
        assert response.headers["content-security-policy"].startswith("default-src 'self'")
        await login(page, server)
        title = page.get_by_test_id("device-tile").first.locator("h2")
        await expect(title).to_have_text(XSS_NAME)
        for route in (
            "#/device/ac-1",
            "#/status",
            "#/diagnostics",
            "#/diagnostics/ac-1/capture",
            "#/devices",
        ):
            await page.goto(server.url + route)
            await expect(page.locator("h1").first).to_be_visible()
            await expect(page.get_by_text(XSS_NAME).first).to_be_attached(timeout=10_000)
        assert await page.locator('img[src="x"]').count() == 0
        assert await page.evaluate("() => window.__cspViolations") == []
        assert dialogs == []
    finally:
        await context.close()


async def test_axe_finds_a_planted_violation(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    """The audit is not empty: an input without a label is reported."""
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await page.goto(server.url)
        await expect(page.get_by_test_id("login-password")).to_be_visible()
        await page.evaluate(
            "() => { const i = document.createElement('input'); i.type = 'text';"
            " document.querySelector('main').append(i); }"
        )
        violations = await run_axe(page, axe_source())
        assert "label" in {item["id"] for item in violations}
    finally:
        await context.close()


def _same_origin(url: str, origin: str) -> bool:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" == origin


async def test_first_load_weight_requests_and_reload(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="open")
    origin = server.url.rstrip("/")
    context, page = await new_page(browser)
    responses: list[Response] = []
    requested: list[str] = []
    page.on("request", lambda request: requested.append(request.url))
    page.on("response", responses.append)
    try:
        await page.goto(server.url)
        await wait_live(page)
        await page.wait_for_load_state("networkidle")
        static = [
            r
            for r in responses
            if _same_origin(r.url, origin)
            and not urlsplit(r.url).path.startswith(("/api/", "/events"))
        ]
        raw = 0
        sent = 0
        js = 0
        for response in static:
            sizes = await response.request.sizes()
            sent += int(sizes["responseBodySize"])
            if response.status != 200:
                continue
            body = await response.body()
            raw += len(body)
            if urlsplit(response.url).path.endswith(".js"):
                js += len(body)
        foreign = [url for url in requested if not _same_origin(url, origin)]
        report = f"raw={raw} gzip={sent} js={js} requests={len(requested)} static={len(static)}"
        print(f"page weight {report}")
        assert foreign == []
        assert raw <= RAW_LIMIT, report
        assert sent <= GZIP_LIMIT, report
        assert js <= JS_LIMIT, report
        assert len(requested) <= REQUEST_LIMIT, report

        responses.clear()
        await page.reload()
        await wait_live(page)
        await page.wait_for_load_state("networkidle")
        again = [
            r
            for r in responses
            if _same_origin(r.url, origin)
            and not urlsplit(r.url).path.startswith(("/api/", "/events"))
        ]
        reloaded = 0
        for response in again:
            sizes = await response.request.sizes()
            reloaded += int(sizes["responseBodySize"])
        statuses = sorted({response.status for response in again})
        print(f"reload static_bytes={reloaded} statuses={statuses}")
        assert reloaded <= RELOAD_LIMIT, (reloaded, statuses)
    finally:
        await context.close()


async def test_time_to_live_with_eight_devices_and_slow_cpu(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    names = [f"Room {index}" for index in range(1, 9)]
    server = await panel_server(mode="open", names=names)
    timings: list[float] = []
    for _ in range(10):
        context, page = await new_page(browser)
        try:
            cdp = await context.new_cdp_session(page)
            await cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
            started = time.monotonic()
            await page.goto(server.url)
            await wait_live(page)
            elapsed = (time.monotonic() - started) * 1000
            in_page: Any = await page.evaluate("() => performance.now()")
            timings.append(min(elapsed, float(in_page)))
            await expect(page.get_by_test_id("device-tile")).to_have_count(8)
        finally:
            await context.close()
    ordered = sorted(timings)
    p95 = ordered[math.ceil(0.95 * len(ordered)) - 1]
    print(f"time to live p95_ms={p95:.0f} all_ms={[round(t) for t in ordered]}")
    assert p95 <= LIVE_P95_MS, ordered
