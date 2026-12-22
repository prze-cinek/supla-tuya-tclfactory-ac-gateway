"""The version card on "Status" and the dot in the menu (gateway/updates.py)."""

from __future__ import annotations

import pytest
from playwright.async_api import Browser, expect

from gateway.updates import CHANGELOG_URL
from panel_browser.conftest import PanelServerFactory, login, new_page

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
