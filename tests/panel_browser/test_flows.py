"""Browser tests of the panel flows (plan Step 11): login, control, S0b,
the add wizard and the capture wizard, on the real panel and the real core
with ``FakeTuyaTransport`` (NFR7.1, BR1.3, BR2.7, BR4.3, BR4.4, BR5.2, BR6.3, BR7.3).
"""

from __future__ import annotations

import asyncio
import re
import time

import pytest
from playwright.async_api import Browser, Request, Route, expect

from panel_browser.conftest import PanelServerFactory, login, new_page, wait_live

pytestmark = pytest.mark.browser


async def test_login_wrong_then_right_password_and_logout(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await page.goto(server.url + "#/status")
        await expect(page.get_by_role("heading", level=1)).to_have_text("Bramka klimatyzatorów")
        password = page.get_by_test_id("login-password")
        await expect(password).to_be_focused()
        await page.get_by_test_id("login-submit").click()
        await expect(page.get_by_test_id("login-error")).to_have_text("Wpisz hasło.")
        await password.fill("wrong-password")
        await page.get_by_test_id("login-submit").click()
        await expect(page.get_by_test_id("login-error")).to_have_text("Nieprawidłowe hasło")
        await expect(password).to_have_value("")
        await password.fill(server.password)
        await page.get_by_test_id("login-submit").click()
        await expect(page.get_by_role("heading", level=1)).to_have_text("Status bramki")
        await wait_live(page)
        cookies = await context.cookies()
        assert [cookie["name"] for cookie in cookies] == ["gw_session"]
        assert cookies[0]["httpOnly"] and cookies[0]["sameSite"] == "Strict"
        assert await page.evaluate("Object.keys(localStorage).sort()") == ["gw.lang", "gw.theme"]
        await page.get_by_test_id("logout-button").click()
        await expect(page.get_by_test_id("login-password")).to_be_visible()
        assert page.url.endswith("#/login")
    finally:
        await context.close()


async def test_temperature_tap_is_pending_then_confirmed(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="open")
    context, page = await new_page(browser)
    posts: list[tuple[float, str]] = []

    def on_request(request: Request) -> None:
        if request.method == "POST" and request.url.endswith("/commands"):
            posts.append((time.monotonic(), request.post_data or ""))

    page.on("request", on_request)
    try:
        await page.goto(server.url)
        await wait_live(page)
        tile = page.get_by_test_id("device-tile")
        target = tile.get_by_test_id("tile-target")
        await expect(target).to_have_text(re.compile(r"^\d+ °C$"))
        start = int((await target.inner_text()).split()[0])
        wanted = min(start + 2, 31)
        await expect(page.get_by_test_id("banner-no-password")).to_be_visible()
        before = time.monotonic()
        await tile.get_by_test_id("tile-temp-up").click()
        await tile.get_by_test_id("tile-temp-up").click()
        await expect(target).to_have_text(f"{wanted} °C")
        await expect(tile.locator(".temp-control .pending-note")).to_be_visible()
        await expect(tile.locator(".temp-control .pending-note")).to_be_hidden(timeout=10_000)
        assert len(posts) == 1, posts
        assert f'"target_temperature":{wanted}' in posts[0][1]
        assert posts[0][0] - before >= 0.6
        await expect(target).to_have_text(f"{wanted} °C")
        await page.get_by_test_id("pref-unit-F").click()
        await expect(target).to_have_text(f"{round(wanted * 9 / 5 + 32)} °F")
        power = tile.get_by_test_id("tile-power")
        was = await power.get_attribute("aria-pressed")
        now = "false" if was == "true" else "true"
        await power.click()
        await expect(power).to_have_attribute("aria-pressed", now)
        await expect(power).to_contain_text("wyłączone" if now == "false" else "włączone")
        await expect(power).not_to_have_class(re.compile("is-pending"), timeout=10_000)
        await expect(power).to_have_attribute("aria-pressed", now)
    finally:
        await context.close()


async def test_connection_lost_bar_and_recovery(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="open")
    context, page = await new_page(browser)
    blocked = True

    async def handle(route: Route) -> None:
        if blocked:
            await route.abort()
        else:
            await route.continue_()

    try:
        await page.goto(server.url)
        await wait_live(page)
        await page.route("**/events", handle)
        server.context.streams.close_all()
        bar = page.get_by_test_id("banner-connection-lost")
        await expect(bar).to_be_visible(timeout=8_000)
        await expect(bar).to_contain_text("Brak połączenia z bramką")
        await expect(page.get_by_test_id("tile-temp-up")).to_be_disabled()
        await expect(page.get_by_test_id("tile-power")).to_be_disabled()
        blocked = False
        await expect(bar).to_be_hidden(timeout=20_000)
        await wait_live(page)
        await expect(page.get_by_test_id("tile-power")).to_be_enabled()
    finally:
        await context.close()


async def test_add_device_wizard_saves_a_new_tile(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        add = page.get_by_test_id("add-device-button")
        await expect(add).to_be_focused()
        await add.click()
        wizard = page.get_by_test_id("add-device-wizard")
        await expect(wizard.get_by_test_id("wizard-step")).to_have_text("Krok 1 z 3")
        await wizard.get_by_test_id("wizard-id").fill("Bad Id")
        await wizard.get_by_test_id("wizard-next").click()
        await expect(
            wizard.get_by_text("Dozwolone są małe litery, cyfry i myślniki.")
        ).to_be_visible()
        await wizard.get_by_test_id("wizard-id").fill("ac-new")
        await wizard.get_by_test_id("wizard-name").fill("Office")
        await wizard.get_by_test_id("wizard-address").fill("192.0.2.40")
        await wizard.get_by_test_id("wizard-next").click()
        await expect(wizard.get_by_test_id("wizard-step")).to_have_text("Krok 2 z 3")
        key_field = wizard.get_by_test_id("wizard-local_key")
        await expect(key_field).to_have_attribute("type", "password")
        await expect(key_field).to_have_attribute("autocomplete", "new-password")
        await wizard.get_by_test_id("wizard-device_id").fill("test-ac-0a1b2c")
        await key_field.fill("test-ac-3d4e5f")
        await expect(wizard.get_by_text("14 znaków").first).to_be_visible()
        await wizard.get_by_test_id("wizard-next").click()
        await wizard.get_by_test_id("wizard-test").click()
        message = wizard.get_by_test_id("wizard-message")
        await expect(message).to_be_visible(timeout=10_000)
        save = wizard.get_by_test_id("wizard-save")
        if await save.is_disabled():
            await wizard.get_by_test_id("wizard-save-untested").click()
        else:
            await save.click()
        await expect(wizard).to_be_hidden()
        tile = page.get_by_test_id("device-tile").filter(has_text="Office")
        await expect(tile).to_be_visible(timeout=10_000)
        content = await page.content()
        assert "test-ac-3d4e5f" not in content and "test-ac-0a1b2c" not in content
    finally:
        await context.close()


async def test_capture_wizard_starts_and_stops_with_a_summary(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/diagnostics")
        await expect(page.get_by_test_id("dps-table")).to_be_visible(timeout=10_000)
        await expect(page.get_by_test_id("dps-table")).to_contain_text("zasilanie")
        await page.get_by_test_id("diagnostics-capture-link").click()
        await expect(page.get_by_test_id("capture-base-state")).to_contain_text("24,0 °C")
        await expect(page.get_by_test_id("capture-source-smart_life")).to_be_checked()
        await page.get_by_test_id("capture-start").click()
        counter = page.get_by_test_id("capture-step-counter")
        await expect(counter).to_have_text("Krok 0 z 41")
        # While the wizard watches the background only "Stop and save" is offered.
        await expect(page.get_by_test_id("capture-watching")).to_be_visible()
        await expect(page.get_by_test_id("capture-done")).to_have_count(0)
        await page.get_by_test_id("capture-abort").click()
        await page.get_by_test_id("capture-abort-dialog-confirm").click()
        await expect(page.get_by_test_id("capture-summary")).to_be_attached(timeout=10_000)
        await expect(page.get_by_text("Sesja przerwana").first).to_be_visible()
        await expect(page.get_by_test_id("capture-download")).to_be_visible()
    finally:
        await context.close()


async def test_diagnostic_tools_open_verify_the_writing_and_compare(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/diagnostics")
        await expect(page.get_by_test_id("diagnostics-tools")).to_be_visible(timeout=10_000)
        await page.get_by_test_id("diagnostics-tool-verify_write").click()
        await expect(page.get_by_test_id("capture-mode-verify_write")).to_be_checked()
        await expect(page.get_by_test_id("capture-read-too")).not_to_be_checked()
        await expect(page.get_by_test_id("capture-source-smart_life")).to_have_count(0)
        await page.get_by_test_id("capture-mode-energy").check()
        await expect(page.get_by_test_id("capture-read-too")).to_have_count(0)
        await page.get_by_test_id("capture-mode-verify_write").check()
        await page.get_by_test_id("capture-start").click()
        await expect(page.get_by_test_id("capture-step-counter")).to_contain_text("Krok 0 z")
        await page.get_by_test_id("capture-abort").click()
        await page.get_by_test_id("capture-abort-dialog-confirm").click()
        await expect(page.get_by_test_id("capture-summary")).to_be_attached(timeout=10_000)
        await page.get_by_test_id("capture-compare").click()
        await expect(page.get_by_test_id("capture-proposal-download")).to_be_visible()
        await expect(page.get_by_text("Porównanie z profilem test-sim-ac")).to_be_visible()
    finally:
        await context.close()


async def test_locked_screens_without_password(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="open")
    context, page = await new_page(browser, lang="en")
    try:
        await page.goto(server.url + "#/devices")
        notice = page.get_by_test_id("locked-notice")
        await expect(notice).to_contain_text("Set a password to turn this on")
        await expect(page.get_by_test_id("locked-help-link")).to_be_focused()
        assert await page.evaluate("document.documentElement.lang") == "en"
        await page.get_by_test_id("pref-lang-pl").click()
        await expect(page.get_by_test_id("locked-notice")).to_contain_text(
            "Ustaw hasło, aby włączyć"
        )
        assert await page.evaluate("document.documentElement.lang") == "pl"
        await asyncio.sleep(0)
    finally:
        await context.close()
