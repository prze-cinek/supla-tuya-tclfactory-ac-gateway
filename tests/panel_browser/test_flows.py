"""Browser tests of the panel flows (plan Step 11): login, control, S0b,
the add wizard and the capture wizard, on the real panel and the real core
with ``FakeTuyaTransport`` (NFR7.1, BR1.3, BR2.7, BR4.3, BR4.4, BR5.2, BR6.3, BR7.3).
"""

from __future__ import annotations

import asyncio
import re
import time
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from panel.conftest import make_test_secret
from panel.test_hypotheses import PROFILE as HYPOTHESES
from panel.test_hypotheses import PROFILE_ID as HYPOTHESES_ID
from panel.test_quiet_commands import PROFILE as BITS
from panel.test_quiet_commands import PROFILE_ID as BITS_ID
from panel.test_supla_channels import PROFILE as EXTRAS
from panel.test_supla_channels import PROFILE_ID as EXTRAS_ID
from playwright.async_api import Browser, FilePayload, Request, Route, expect

from gateway import __version__
from gateway.core import NewDevice
from gateway.dp_watch import BASELINE_READS, MISSING_READS
from gateway.panel.assets import STATIC_DIR
from panel_browser.conftest import (
    PanelServer,
    PanelServerFactory,
    axe_source,
    login,
    new_page,
    run_axe,
    wait_live,
)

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
        # the version is in the header only after the login (GET /status)
        await expect(page.get_by_test_id("brand-version")).to_have_text(f"v{__version__}")
        cookies = await context.cookies()
        assert [cookie["name"] for cookie in cookies] == ["gw_session"]
        assert cookies[0]["httpOnly"] and cookies[0]["sameSite"] == "Strict"
        assert await page.evaluate("Object.keys(localStorage).sort()") == ["gw.lang", "gw.theme"]
        await page.get_by_test_id("logout-button").click()
        await expect(page.get_by_test_id("login-password")).to_be_visible()
        assert page.url.endswith("#/login")
    finally:
        await context.close()


def turn_on(server: PanelServer) -> None:
    """Every simulated unit is turned on (from its remote): settings are not held."""
    assert server.core.transports is not None
    for fake in server.core.transports.fakes.values():
        fake.inject_external_change({"1": True})


async def test_settings_of_a_unit_that_is_off_wait_until_it_is_on(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="open")
    assert server.core.transports is not None
    fake = server.core.transports.fakes["ac-1"]
    context, page = await new_page(browser)
    try:
        await page.goto(server.url)
        await wait_live(page)
        await page.goto(server.url + "#/device/ac-1")
        target = page.get_by_test_id("detail-target")
        await expect(target).to_have_text("24 °C")
        held = page.get_by_test_id("held")
        await expect(held).to_be_hidden()
        await page.get_by_test_id("detail-temp-up").click()
        await expect(held).to_be_visible()
        await expect(held).to_contain_text("temperatura zadana")
        await expect(target).to_have_text("25 °C")
        note = page.get_by_test_id("detail-hero").locator(".pending-note.is-held")
        await expect(note).to_be_visible()
        await page.get_by_test_id("held-cancel").click()
        await expect(held).to_be_hidden()
        await expect(target).to_have_text("24 °C")

        await page.get_by_test_id("detail-temp-up").click()
        await expect(held).to_be_visible()
        assert fake.recorded_writes() == []
        await page.get_by_test_id("detail-power").click()
        await expect(held).to_be_hidden(timeout=15_000)
        await expect(target).to_have_text("25 °C")
        assert [record.values for record in fake.recorded_writes()] == [{"1": True, "2": 25}]
    finally:
        await context.close()


async def test_temperature_tap_is_pending_then_confirmed(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="open")
    turn_on(server)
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
        await expect(counter).to_have_text("Krok 0 z 67")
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
        first = page.get_by_test_id("diagnostics-device-ac-1")
        await expect(first).to_have_attribute("aria-checked", "true")
        await expect(page.get_by_test_id("diagnostics-bundle")).to_be_visible()
        await expect(page.get_by_test_id("diagnostics-health")).to_have_attribute(
            "href", "#/diagnostics/ac-1/health"
        )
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


BLOCKING = frozenset({"critical", "serious"})

SVG_PICTURE = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 30">'
    b'<rect x="2" y="2" width="36" height="26" fill="none" stroke="#7a8794"/></svg>'
)


def _file(name: str, mime: str, data: bytes) -> FilePayload:
    return {"name": name, "mimeType": mime, "buffer": data}


