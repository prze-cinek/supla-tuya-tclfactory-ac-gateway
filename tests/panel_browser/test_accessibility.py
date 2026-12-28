"""axe-core WCAG 2.1 A/AA audit of S1-S7 in both themes at 320 and 1280 px
(plan Step 11, NFR7.1, BR8.4): 7 screens x 2 themes x 2 widths = 28 runs,
no ``critical`` or ``serious`` violation, no horizontal scroll at 320 px.

axe-core comes from ``vendor/axe.min.js``; its SHA-256 must equal the one in
``vendor/VENDORED.json``, so a changed file is never used by accident.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from playwright.async_api import Browser, Page, expect

from panel_browser.conftest import (
    AXE_PATH,
    VENDORED,
    PanelServer,
    PanelServerFactory,
    axe_source,
    login,
    new_page,
    run_axe,
)

pytestmark = pytest.mark.browser

BLOCKING = frozenset({"critical", "serious"})
# S3 is audited with the SUPLA weekly schedule card filled in.
SCHEDULE = {
    "enabled": True,
    "programs": [
        {"id": 1, "mode": "heat", "heat": 21.0, "cool": None},
        {"id": 2, "mode": "cool", "heat": None, "cool": 26.0},
    ],
    "days": ["0" * 24 + "1" * 32 + "2" * 32 + "0" * 8] * 7,
}
PICTURE = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 30">'
    b'<rect x="2" y="2" width="36" height="26" rx="4" fill="none" stroke="#7a8794"/></svg>'
)
SCREENS = (
    ("S2", "#/", "device-grid"),
    ("S3", "#/device/ac-1", "device-detail"),
    ("S4", "#/status", "device-status-table"),
    ("S5", "#/diagnostics", "dps-table"),
    ("S6", "#/diagnostics/ac-1/capture", "capture-start"),
    ("S7", "#/devices", "device-table"),
    ("S8", "#/new-device", "newdev-scan"),
    ("S8-device", "#/new-device/ac-1", "newdev-checklist"),
    ("S9", "#/diagnostics/ac-1/health", "health-journal-table"),
    ("TV", "#/tv", "tv-grid"),
)


def test_vendored_axe_matches_its_record() -> None:
    record = json.loads(VENDORED.read_text(encoding="utf-8"))
    [entry] = record["files"]
    assert entry["name"] == "axe-core" and entry["version"]
    assert entry["path"] == "tests/panel_browser/vendor/axe.min.js"
    digest = hashlib.sha256(AXE_PATH.read_bytes()).hexdigest()
    assert digest == entry["sha256"]
    assert f"axe v{entry['version']}" in AXE_PATH.read_text(encoding="utf-8")[:200]


async def _audit(page: Page, screen: str, source: str, width: int) -> dict[str, Any]:
    violations = await run_axe(page, source)
    overflow = await page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    return {"screen": screen, "width": width, "violations": violations, "overflow": overflow}


async def _screen(page: Page, server: PanelServer, route: str, testid: str) -> None:
    await page.goto(server.url + route)
    await expect(page.get_by_test_id(testid)).to_be_visible(timeout=15_000)
    await expect(page.locator("h1").first).to_be_visible()


@pytest.mark.parametrize("width", [320, 1280])
@pytest.mark.parametrize("theme", ["dark", "light"])
async def test_screens_have_no_serious_wcag_violations(
    browser: Browser, panel_server: PanelServerFactory, theme: str, width: int
) -> None:
    source = axe_source()
    server = await panel_server(mode="protected", names=["Living room", "Bedroom"])
    server.core.report_schedule("ac-1", SCHEDULE)
    await server.core.set_room_sensor(
        "ac-1", {"channel_id": 1234, "via": "server", "mode": "heat", "start_at": 19, "stop_at": 22}
    )
    server.core.report_room_reading(
        "ac-1", {"access": "authorized", "temperature": 18.5, "age_s": 5}
    )
    # S3 is also audited with a point of history (chart, legend, stats).
    assert server.core.record_history_sample() > 0
    await server.core.flush_history()
    # S3, S5 and the S7 settings are audited with a device picture.
    await server.core.set_device_image("ac-1", "svg", PICTURE)
    context, page = await new_page(browser, width=width, theme=theme)
    runs: list[dict[str, Any]] = []
    try:
        await page.goto(server.url)
        await expect(page.get_by_test_id("login-password")).to_be_visible()
        assert await page.evaluate("() => document.documentElement.dataset.theme") == theme
        runs.append(await _audit(page, "S1", source, width))
        await login(page, server)
        for screen, route, testid in SCREENS:
            await _screen(page, server, route, testid)
            if screen == "S3":
                await expect(page.get_by_test_id("schedule-week")).to_be_visible()
                await expect(page.get_by_test_id("history-chart")).to_be_visible()
                await expect(page.get_by_test_id("room-card")).to_be_visible()
            if screen == "S8":  # the discovery result (none on the fake transport)
                await page.get_by_test_id("newdev-scan").click()
                await expect(page.get_by_text("Nie znaleziono urządzeń")).to_be_visible(
                    timeout=15_000
                )
            if screen == "S8-device":
                await expect(page.get_by_test_id("newdev-matches")).to_be_visible()
            if screen in ("S3", "S5"):
                picture = "detail-picture" if screen == "S3" else "diagnostics-picture"
                await expect(page.get_by_test_id(picture)).to_be_visible()
            if screen == "S7":  # the settings row of the first device is open
                await page.get_by_test_id("device-settings-button").first.click()
                await expect(page.get_by_test_id("settings-picture")).to_be_visible()
            if screen == "S9":  # quality, comparison and journal loaded
                await expect(page.get_by_test_id("health-availability")).to_be_visible()
                await expect(page.get_by_test_id("health-fields")).to_be_visible()
            runs.append(await _audit(page, screen, source, width))
    finally:
        await context.close()
    assert [run["screen"] for run in runs] == [
        "S1",
        *(screen for screen, _, _ in SCREENS),
    ]
    blocking = [
        (run["screen"], item["id"], item["impact"], item["nodes"])
        for run in runs
        for item in run["violations"]
        if item["impact"] in BLOCKING
    ]
    assert blocking == [], blocking
    if width == 320:
        assert [run["screen"] for run in runs if run["overflow"] > 0] == []
    minor = sum(len(run["violations"]) for run in runs)
    print(f"axe theme={theme} width={width} runs={len(runs)} violations_minor_moderate={minor}")
