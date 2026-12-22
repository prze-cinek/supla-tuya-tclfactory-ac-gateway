"""Middleware of the panel through the whole chain (plan Step 7; S1, S3, S6, S8, S9, S13, S16).

Every request goes through ``build_app`` with the real core on the fake
transport: modes, CSRF, sessions, headers, limits and redaction.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import pytest
from core.conftest import wait_for

from gateway.panel import auth as auth_module
from gateway.panel.routes import API_ROUTES, PASSWORD_ONLY
from gateway.panel.tokens import COOKIE_NAME
from panel.conftest import DEVICE_ID, Harness, PanelFactory

CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


def _path(path: str) -> str:
    return "/api/v1" + path.replace("{id}", DEVICE_ID).replace(
        "{capture_id}", "00000000-0000-4000-8000-000000000000"
    ).replace("{name}", "gateway-backup-20261218-120000.gwbk")


async def _call(harness: Harness, method: str, path: str) -> int:
    response = await harness.client.request(
        method, path, headers=harness.csrf(), json={} if method == "POST" else None
    )
    return response.status


# --- modes (S1, BR2.1, BR2.2) ---------------------------------------------------------


async def test_open_mode_blocks_s5_to_s7_and_hides_auth(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    for method, path in sorted(PASSWORD_ONLY):
        response = await harness.client.request(
            method, _path(path), headers=harness.csrf(), json={}
        )
        assert response.status == 403, (method, path)
        assert (await response.json())["code"] == "password_required"
    for _method, path, _ in API_ROUTES:
        if path.startswith("/auth/"):
            response = await harness.post(_path(path), {})
            assert (response.status, (await response.json())["code"]) == (404, "not_found")
    assert (await harness.client.get("/api/v1/status")).status == 200
    assert (await harness.client.get("/api/v1/devices")).status == 200


@pytest.mark.parametrize(
    ("query", "status"),
    [("", 200), (f"?raw_device={DEVICE_ID}", 403), ("?raw_device=", 403)],
)
async def test_open_mode_events_and_raw_device(
    make_panel: PanelFactory, query: str, status: int
) -> None:
    harness = await make_panel(mode="open")
    response = await harness.client.get("/events" + query)
    assert response.status == status
    response.close()


async def test_misconfigured_mode_answers_503_for_every_api_route(
    make_panel: PanelFactory,
) -> None:
    harness = await make_panel(mode="misconfigured")
    for method, path, _ in API_ROUTES:
        assert await _call(harness, method, _path(path)) == 503, (method, path)
    response = await harness.client.get("/events")
    assert (response.status, (await response.json())["code"]) == (503, "password_invalid")


async def test_protected_mode_needs_a_session_except_for_the_login(
    make_panel: PanelFactory,
) -> None:
    harness = await make_panel()
    for method, path, _ in API_ROUTES:
        if (method, path) == ("POST", "/auth/login"):
            continue
        assert await _call(harness, method, _path(path)) == 401, (method, path)
    assert (await harness.client.get("/events")).status == 401
    token = (await harness.login())["token"]
    assert (await harness.client.get("/api/v1/status")).status == 200
    harness.client.session.cookie_jar.clear()
    assert (await harness.client.get("/api/v1/status")).status == 401
    bearer = {"Authorization": f"Bearer {token}"}
    assert (await harness.client.get("/api/v1/status", headers=bearer)).status == 200
    wrong = {"Authorization": "Bearer nope"}
    assert (await harness.client.get("/api/v1/status", headers=wrong)).status == 401


# --- login, refresh and logout (S3, S4, S5) -------------------------------------------


async def test_login_sets_the_cookie_and_wrong_password_waits_one_second(
    make_panel: PanelFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    harness = await make_panel()
    harness.context.login_delay_s = 1.0
    body = await harness.login()
    assert set(body) == {"token", "expires_at"}
    cookie = harness.client.session.cookie_jar.filter_cookies(harness.client.make_url("/"))
    assert COOKIE_NAME in cookie
    task = asyncio.ensure_future(harness.post("/api/v1/auth/login", {"password": "test-ac-bad"}))
    await wait_for(lambda: len(harness.context.failed_logins) == 1)
    await asyncio.sleep(0.02)
    assert not task.done()
    harness.setup.clock.advance(1.0)
    response = await task
    assert (response.status, (await response.json())["code"]) == (401, "unauthorized")
    assert "panel login failed remote=127.0.0.1 attempts=1" in caplog.text
    assert "test-ac-bad" not in caplog.text
    bad_body = await harness.client.post(
        "/api/v1/auth/login", json={"password": 7}, headers=harness.csrf()
    )
    assert bad_body.status == 422


async def test_third_parallel_login_gets_busy_and_slots_come_back(
    make_panel: PanelFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = await make_panel()
    release = asyncio.Event()

    async def slow(function: Any, value: bytes) -> bool:
        await release.wait()
        return bool(function(value))

    harness.context.auth.run_scrypt = slow
    first = asyncio.ensure_future(harness.login())
    second = asyncio.ensure_future(harness.login())
    await wait_for(lambda: harness.context.gate.free == 0)
    third = await harness.post("/api/v1/auth/login", {"password": "x"})
    assert (third.status, third.headers["Retry-After"]) == (429, "1")
    assert (await third.json())["code"] == "busy"
    release.set()
    await asyncio.gather(first, second)
    assert harness.context.gate.free == 2

    def broken(*_: Any) -> bytes:
        raise RuntimeError("pool gone")

    harness.context.auth.run_scrypt = harness.context.executors.run_scrypt
    monkeypatch.setattr(auth_module, "scrypt_digest", broken)
    failed = await harness.post("/api/v1/auth/login", {"password": "x"})
    assert (failed.status, (await failed.json())["code"]) == (500, "internal_error")
    assert harness.context.gate.free == 2


async def test_refresh_keeps_the_sid_and_logout_ends_every_copy(
    make_panel: PanelFactory,
) -> None:
    harness = await make_panel()
    first = (await harness.login())["token"]
    harness.setup.clock.advance(60)
    refreshed = await harness.post("/api/v1/auth/refresh")
    assert refreshed.status == 200
    second = (await refreshed.json())["token"]
    tokens = harness.context.tokens
    assert tokens is not None
    session_a, session_b = tokens.verify(first), tokens.verify(second)
    assert session_a is not None and session_b is not None
    assert session_a.sid == session_b.sid and session_b.expires_at > session_a.expires_at
    logout = await harness.post("/api/v1/auth/logout")
    assert logout.status == 204
    assert logout.cookies[COOKIE_NAME]["max-age"] == "0"
    for token in (first, second):
        answer = await harness.client.get(
            "/api/v1/status", headers={"Authorization": f"Bearer {token}"}
        )
        assert answer.status == 401


# --- CSRF and Origin (S6, S19) --------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 403),
        ({"X-Requested-With": "other"}, 403),
        ({"Origin": None}, 403),
        ({"Origin": "http://evil.test"}, 403),
        ({"Origin": "null"}, 403),
        ({"Origin": "https://127.0.0.1:{port}"}, 403),
        ({"Origin": "http://127.0.0.1:1"}, 403),
        ({"Origin": "http://127.0.0.1:{port}"}, 202),
    ],
)
async def test_csrf_matrix_on_a_command(
    make_panel: PanelFactory, headers: dict[str, Any], status: int
) -> None:
    harness = await make_panel(mode="open")
    sent = harness.csrf()
    for name, value in headers.items():
        if value is None:
            sent.pop(name)
        else:
            sent[name] = value.replace("{port}", str(harness.client.port))
    if headers == {}:
        sent.pop("X-Requested-With")
    response = await harness.client.post(
        f"/api/v1/devices/{DEVICE_ID}/commands",
        json={"changes": {"power": True}},
        headers=sent,
    )
    assert response.status == status
    if status == 403:
        assert (await response.json())["code"] == "forbidden_origin"


async def test_public_origin_behind_a_proxy_gives_a_secure_cookie(
    make_panel: PanelFactory,
) -> None:
    harness = await make_panel(public_origin="https://panel.lan")
    proxied = {
        "Origin": "https://panel.lan",
        "Host": "127.0.0.1:9040",
        "X-Forwarded-Proto": "https",
    }
    response = await harness.client.post(
        "/api/v1/auth/login",
        json={"password": harness.setup.panel_password},
        headers=harness.csrf(**proxied),
    )
    assert response.status == 200
    assert response.cookies[COOKIE_NAME]["secure"]
    plain = await make_panel()
    refused = await plain.client.post(
        "/api/v1/auth/login",
        json={"password": harness.setup.panel_password},
        headers=plain.csrf(**proxied),
    )
    assert refused.status == 403
    direct = await plain.client.post(
        "/api/v1/auth/login",
        json={"password": harness.setup.panel_password},
        headers=plain.csrf(**{"X-Forwarded-Proto": "https"}),
    )
    assert direct.status == 200 and not direct.cookies[COOKIE_NAME]["secure"]
    http_public = await make_panel(public_origin="http://panel.lan")
    answer = await http_public.client.post(
        "/api/v1/auth/login",
        json={"password": harness.setup.panel_password},
        headers=http_public.csrf(Origin="http://panel.lan"),
    )
    assert answer.status == 200 and not answer.cookies[COOKIE_NAME]["secure"]


# --- unmatched routes, headers and bodies (S8, S9, S13) ---------------------------------


async def test_unmatched_routes_pass_the_chain_and_log_unmatched(
    make_panel: PanelFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="gateway.panel")
    for mode in ("open", "protected"):
        harness = await make_panel(mode=mode)
        if mode == "protected":
            await harness.login()
        missing = await harness.client.get("/nie-ma")
        assert (missing.status, (await missing.json())["code"]) == (404, "not_found")
        assert missing.headers["Content-Security-Policy"] == CSP
        for method in ("OPTIONS", "PUT"):
            response = await harness.client.request(method, "/api/v1/status")
            assert response.status == 405
            assert "Access-Control-Allow-Origin" not in response.headers
    assert caplog.text.count("route=<unmatched>") == 6
    assert "internal_error" not in caplog.text and "ERROR" not in caplog.text


async def test_security_headers_on_api_events_and_errors(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    for path in ("/api/v1/status", "/api/v1/devices/none", "/events"):
        response = await harness.client.get(path)
        assert response.headers["Content-Security-Policy"] == CSP
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert response.headers["Cache-Control"] == "no-store"
        assert "Strict-Transport-Security" not in response.headers
        response.close()


async def test_body_limits_and_types(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    url = f"/api/v1/devices/{DEVICE_ID}/commands"
    large = await harness.client.post(
        url,
        data=b"{" + b" " * (65 * 1024) + b"}",
        headers=harness.csrf(**{"Content-Type": "application/json"}),
    )
    assert (large.status, (await large.json())["code"]) == (413, "payload_too_large")
    text = await harness.client.post(url, data="x", headers=harness.csrf())
    assert text.status == 415
    broken = await harness.client.post(
        url, data=b"{nope", headers=harness.csrf(**{"Content-Type": "application/json"})
    )
    assert broken.status == 422
    listed = await harness.client.post(url, json=[1], headers=harness.csrf())
    assert listed.status == 422


async def test_unexpected_exception_is_500_without_details(
    make_panel: PanelFactory, caplog: pytest.LogCaptureFixture
) -> None:
    harness = await make_panel(mode="open")

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("secret detail test-ac-0001")

    harness.core.snapshot = broken
    try:
        response = await harness.client.get("/api/v1/devices")
        body = await response.json()
        assert (response.status, body["code"]) == (500, "internal_error")
        assert "test-ac-0001" not in str(body) and "test-ac-0001" not in caplog.text
        assert "class=RuntimeError request_id=" in caplog.text
        assert (await harness.client.get("/api/v1/status")).status == 200
    finally:
        del harness.core.snapshot


async def test_known_secrets_never_leave_in_answers_or_logs(
    make_panel: PanelFactory, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.DEBUG)
    harness = await make_panel()
    key = harness.setup.jwt_key_path.read_bytes().hex()
    harness.setup.redaction.add(key)
    secrets = [
        harness.setup.panel_password,
        key,
        harness.setup.environ["TEST_LIVING_DEVICE_ID"],
        harness.setup.environ["TEST_LIVING_LOCAL_KEY"],
    ]
    await harness.login()
    texts = []
    for path in ("/api/v1/status", "/api/v1/devices", f"/api/v1/diagnostics/{DEVICE_ID}/dps"):
        texts.append(await (await harness.client.get(path)).text())
    texts.append(await (await harness.post("/api/v1/devices", {"id": "x"})).text())
    for text in [*texts, caplog.text]:
        for secret in secrets:
            assert secret not in text


# --- DNS rebinding in the open mode -------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("192.0.2.5:9040", 200),
        ("[2001:db8::5]:9040", 200),
        ("localhost:9040", 200),
        ("nas:9040", 200),
        ("NAS.local", 200),
        ("gateway.home.arpa", 200),
        ("panel.example.com", 200),  # the public origin of a reverse proxy
        ("rebind.example.net:9040", 403),
        ("local.example.net", 403),
        ("192.0.2.5.example.net", 403),
        ("nas.local.", 403),
        ("not a host", 403),
    ],
)
async def test_open_mode_serves_only_local_names(
    make_panel: PanelFactory, host: str, status: int
) -> None:
    harness = await make_panel(mode="open", public_origin="https://panel.example.com")
    for path in ("/api/v1/status", "/events"):
        response = await harness.client.get(path, headers={"Host": host})
        assert response.status == status, path
        if status == 403:
            assert (await response.json())["code"] == "forbidden_origin"
        response.close()


async def test_a_command_through_a_rebound_name_is_refused(make_panel: PanelFactory) -> None:
    harness = await make_panel(mode="open")
    response = await harness.client.post(
        f"/api/v1/devices/{DEVICE_ID}/commands",
        json={"changes": {"power": True}},
        headers=harness.csrf(Origin="http://rebind.example.net", Host="rebind.example.net"),
    )
    assert response.status == 403


async def test_a_panel_with_a_password_keeps_any_name(panel: Harness) -> None:
    headers = {"Host": "panel.example.net"}
    response = await panel.client.get("/api/v1/status", headers=headers)
    assert response.status == 401  # asks for the login, as before