async def test_device_settings_rename_and_picture(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        open_button = page.get_by_test_id("device-settings-button").first
        await open_button.click()
        await expect(open_button).to_have_attribute("aria-expanded", "true")
        settings = page.get_by_test_id("device-settings")
        await expect(settings).to_be_visible()
        await expect(settings.get_by_role("heading", level=3)).to_be_focused()

        # The name: empty is refused in the panel, a new one is saved live.
        name = settings.get_by_test_id("settings-name")
        await name.fill("   ")
        await settings.get_by_test_id("settings-save-name").click()
        await expect(settings.get_by_test_id("settings-status")).to_have_text("Wpisz nazwę.")
        await expect(name).to_have_attribute("aria-invalid", "true")
        await name.fill("Salon")
        await name.press("Enter")
        await expect(settings.get_by_test_id("settings-status")).to_have_text(
            "Zapisano nazwę: Salon."
        )
        restore = settings.get_by_test_id("settings-restore-name")
        await expect(restore).to_be_visible(timeout=10_000)  # a gateway.yaml device
        await expect(page.get_by_test_id("device-table")).to_contain_text("Salon")

        # A picture with a script is refused; a plain SVG is shown everywhere.
        upload = settings.get_by_test_id("settings-file")
        unsafe = b'<svg xmlns="http://www.w3.org/2000/svg" onload="x"/>'
        await upload.set_input_files(files=_file("bad.svg", "image/svg+xml", unsafe))
        await expect(settings.get_by_test_id("settings-status")).to_contain_text("skrypty")
        await upload.set_input_files(files=_file("unit.dwg", "image/vnd.dwg", b"AC1032"))
        await expect(settings.get_by_test_id("settings-status")).to_contain_text(
            "nie jest obsługiwany"
        )
        await upload.set_input_files(files=_file("unit.svg", "image/svg+xml", SVG_PICTURE))
        await expect(settings.get_by_test_id("settings-status")).to_have_text("Zapisano zdjęcie.")
        await expect(settings.get_by_test_id("settings-picture")).to_be_visible(timeout=10_000)
        await expect(settings.get_by_test_id("settings-remove-picture")).to_be_visible()
        # The second picture, for the unit turned off, follows the power live.
        await settings.get_by_test_id("settings-file-off").set_input_files(
            files=_file("off.svg", "image/svg+xml", SVG_PICTURE.replace(b"<svg", b"<svg id='o'"))
        )
        await expect(settings.get_by_test_id("settings-picture-off")).to_be_visible(timeout=10_000)

        await page.goto(server.url + "#/device/ac-1")
        await expect(page.get_by_role("heading", level=1)).to_have_text("Salon")
        detail = page.get_by_test_id("detail-picture")
        await expect(detail).to_be_visible()
        assert await detail.evaluate("(img) => img.complete && img.naturalWidth > 0")
        assert server.core.transports is not None
        fake = server.core.transports.fakes["ac-1"]
        for power, address in ((False, r"/image\?power=off&v="), (True, r"/image\?v=")):
            fake.inject_external_change({"1": power})
            await expect(detail).to_have_attribute("src", re.compile(address), timeout=10_000)
            # The old picture fades out and goes.
            await expect(page.locator(".detail-picture img")).to_have_count(1)
            assert await detail.evaluate("(img) => getComputedStyle(img).opacity") == "1"
        await page.goto(server.url + "#/diagnostics")
        tools_picture = page.get_by_test_id("diagnostics-picture")
        await expect(tools_picture).to_be_visible(timeout=10_000)
        fake.inject_external_change({"1": False})
        await expect(tools_picture).to_have_attribute(
            "src", re.compile(r"/image\?power=off&v="), timeout=10_000
        )

        # The name from the file comes back; the picture is removed.
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        settings = page.get_by_test_id("device-settings")
        await settings.get_by_test_id("settings-restore-name").click()
        await expect(settings.get_by_test_id("settings-restore-name")).to_be_hidden(timeout=10_000)
        await settings.get_by_test_id("settings-remove-picture").click()
        await expect(settings.get_by_test_id("settings-status")).to_have_text("Usunięto zdjęcie.")
        await expect(settings.get_by_test_id("settings-picture")).to_be_hidden()
        await settings.get_by_test_id("settings-remove-picture-off").click()
        await expect(settings.get_by_test_id("settings-picture-off")).to_be_hidden(timeout=10_000)
        assert server.core.device_settings.name("ac-1") is None
    finally:
        await context.close()


async def test_device_settings_give_an_extra_a_supla_channel(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected", profile=EXTRAS_ID, profiles={EXTRAS_ID: EXTRAS})
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        settings = page.get_by_test_id("device-settings")
        channels = settings.get_by_test_id("settings-supla-channels")
        await expect(channels).to_be_visible()
        light = channels.get_by_test_id("settings-supla-features.light")
        eco = channels.get_by_test_id("settings-supla-features.eco")
        await expect(light).not_to_be_checked()
        await expect(eco).to_be_checked()
        await expect(channels.get_by_role("checkbox", name="Podświetlenie")).to_be_visible()
        room = channels.get_by_test_id("settings-channel-room")
        await expect(room).to_contain_text("11 z 12")

        await light.check()
        await expect(settings.get_by_test_id("settings-status")).to_contain_text(
            "kanał w SUPLA włączony"
        )
        await expect(channels).to_contain_text("(w profilu: tylko panel)")
        await expect(light).to_be_checked()
        await expect(room).to_contain_text("10 z 12")
        extras = {item.function: item.active for item in server.core.snapshot()[0].extra_channels}
        assert extras == {"features.eco": True, "features.light": True}

        # Back to the profile's choice: the note goes, the channel stays inactive.
        await light.uncheck()
        await expect(settings.get_by_test_id("settings-status")).to_contain_text("tylko w panelu")
        await expect(channels).not_to_contain_text("(w profilu")
        assert server.core.device_settings.supla_channels("ac-1") == {}
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
    finally:
        await context.close()


async def test_quiet_commands_and_a_bit_switch(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected", profile=BITS_ID, profiles={BITS_ID: BITS})
    context, page = await new_page(browser)
    try:
        await login(page, server)
        assert server.core.transports is not None
        server.core.transports.fakes["ac-1"].inject_external_change({"8": "0098"})
        await page.goto(server.url + "#/device/ac-1")
        eco = page.get_by_test_id("detail-features-eco")
        await expect(eco).to_be_visible(timeout=10_000)
        await expect(eco).to_have_attribute("aria-pressed", "false")
        await expect(page.get_by_test_id("device-detail")).not_to_contain_text("niepotwierdzona")

        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        settings = page.get_by_test_id("device-settings")
        quiet = settings.get_by_test_id("settings-quiet")
        await expect(quiet).to_be_visible()
        box = quiet.get_by_role("checkbox", name="Wysyłaj komendy bez sygnału dźwiękowego")
        await expect(box).not_to_be_checked()
        await box.check()
        await expect(settings.get_by_test_id("settings-status")).to_have_text(
            "Ciche komendy włączone."
        )
        assert server.core.device_settings.quiet_commands("ac-1") is True
        await expect(box).to_be_checked()
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
        await box.uncheck()
        await expect(settings.get_by_test_id("settings-status")).to_have_text(
            "Ciche komendy wyłączone."
        )
        assert server.core.device_settings.quiet_commands("ac-1") is False
    finally:
        await context.close()


@pytest.mark.parametrize(
    ("profile", "dps", "sent"),
    [
        ("AC-like-Fresh", {"1": True, "4": "cold", "123": "0098"}, {"123": "8098"}),
        ("AC-like-Teta", {"1": True, "4": "1", "123": "0"}, {"123": "1"}),
    ],
)
async def test_the_same_function_is_the_same_switch_in_every_profile(
    browser: Browser,
    panel_server: PanelServerFactory,
    profile: str,
    dps: dict[str, object],
    sent: dict[str, str],
) -> None:
    """Gentle wind is a bit of one family and a "0"/"1" text of the other: one place, one look."""
    server = await panel_server(mode="protected", profile=profile)
    context, page = await new_page(browser)
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.post_data or "") if r.method == "POST" else None)
    try:
        await login(page, server)
        assert server.core.transports is not None
        server.core.transports.fakes["ac-1"].inject_external_change(dps)
        await page.goto(server.url + "#/device/ac-1")
        wind = page.locator(".detail-extras").get_by_test_id("detail-features-gentle-wind")
        await expect(wind).to_have_attribute("aria-pressed", "false", timeout=10_000)
        await wind.click()
        await expect(wind).to_have_attribute("aria-pressed", "true")
        await expect(wind).not_to_have_class(re.compile("is-pending"), timeout=10_000)
        await expect(wind).to_have_attribute("aria-pressed", "true")
        assert any("features.gentle_wind" in post for post in posts), posts
        raw = server.core.transports.fakes["ac-1"].read_status()
        assert {dp: raw[dp] for dp in sent} == sent
    finally:
        await context.close()


async def test_readings_and_energy_change_on_an_open_page(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    """What the device sends reaches its tile over SSE, without a reload."""
    server = await panel_server(mode="protected", profile="AC-like-Teta")
    core = server.core
    context, page = await new_page(browser)

    def window(number: int, value: int) -> dict[str, object]:
        start = 1_800_000_000 + number * 120
        return {"1": True, "127": value, "128": start, "129": start + 120}

    try:
        await login(page, server)
        assert core.transports is not None
        fake = core.transports.fakes["ac-1"]
        fake.inject_external_change({"1": True, "116": 400, "117": 100, "119": 20})
        await page.goto(server.url + "#/device/ac-1")
        readings = page.get_by_test_id("detail-readings")
        await expect(readings).to_contain_text("4,0", timeout=10_000)
        fake.inject_external_change({"116": 550})
        await expect(readings).to_contain_text("5,5", timeout=5_000)
        await expect(readings).not_to_contain_text("Hz")
        energy = page.get_by_test_id("detail-energy")
        today = page.get_by_test_id("detail-energy-today")
        await expect(energy).not_to_contain_text("niepotwierdzona")  # agreed with a meter
        await expect(energy).to_contain_text("Czeka na pierwszy pomiar")
        core._observe_status("ac-1", window(0, 4), "3.5")
        await expect(today).to_have_text("0,00", timeout=5_000)
        core._observe_status("ac-1", window(1, 2), "3.5")
        await expect(today).to_have_text("0,02", timeout=5_000)
        await expect(page.get_by_test_id("detail-energy-yesterday")).to_have_text("\u2013")
        await expect(page.get_by_test_id("detail-energy-last-30-days")).to_have_text("0,02")
        await expect(page.get_by_test_id("detail-energy-note")).to_contain_text("Liczone od")
        # the same measurements on the chart, after the switch in the history card
        await core.flush_history()
        await page.reload()
        history = page.get_by_test_id("detail-history")
        switch = page.get_by_test_id("history-view-energy")
        await expect(history).to_contain_text("Historia temperatury", timeout=10_000)
        await switch.click()
        await expect(switch).to_have_attribute("aria-pressed", "true")
        await expect(history).to_contain_text("Historia energii")
        await expect(page.get_by_test_id("history-stats")).to_contain_text("600 W")
        await expect(page.get_by_test_id("history-stats")).to_contain_text("0,02 kWh")
        await expect(history.locator(".chart-power")).to_have_count(1)
        await expect(history.locator(".chart-use")).to_have_count(1)
        await expect(page.get_by_test_id("history-export")).to_have_attribute(
            "href", re.compile(r"kind=energy$")
        )
        core._observe_status("ac-1", window(2, 3), "3.5")  # live, without a new fetch
        await expect(page.get_by_test_id("history-stats")).to_contain_text("900 W", timeout=5_000)
        await page.get_by_test_id("history-view-temperature").click()
        await expect(history).to_contain_text("Historia temperatury")
    finally:
        await context.close()


async def test_the_quiet_section_is_hidden_without_a_quiet_command(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        settings = page.get_by_test_id("device-settings")
        await expect(settings.get_by_test_id("settings-pause")).to_be_visible()
        await expect(settings.get_by_test_id("settings-quiet")).to_be_hidden()
        # the simulated mode is only a hypothesis: its read-only value is marked
        await page.goto(server.url + "#/device/ac-1")
        await expect(page.get_by_test_id("detail-mode")).to_contain_text("niepotwierdzona")
    finally:
        await context.close()


async def test_a_full_channel_range_blocks_only_new_channels(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    # range_size 5: one place for extras, taken by eco.
    server = await panel_server(
        mode="protected", profile=EXTRAS_ID, profiles={EXTRAS_ID: EXTRAS}, range_size=5
    )
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        channels = page.get_by_test_id("settings-supla-channels")
        await expect(channels.get_by_test_id("settings-channel-room")).to_contain_text("(0 z 1)")
        light = channels.get_by_test_id("settings-supla-features.light")
        eco = channels.get_by_test_id("settings-supla-features.eco")
        await expect(light).to_be_disabled()
        await expect(channels).to_contain_text("(brak wolnego miejsca)")
        # eco keeps its place: off and on again.
        await eco.uncheck()
        await expect(page.get_by_test_id("settings-status")).to_contain_text("tylko w panelu")
        await expect(light).to_be_disabled()
        await eco.check()
        await expect(eco).to_be_checked()
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
    finally:
        await context.close()


async def test_backup_is_made_and_downloaded_from_diagnostics(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/diagnostics")
        gateway_card = page.get_by_test_id("diagnostics-gateway")
        panel = gateway_card.get_by_test_id("backup-panel")  # inside "Cała bramka"
        await expect(panel.get_by_test_id("backup-list")).to_contain_text("Nie ma jeszcze kopii.")
        sections = page.locator("main h2")
        await expect(sections).to_have_text(["Cała bramka", "Urządzenie"])
        device_card = page.get_by_test_id("diagnostics-device-card")
        await expect(device_card.get_by_test_id("dps-table")).to_be_visible()
        above = await page.evaluate(
            """() => {
                const backup = document.querySelector('[data-testid="backup-panel"]');
                const device = document.querySelector('[data-testid="diagnostics-device-card"]');
                return backup.getBoundingClientRect().bottom <= device.getBoundingClientRect().top;
            }"""
        )
        assert above, "the backup is above the device section"
        password = panel.get_by_test_id("backup-password")
        again = panel.get_by_test_id("backup-password-again")
        await password.fill("test-backup-pass")
        await again.fill("test-backup-other")
        await panel.get_by_test_id("backup-create").click()
        await expect(panel.get_by_test_id("backup-status")).to_have_text("Hasła się różnią.")
        await expect(again).to_have_attribute("aria-invalid", "true")

        await again.fill("test-backup-pass")
        await panel.get_by_test_id("backup-create").click()
        await expect(panel.get_by_test_id("backup-status")).to_contain_text(
            "Kopia gotowa", timeout=15_000
        )
        await expect(password).to_have_value("")
        link = panel.get_by_test_id("backup-download")
        await expect(link).to_have_count(1)
        await expect(link).to_be_focused()
        async with page.expect_download() as waiting:
            await link.click()
        download = await waiting.value
        assert download.suggested_filename.startswith("gateway-backup-")
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
    finally:
        await context.close()


async def test_a_changed_dp_set_is_shown_on_the_device_and_accepted(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    core = server.core
    baseline = core.dp_watch.baseline("ac-1")
    assert baseline is not None
    full = dict.fromkeys(baseline.dps, 0)
    for _ in range(BASELINE_READS):
        core._observe_status("ac-1", full, baseline.protocol_version)
    updated = {dp: 0 for dp in baseline.dps if dp != "2"} | {"140": 0}
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/device/ac-1")
        notice = page.get_by_test_id("dp-change")
        await expect(page.get_by_test_id("detail-hero")).to_be_visible()
        await expect(notice).to_be_hidden()
        for _ in range(MISSING_READS):
            core._observe_status("ac-1", updated, baseline.protocol_version)
        await expect(notice).to_be_visible(timeout=10_000)
        await expect(notice).to_contain_text("Brakujące DP: 2")
        await expect(notice).to_contain_text("Nowe DP: 140")
        await expect(notice.get_by_test_id("dp-change-verify")).to_have_attribute(
            "href", "#/diagnostics/ac-1/capture/verify"
        )
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
        await notice.get_by_test_id("dp-change-accept").click()
        await expect(notice).to_be_hidden(timeout=10_000)
        assert core.dp_watch.change("ac-1") is None
    finally:
        await context.close()


async def test_device_health_check_new_key_and_journal(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    secrets = (make_test_secret(), make_test_secret())
    await server.core.add_device(
        NewDevice("ac-panel", "Panel unit", "test-sim-ac", "192.0.2.50", *secrets)
    )
    context, page = await new_page(browser)
    try:
        await login(page, server)
        # A gateway.yaml device: the key is changed in the files, not here.
        await page.goto(server.url + "#/diagnostics/ac-1/health")
        await expect(page.get_by_test_id("health-journal-table")).to_be_visible(timeout=10_000)
        await expect(page.get_by_test_id("health-update")).to_have_count(0)
        await expect(page.get_by_text("gateway.yaml i .env")).to_be_visible()

        # The connection check answers with the reading time.
        await page.get_by_test_id("health-check").click()
        result = page.get_by_test_id("health-check-result")
        await expect(result).to_contain_text("Klimatyzator odpowiada", timeout=10_000)

        # The journal: range, a kind filter and the export link follow the choice.
        await page.get_by_test_id("health-journal-range").select_option("1")
        export = page.get_by_test_id("health-journal-export")
        await page.get_by_test_id("health-kind-dp").uncheck()
        await expect(export).to_have_attribute(
            "href", re.compile(r"kinds=command,state,connection,room$")
        )
        query = parse_qs(urlsplit(await export.get_attribute("href") or "").query)
        assert int(query["to"][0]) - int(query["from"][0]) == 3600
        assert "dp" not in query["kinds"][0].split(",")
        await page.get_by_test_id("health-journal-refresh").click()
        await page.get_by_test_id("health-comparison-refresh").click()
        await expect(page.get_by_test_id("health-fields")).to_be_visible()

        # A panel device: the dialog asks for something, then saves a new address.
        await page.goto(server.url + "#/diagnostics/ac-panel/health")
        update = page.get_by_test_id("health-update")
        await expect(update).to_be_visible(timeout=10_000)
        await update.click()
        dialog = page.get_by_test_id("health-update-dialog")
        await expect(dialog).to_be_visible()
        key = dialog.get_by_test_id("health-local_key")
        await expect(key).to_have_attribute("type", "password")
        await dialog.get_by_test_id("health-update-dialog-confirm").click()
        await expect(
            dialog.get_by_text("Wpisz nowy klucz, identyfikator albo adres.")
        ).to_be_visible()
        await dialog.get_by_test_id("health-address").fill("192.0.2.51")
        await dialog.get_by_test_id("health-update-dialog-confirm").click()
        await expect(dialog).to_be_hidden(timeout=10_000)
        config = next(d for d in server.core.list_devices() if d.device_id == "ac-panel")
        assert config.address == "192.0.2.51"
        content = await page.content()
        assert all(secret not in content for secret in secrets)
    finally:
        await context.close()


async def test_diagnostics_switch_device_and_download_the_bundle(
    browser: Browser, panel_server: PanelServerFactory, tmp_path: Path
) -> None:
    server = await panel_server(mode="protected", names=["Living room", "Bedroom"])
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/diagnostics")
        first = page.get_by_test_id("diagnostics-device-ac-1")
        second = page.get_by_test_id("diagnostics-device-ac-2")
        await expect(first).to_have_attribute("aria-checked", "true", timeout=10_000)
        await first.focus()
        await page.keyboard.press("ArrowRight")
        await expect(second).to_have_attribute("aria-checked", "true")
        await expect(second).to_be_focused()
        await expect(first).to_have_attribute("aria-checked", "false")
        await expect(page.get_by_test_id("diagnostics-tools")).to_contain_text("Bedroom")
        await expect(page.get_by_test_id("diagnostics-health")).to_have_attribute(
            "href", "#/diagnostics/ac-2/health"
        )
        await page.keyboard.press("ArrowLeft")
        await expect(first).to_have_attribute("aria-checked", "true")
        await second.click()
        await expect(second).to_have_attribute("aria-checked", "true")
        async with page.expect_download() as waiting:
            await page.get_by_test_id("diagnostics-bundle").click()
        download = await waiting.value
        path = tmp_path / "bundle.zip"
        await download.save_as(path)
        with zipfile.ZipFile(path) as bundle:
            assert {"README.txt", "status.json", "devices.json"} <= set(bundle.namelist())
    finally:
        await context.close()


async def test_the_thermostat_gives_way_to_the_user_and_is_resumed(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / "profiles" / "test-sim-ac.yaml").read_text(encoding="utf-8")
    head, mode = text.split("  mode:\n", 1)
    mode = mode.replace("writable: false", "writable: true", 1)
    mode = mode.replace("confidence: hypothesis", "confidence: device_schema", 1)
    profile = f"{head}  mode:\n{mode}".replace("test-sim-ac", "test-room-ac")
    server = await panel_server(
        mode="protected", profile="test-room-ac", profiles={"test-room-ac": profile}
    )
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        form = page.get_by_test_id("settings-room")
        await form.get_by_label("Numer kanału termometru").fill("1234")
        await form.get_by_role("checkbox", name="Steruj klimatyzatorem").check()
        await form.get_by_test_id("settings-room-save").click()
        await expect(page.get_by_test_id("settings-status")).to_contain_text("Termometr zapisany")
        server.core.report_room_reading(
            "ac-1", {"access": "authorized", "temperature": 18.0, "age_s": 0}
        )
        await server.core._run_thermostat("ac-1")

        await page.goto(server.url + "#/device/ac-1")
        badge = page.get_by_test_id("room-badge")
        await expect(badge).to_have_text("grzeje")
        await expect(page.get_by_test_id("room-card")).to_contain_text("27,0 °C")
        await expect(page.get_by_test_id("room-resume")).to_be_hidden()
        await server.core.submit_command("ac-1", {"target_temperature": 20}, source="panel")
        await expect(badge).to_have_text("wstrzymany")
        await expect(page.get_by_test_id("room-reason")).to_contain_text("poza termostatem")
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
        await page.get_by_test_id("room-resume").click()
        await expect(badge).to_have_text("grzeje")
    finally:
        await context.close()


async def test_a_room_thermometer_shows_what_the_gateway_would_do(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        form = page.get_by_test_id("settings-room")
        status = page.get_by_test_id("settings-status")
        await expect(form.get_by_test_id("settings-room-remove")).to_be_hidden()
        await form.get_by_test_id("settings-room-save").click()
        await expect(status).to_contain_text("numer kanału")
        channel = form.get_by_label("Numer kanału termometru")
        await expect(channel).to_have_attribute("aria-invalid", "true")
        await channel.fill("1234")
        await form.get_by_role("button", name="Grzej poniżej: mniej").click()
        await expect(form.get_by_test_id("settings-room-start")).to_have_text("18,5 °C")
        await expect(form.get_by_test_id("settings-room-summary")).to_contain_text("26,0 °C")
        await form.get_by_test_id("settings-room-save").click()
        await expect(status).to_contain_text("Termometr zapisany")
        assert server.core.room_sensors() == [
            {"device_id": "ac-1", "channel_id": 1234, "via": "server"}
        ]

        await page.goto(server.url + "#/device/ac-1")
        card = page.get_by_test_id("room-card")
        badge = card.get_by_test_id("room-badge")
        await expect(badge).to_have_text("czeka na odczyt")
        for access, temperature, text in (
            ("pending_approval", None, "brak odczytu"),
            ("authorized", 18.0, "grzałaby"),
            ("authorized", 22.5, "wyłączyłaby"),
        ):
            server.core.report_room_reading(
                "ac-1",
                {"access": access, "temperature": temperature, "age_s": 0 if temperature else None},
            )
            await expect(badge).to_have_text(text)
        await expect(card.get_by_test_id("room-temperature")).to_have_text("22,5 °C")
        await expect(card).to_contain_text("nie steruje klimatyzatorem")

        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        await expect(channel).to_have_value("1234")
        await expect(form.get_by_test_id("settings-room-state")).to_contain_text("22,5 °C")
        await form.get_by_role("radio", name="Chłodzenie").click()
        await expect(form.get_by_test_id("settings-room-start")).to_have_text("26,0 °C")
        await expect(form.get_by_test_id("settings-room-summary")).to_contain_text("20,0 °C")
        await form.get_by_test_id("settings-room-save").click()
        await expect(status).to_have_text("Termometr zapisany.")
        saved = server.core.device_settings.room_sensor("ac-1")
        assert saved is not None
        assert (saved.mode, saved.start_at, saved.stop_at) == ("cool", 26.0, 24.0)
        await form.get_by_test_id("settings-room-remove").click()
        await expect(status).to_contain_text("Termometr usunięty")
        await page.goto(server.url + "#/device/ac-1")
        await expect(page.get_by_test_id("detail-hero")).to_be_visible()
        await expect(card).to_be_hidden()
    finally:
        await context.close()


WEEK_SCHEDULE = {
    "enabled": True,
    "programs": [
        {"id": 1, "mode": "heat", "heat": 21.0, "cool": None},
        {"id": 2, "mode": "heat", "heat": 23.0, "cool": None},
    ],
    "days": ["12" * 48] * 7,  # a change every 15 minutes: there is always a next one
}


async def test_tile_schedule_line_and_history_controls(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected", names=["Living room", "Bedroom", "Office"])
    server.core.report_schedule("ac-1", WEEK_SCHEDULE)
    assert server.core.record_history_sample() > 0
    await server.core.flush_history()
    context, page = await new_page(browser)

    async def broken(route: Route) -> None:
        await route.fulfill(status=500, json={"code": "internal_error", "message": "x"})

    try:
        # Office's schedule cannot be read: its tile simply has no schedule line.
        await page.route("**/api/v1/devices/ac-3/schedule", broken)
        await login(page, server)
        tiles = page.get_by_test_id("device-tile")
        living = tiles.filter(has_text="Living room")
        await expect(living.get_by_test_id("tile-next")).to_be_visible(timeout=10_000)
        await expect(living.get_by_test_id("tile-next")).to_contain_text(re.compile(r"2[13]"))
        await expect(tiles.filter(has_text="Bedroom").get_by_test_id("tile-next")).to_be_hidden()
        await expect(tiles.filter(has_text="Office").get_by_test_id("tile-next")).to_be_hidden()

        await page.goto(server.url + "#/device/ac-1")
        window = page.get_by_test_id("history-window")
        await expect(page.get_by_test_id("history-chart")).to_be_visible(timeout=10_000)
        await expect(page.get_by_test_id("history-view-energy")).to_be_hidden()  # no meter
        day = await window.text_content()
        week = page.get_by_test_id("history-range-7d")
        await week.click()
        await expect(week).to_have_attribute("aria-pressed", "true")
        await expect(page.get_by_test_id("history-range-24h")).to_have_attribute(
            "aria-pressed", "false"
        )
        await expect(window).not_to_have_text(day or "")
        whole_week = await window.text_content()
        await page.get_by_test_id("history-zoom-in").click()
        await expect(window).not_to_have_text(whole_week or "")
        await page.get_by_test_id("history-reset").click()
        await expect(window).to_have_text(whole_week or "")
        plots = page.get_by_test_id("history-plots")
        await plots.focus()
        await page.keyboard.press("+")
        await expect(window).not_to_have_text(whole_week or "")
        await page.keyboard.press("Home")
        await expect(window).to_have_text(whole_week or "")
        await expect(page.get_by_test_id("history-export")).to_have_attribute(
            "href", re.compile(r"/api/v1/devices/ac-1/history/export\?")
        )
    finally:
        await context.close()


async def test_new_device_wizard_switches_a_diagnostic_device_to_a_profile(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    secrets = (make_test_secret(), make_test_secret())
    await server.core.add_device(
        NewDevice("ac-new", "New unit", "diagnostic-only", "192.0.2.60", *secrets)
    )
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/new-device/ac-new")
        await expect(page.get_by_test_id("newdev-checklist")).to_be_visible(timeout=15_000)
        await expect(page.get_by_text("Najpierw zakończ sesję odkrywania funkcji.")).to_be_visible()
        await expect(page.get_by_test_id("newdev-verify-write")).to_have_count(0)
        use = page.get_by_test_id("newdev-use-test-sim-ac")
        await expect(use).to_be_visible(timeout=15_000)

        # Cancel first: nothing changes; then switch for real.
        await use.click()
        dialog = page.get_by_test_id("newdev-switch-dialog")
        await expect(dialog).to_contain_text("test-sim-ac")
        await dialog.get_by_test_id("newdev-switch-dialog-cancel").click()
        await expect(dialog).to_be_hidden()
        await expect(use).to_be_focused()
        assert (
            next(d for d in server.core.list_devices() if d.device_id == "ac-new").profile_id
            == "diagnostic-only"
        )
        await use.click()
        await dialog.get_by_test_id("newdev-switch-dialog-confirm").click()
        await expect(dialog).to_be_hidden(timeout=10_000)
        await expect(page.get_by_test_id("newdev-verify-write")).to_be_visible(timeout=15_000)
        assert (
            next(d for d in server.core.list_devices() if d.device_id == "ac-new").profile_id
            == "test-sim-ac"
        )
    finally:
        await context.close()


async def test_more_languages_make_a_list_and_missing_texts_are_english(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    """Two more, unfinished languages: a row in languages.js and one file is enough."""
    rows = "".join(
        f'{{ code: "{code}", name: "{name}", locale: "{locale}", complete: false }},'
        for code, name, locale in (("de", "Deutsch", "de-DE"), ("uk", "Українська", "uk-UA"))
    )
    source = (STATIC_DIR / "js/services/languages.js").read_text(encoding="utf-8")
    assert source.count("\n]);") == 1

    async def languages(route: Route) -> None:
        body = source.replace("\n]);", f"\n{rows}]);")
        await route.fulfill(content_type="text/javascript", body=body)

    async def german(route: Route) -> None:
        await route.fulfill(json={"nav.tiles": "Steuerung"})

    server = await panel_server(mode="open")
    for width in (1280, 390):
        context, page = await new_page(browser, lang="pl", width=width)
        try:
            await context.route("**/js/services/languages.js", languages)
            await context.route("**/i18n/de.json", german)
            await page.goto(server.url)
            await wait_live(page)
            nav = page.locator("nav:visible")
            await expect(nav.first).to_contain_text("Sterowanie")
            if width == 390:
                await page.get_by_test_id("more-button").click()
            choice = page.get_by_test_id("pref-lang")
            await expect(choice.locator("option")).to_have_text(
                ["Polski", "English", "Deutsch", "Українська"]
            )
            await choice.select_option("de")
            await expect(nav.first).to_contain_text("Steuerung")
            await expect(nav.first).to_contain_text("Status")
            await expect(page.get_by_test_id("pref-lang")).to_have_value("de")
            assert await page.evaluate("document.documentElement.lang") == "de"
            assert await page.evaluate(
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
            )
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


async def test_only_the_hypotheses_are_checked_from_the_wizard(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(
        mode="protected", profile=HYPOTHESES_ID, profiles={HYPOTHESES_ID: HYPOTHESES}
    )
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/diagnostics/ac-1/capture")
        card = page.get_by_test_id("capture-hypotheses")
        await expect(card).to_be_visible(timeout=10_000)
        await expect(card.get_by_test_id("capture-hypotheses-steps")).to_have_text("tryb snu")
        watch = card.get_by_test_id("capture-hypotheses-watch")
        await expect(watch).to_contain_text("kod błędu")
        await expect(watch).to_contain_text("DP 20")
        await expect(card.get_by_test_id("capture-hypotheses-dps")).to_have_attribute(
            "href", "#/diagnostics"
        )
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []
        # Another mode: the card is only for discover.
        await page.get_by_test_id("capture-mode-verify").check()
        await expect(card).to_have_count(0)
        await page.get_by_test_id("capture-mode-discover").check()
        await page.get_by_test_id("capture-hypotheses-start").click()
        await expect(page.get_by_test_id("capture-step-counter")).to_have_text("Krok 0 z 2")
        await page.get_by_test_id("capture-abort").click()
        await page.get_by_test_id("capture-abort-dialog-confirm").click()
        await expect(page.get_by_test_id("capture-summary")).to_be_attached(timeout=10_000)
    finally:
        await context.close()


async def test_device_settings_pause_and_connect_again(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    server = await panel_server(mode="protected")
    context, page = await new_page(browser)
    try:
        await login(page, server)
        await page.goto(server.url + "#/devices")
        await page.get_by_test_id("device-settings-button").first.click()
        pause = page.get_by_test_id("settings-pause")
        state = pause.get_by_test_id("settings-pause-state")
        await expect(state).to_contain_text("Nie wstrzymano.")
        await expect(pause.get_by_test_id("settings-resume")).to_be_hidden()

        await pause.get_by_role("button", name="30 min").click()
        await expect(state).to_contain_text("Wstrzymane do")
        assert server.core.connection_states()["ac-1"] == "disabled"
        blocking = [v for v in await run_axe(page, axe_source()) if v["impact"] in BLOCKING]
        assert blocking == []

        await pause.get_by_test_id("settings-resume").click()
        await expect(state).to_contain_text("Nie wstrzymano.")
        await expect(page.get_by_test_id("settings-status")).to_contain_text("łączy się ponownie")
    finally:
        await context.close()


# The simulated device with a writable mode (DP "4" is in SIMULATED_SCHEMA),
# so TV mode shows its mode buttons.
TV_PROFILE_ID = "test-sim-tv"
TV_PROFILE = (
    (Path(__file__).parents[2] / "profiles" / "test-sim-ac.yaml")
    .read_text(encoding="utf-8")
    .replace("id: test-sim-ac", f"id: {TV_PROFILE_ID}")
    .replace("    type: enum\n    writable: false\n", "    type: enum\n    writable: true\n")
    .replace("    confidence: hypothesis\n", "    confidence: device_schema\n")
)


async def test_tv_mode_is_driven_by_the_remote_alone(
    browser: Browser, panel_server: PanelServerFactory
) -> None:
    """TV mode (#/tv): D-pad = arrows, OK = Enter, +/- = temperature, Back = Escape."""
    assert "writable: true\n    values:" in TV_PROFILE
    server = await panel_server(
        mode="open",
        names=["Living room", "Bedroom"],
        profile=TV_PROFILE_ID,
        profiles={TV_PROFILE_ID: TV_PROFILE},
    )
    turn_on(server)
    context, page = await new_page(browser, width=1920)
    await page.set_viewport_size({"width": 1920, "height": 1080})
    try:
        await page.goto(server.url)
        await wait_live(page)
        await expect(page.get_by_test_id("tv-link")).to_have_attribute("href", "#/tv")
        await page.goto(server.url + "#/tv")
        await expect(page.get_by_test_id("tv-screen")).to_be_visible()
        await expect(page.get_by_test_id("banner-no-password")).to_have_count(0)
        await expect(page.locator("nav")).to_have_count(0)
        cards = page.get_by_test_id("tv-card")
        await expect(cards).to_have_count(2)
        first, second = cards.nth(0), cards.nth(1)
        power = first.get_by_test_id("tv-power")
        await expect(power).to_be_focused()
        keyboard = page.keyboard
        await keyboard.press("ArrowRight")
        await expect(first.get_by_test_id("tv-temp-down")).to_be_focused()
        await keyboard.press("ArrowRight")
        await expect(first.get_by_test_id("tv-temp-up")).to_be_focused()
        await keyboard.press("ArrowRight")
        await expect(second.get_by_test_id("tv-power")).to_be_focused()
        await keyboard.press("ArrowLeft")
        await expect(first.get_by_test_id("tv-temp-up")).to_be_focused()

        target = first.get_by_test_id("tv-target")
        await expect(target).to_have_text(re.compile(r"^\d+ °C$"))
        start = int((await target.inner_text()).split()[0])
        key, sign = ("-", -1) if start >= 24 else ("+", 1)
        await keyboard.press(key)
        await keyboard.press(key)
        await expect(target).to_have_text(f"{start + 2 * sign} °C")
        await keyboard.press("Enter")  # OK on + presses it
        await expect(target).to_have_text(f"{start + 2 * sign + 1} °C")
        await expect(first.locator(".temp-control .pending-note")).to_be_hidden(timeout=10_000)
        await expect(target).to_have_text(f"{start + 2 * sign + 1} °C")

        await keyboard.press("ArrowLeft")
        await keyboard.press("ArrowLeft")
        await expect(power).to_be_focused()
        was = await power.get_attribute("aria-pressed")
        now = "false" if was == "true" else "true"
        await keyboard.press("Enter")
        await expect(power).to_have_attribute("aria-pressed", now)
        await expect(power).not_to_have_class(re.compile("is-pending"), timeout=10_000)
        await expect(power).to_have_attribute("aria-pressed", now)
        await expect(first).to_have_attribute("data-power", "on" if now == "true" else "off")

        await keyboard.press("ArrowDown")
        chosen = first.locator(".tv-mode:focus")
        await expect(chosen).to_have_count(1)
        if await chosen.get_attribute("aria-pressed") == "true":
            await keyboard.press("ArrowRight")
        chosen = first.locator(".tv-mode:focus")
        await expect(chosen).to_have_attribute("aria-pressed", "false")
        value = await chosen.get_attribute("data-value")
        await keyboard.press("Enter")
        await expect(first.locator(f'.tv-mode[data-value="{value}"]')).to_have_attribute(
            "aria-pressed", "true"
        )
        names = {"cool": "Chłodzenie", "heat": "Grzanie", "dry": "Osuszanie", "fan": "Wentylator"}
        await expect(first.get_by_test_id("tv-mode")).to_contain_text(
            names.get(value or "", "Auto")
        )
        await expect(first.locator(".tv-mode.is-pending")).to_have_count(0, timeout=10_000)
        await expect(first.locator(f'.tv-mode[data-value="{value}"]')).to_have_attribute(
            "aria-pressed", "true"
        )

        await keyboard.press("ArrowUp")
        await expect(first.locator(".tv-controls button:focus")).to_have_count(1)
        await keyboard.press("ArrowUp")
        await expect(page.get_by_test_id("tv-exit")).to_be_focused()
        await keyboard.press("ArrowDown")
        await expect(page.locator(".tv-card button:focus")).to_have_count(1)
        await keyboard.press("Escape")
        await expect(page.get_by_test_id("device-grid")).to_be_visible()
        assert page.url.endswith("#/")
    finally:
        await context.close()
