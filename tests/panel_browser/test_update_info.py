"""The version card on "Status" and the dot in the menu (gateway/updates.py)."""

from __future__ import annotations

import pytest
from playwright.async_api import Browser, expect

from gateway.updates import CHANGELOG_URL
from panel_browser.conftest import PanelServerFactory, login, new_page, wait_live

pytestmark = pytest.mark.browser


def update(state: str, latest: str | None = None) -> dict[str, str | None]:
    checked = "2026-01-02T03:04:05.000Z" if latest else None
    return {
        "state": state,
        "latest": latest,
        "checked_at": checked,
        "changelog_url": CHANGELOG_URL,
    }


@pytest.mark.parametrize("width", [1280, 390])
async def test_a_new_version_is_shown_with_a_dot_and_two_links(
    browser: Browser, panel_server: PanelServerFactory, width: int
) -> None:
    server = await panel_server(mode="protected")
    server.core.update_probe = lambda: update("available", "9.8.7")
    context, page = await new_page(browser, width=width)
    await login(page, server)
    menu = "main-nav" if width > 767 else "bottom-nav"
    await expect(page.get_by_test_id(f"{menu}-news")).to_be_visible()
    await page.goto(f"{server.url}#/status")
    card = page.get_by_test_id("version-card")
    await expect(card).to_contain_text("Dostępna wersja 9.8.7")
    await expect(card).to_contain_text("Sprawdzono: 2 sty")
    link = card.get_by_role("link", name="Co się zmieniło (GitHub)")
    await expect(link).to_have_attribute("href", CHANGELOG_URL)
    await expect(link).to_have_attribute("rel", "noopener noreferrer")
    await card.get_by_role("link", name="Jak zaktualizować?").click()
    await expect(page.get_by_test_id("help-update")).to_contain_text("docker compose up -d")
    await context.close()


@pytest.mark.parametrize(
    ("state", "text"),
    [
        ("up_to_date", "To najnowsza wersja"),
        ("unknown", "Jeszcze nie sprawdzono"),
        ("error", "Nie udało się sprawdzić"),
        ("off", "GATEWAY_UPDATE_CHECK=false"),
    ],
)
async def test_other_states_have_a_text_and_no_dot(
    browser: Browser, panel_server: PanelServerFactory, state: str, text: str
) -> None:
    server = await panel_server(mode="protected")
    server.core.update_probe = lambda: update(state)
    context, page = await new_page(browser)
    await login(page, server)
    await page.goto(f"{server.url}#/status")
    await expect(page.get_by_test_id("update-state")).to_contain_text(text)
    await expect(page.get_by_test_id("main-nav-news")).to_be_hidden()
    await context.close()


async def test_an_open_page_loads_again_after_an_update(
    browser: Browser, panel_server: PanelServerFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    marked = "() => window.oldPage === true"
    try:
        await login(page, server)
        await wait_live(page)
        await page.evaluate("() => { window.oldPage = true; }")
        server.context.streams.close_all()  # a reconnect to the same version keeps the page
        await expect(page.locator("html")).not_to_have_attribute("data-stream", "Live")
        await wait_live(page)
        assert await page.evaluate(marked)

        # Updated while the settings are open: the page waits until the user leaves them.
        await page.goto(f"{server.url}#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        monkeypatch.setattr("gateway.observability.status.__version__", "9.8.7")
        server.context.streams.close_all()
        await expect(page.locator("html")).not_to_have_attribute("data-stream", "Live")
        await wait_live(page)
        assert await page.evaluate(marked)
        async with page.expect_event("load"):
            await page.evaluate("() => { location.hash = '#/device/ac-1'; }")
        await wait_live(page)
        assert not await page.evaluate(marked)
        assert page.url.endswith("#/device/ac-1")
        await expect(page.get_by_text("v9.8.7")).to_be_visible()
    finally:
        await context.close()
