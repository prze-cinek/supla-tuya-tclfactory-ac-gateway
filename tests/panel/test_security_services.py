"""Panel security services (plan Step 7; S1-S5, S16, S19, BR1.1-BR1.9, NFR3.2-NFR3.8, NFR3.23).

The password, the JWT key and every token here are generated test values.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import jwt
import pytest
from aiohttp import web
from core.conftest import FakeClock

from gateway.observability.redaction import RedactionList
from gateway.panel import auth as auth_module
from gateway.panel.auth import (
    FailedLoginLog,
    LoginGate,
    PanelAuth,
    PanelMode,
    Verifier,
    password_version,
)
from gateway.panel.executors import PanelExecutors
from gateway.panel.ratelimit import CommandRateLimiter
from gateway.panel.secrets import (
    PR_GET_DUMPABLE,
    PasswordInput,
    make_process_undumpable,
    read_password_file,
    take_panel_password,
)
from gateway.panel.settings import Origin, PublicOrigins, parse_origin
from gateway.panel.tokens import (
    COOKIE_NAME,
    TOKEN_LIFETIME_S,
    CookiePolicy,
    IssuedToken,
    JwtKeyStore,
    RevocationList,
    TokenService,
)
from gateway.runtime import child_environment
from panel.conftest import REPO_ROOT, make_test_secret

KEY = b"k" * 32


# --- the password in the environment (S2, S2a) ------------------------------------------


def test_password_leaves_every_environment_and_joins_the_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = make_test_secret()
    monkeypatch.setenv("GATEWAY_PANEL_PASSWORD", password)
    gateway_copy = {"GATEWAY_PANEL_PASSWORD": password, "SUPLA_SERVER": "svr.test"}
    redaction = RedactionList()
    taken = take_panel_password(os.environ, gateway_copy, redaction=redaction)
    assert taken.value == password and taken.present
    assert "GATEWAY_PANEL_PASSWORD" not in os.environ
    assert "GATEWAY_PANEL_PASSWORD" not in gateway_copy
    assert password not in child_environment(os.environ, gateway_copy).values()
    assert password in redaction
    assert password not in repr(taken)
    taken.clear()
    assert taken.value is None


def test_empty_password_variable_means_not_set() -> None:
    environ = {"GATEWAY_PANEL_PASSWORD": ""}
    taken = take_panel_password(environ, redaction=RedactionList())
    assert not taken.present and environ == {}


def test_child_process_never_sees_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GATEWAY_PANEL_PASSWORD", make_test_secret())
    take_panel_password(os.environ, redaction=RedactionList())
    output = subprocess.run(
        [sys.executable, "-c", "import os; print('GATEWAY_PANEL_PASSWORD' in os.environ)"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert output.stdout.strip() == "False"


@pytest.mark.parametrize(
    ("content", "expected"),
    [(b"test-ac-abc\n", "test-ac-abc"), (b"test-ac-abc\r\n", "test-ac-abc"), (b"ab\n\n", "ab\n")],
)
def test_password_file_drops_one_trailing_new_line(
    tmp_path: Path, content: bytes, expected: str
) -> None:
    path = tmp_path / "password"
    path.write_bytes(content)
    redaction = RedactionList()
    assert read_password_file(str(path), redaction) == expected
    assert expected in redaction


@pytest.mark.parametrize("content", [b"", b"\n", b"\xff\xfe"])
def test_empty_or_undecodable_password_file_is_unusable(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "password"
    path.write_bytes(content)
    assert read_password_file(str(path), RedactionList()) is None
    assert read_password_file(str(tmp_path / "missing"), RedactionList()) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl is Linux only")
def test_process_becomes_undumpable_on_linux() -> None:
    script = textwrap.dedent(
        f"""
        import ctypes, logging, os, sys, time
        from gateway.observability.redaction import RedactionList
        from gateway.panel.secrets import make_process_undumpable, take_panel_password
        take_panel_password(os.environ, redaction=RedactionList())
        ok = make_process_undumpable(logging.getLogger("test"))
        libc = ctypes.CDLL(None, use_errno=True)
        print(ok, libc.prctl({PR_GET_DUMPABLE}, 0, 0, 0, 0), flush=True)
        sys.stdin.readline()
        """
    )
    environ = {**os.environ, "GATEWAY_PANEL_PASSWORD": make_test_secret()}
    child = subprocess.Popen(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env=environ,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None and child.stdin is not None
        assert child.stdout.readline().split() == ["True", "0"]
        if os.geteuid() != 0:
            with pytest.raises(PermissionError):
                Path(f"/proc/{child.pid}/environ").read_bytes()
    finally:
        if child.stdin is not None:
            child.stdin.close()
        child.wait(timeout=10)


def test_prctl_failure_is_a_warning_and_the_start_goes_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    if not sys.platform.startswith("linux"):
        assert make_process_undumpable(logging.getLogger("t")) is False
        return
    caplog.set_level(logging.WARNING)
    assert make_process_undumpable(logging.getLogger("t"), lambda *_: -1) is False
    assert "process_dumpable_unchanged errno=" in caplog.text


# --- mode, verifier and pwv (S1-S3, BR1.1, BR1.2, BR1.8) -----------------------------------


def test_scrypt_parameters_and_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert (auth_module.SCRYPT_N, auth_module.SCRYPT_R, auth_module.SCRYPT_P) == (2**14, 8, 5)
    verifier = Verifier.create(b"test-ac-0001")
    assert len(verifier.salt) == 16 and len(verifier.digest) == 32
    assert verifier.matches(b"test-ac-0001") and not verifier.matches(b"test-ac-0002")


def test_protected_mode_keeps_no_password(caplog: pytest.LogCaptureFixture) -> None:
    password = make_test_secret()
    redaction = RedactionList()
    built = PanelAuth.build(PasswordInput(password), None, KEY, redaction)
    assert built.mode is PanelMode.PROTECTED and built.warnings == ()
    assert built.pwv == password_version(KEY, password.encode())
    assert password in redaction
    dump = json.dumps({key: repr(value) for key, value in vars(built).items()})
    assert password not in dump and password not in repr(built)


def test_short_password_works_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    built = PanelAuth.build(PasswordInput("test-ac"), None, KEY, RedactionList())
    assert built.mode is PanelMode.PROTECTED
    assert built.warnings == ("password_short",) and built.problem == "password_short"
    assert "password_short" in caplog.text and "GATEWAY_PANEL_PASSWORD" in caplog.text
    assert "test-ac" not in caplog.text


def test_password_file_gives_protected_and_unusable_file_misconfigured(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "password"
    path.write_text("test-ac-file1\n")
    from_file = PanelAuth.build(PasswordInput(None), str(path), KEY, RedactionList())
    assert from_file.mode is PanelMode.PROTECTED
    assert from_file.pwv == password_version(KEY, b"test-ac-file1")
    path.write_text("")
    empty = PanelAuth.build(PasswordInput(None), str(path), KEY, RedactionList())
    missing = PanelAuth.build(PasswordInput(None), str(tmp_path / "no"), KEY, RedactionList())
    for built in (empty, missing):
        assert built.mode is PanelMode.MISCONFIGURED
        assert built.problem == "misconfigured GATEWAY_PANEL_PASSWORD_FILE"
    assert PanelAuth.build(PasswordInput(None), None, KEY, RedactionList()).mode is PanelMode.OPEN


async def test_check_runs_scrypt_in_its_pool() -> None:
    executors = PanelExecutors()
    try:
        built = PanelAuth.build(PasswordInput("test-ac-pool"), None, KEY, RedactionList())
        built.run_scrypt = executors.run_scrypt
        assert await built.check("test-ac-pool") is True
        assert await built.check("test-ac-nope") is False
        assert await PanelAuth(PanelMode.OPEN).check("x") is False
    finally:
        executors.shutdown()


def test_restart_with_the_same_password_keeps_the_token_and_a_new_one_ends_it() -> None:
    clock = FakeClock()
    first = PanelAuth.build(PasswordInput("test-ac-same"), None, KEY, RedactionList())
    issued = TokenService(KEY, str(first.pwv), clock, RevocationList()).issue()
    again = PanelAuth.build(PasswordInput("test-ac-same"), None, KEY, RedactionList())
    assert again.verifier is not None and first.verifier is not None
    assert again.verifier.salt != first.verifier.salt
    assert TokenService(KEY, str(again.pwv), clock, RevocationList()).verify(issued.token)
    changed = PanelAuth.build(PasswordInput("test-ac-other"), None, KEY, RedactionList())
    assert TokenService(KEY, str(changed.pwv), clock, RevocationList()).verify(issued.token) is None


def test_login_gate_has_two_slots_without_a_queue() -> None:
    gate = LoginGate()
    assert gate.try_enter() and gate.try_enter()
    assert gate.try_enter() is False
    gate.leave()
    assert gate.free == 1 and gate.try_enter()


def test_failed_login_log_is_bounded_and_logs_once_a_minute(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    log = FailedLoginLog(limit=3)
    for _ in range(5):
        log.record("192.0.2.1", 100.0)
    assert caplog.text.count("remote=192.0.2.1") == 1
    log.record("192.0.2.1", 161.0)
    assert "remote=192.0.2.1 attempts=5" in caplog.text
    for index in range(2, 6):
        log.record(f"192.0.2.{index}", 162.0)
    assert len(log) == 3


# --- JWT key and tokens (S4, BR1.4-BR1.6) ---------------------------------------------------


def test_jwt_key_is_created_private_and_reused(tmp_path: Path) -> None:
    store = JwtKeyStore(tmp_path / "panel")
    redaction = RedactionList()
    key = store.load(redaction)
    assert len(key) == 32 and key.hex() in redaction
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.directory.stat().st_mode) == 0o700
    assert store.load(RedactionList()) == key
    assert not list(store.directory.glob("*.tmp"))


def test_wrong_sized_or_unreadable_key_is_replaced(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    store = JwtKeyStore(tmp_path / "panel")
    store.directory.mkdir(mode=0o700)
    store.path.write_bytes(b"short")
    key = store.load(RedactionList())
    assert len(key) == 32 and store.path.read_bytes() == key
    assert "wrong size" in caplog.text
    store.path.unlink()
    store.path.mkdir()
    with pytest.raises(OSError):
        store.load(RedactionList())


def _service(clock: FakeClock, pwv: str = "a" * 16) -> TokenService:
    return TokenService(KEY, pwv, clock, RevocationList())


def test_token_fields_and_lifetime() -> None:
    clock = FakeClock()
    service = _service(clock)
    issued = service.issue()
    claims = jwt.decode(issued.token, KEY, algorithms=["HS256"], options={"verify_exp": False})
    assert set(claims) == {"sid", "iat", "exp", "pwv"}
    assert claims["exp"] - claims["iat"] == TOKEN_LIFETIME_S and len(claims["sid"]) == 32
    session = service.verify(issued.token)
    assert session is not None and session.sid == issued.sid
    clock.advance(TOKEN_LIFETIME_S - 1)
    assert service.verify(issued.token) is not None
    clock.advance(1)
    assert service.verify(issued.token) is None


def _forged(claims: dict[str, Any], key: bytes = KEY, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, key, algorithm=algorithm)


def test_every_kind_of_bad_token_is_refused() -> None:
    clock = FakeClock()
    service = _service(clock)
    now = int(clock.now().timestamp())
    good = {"sid": "s1", "iat": now, "exp": now + 60, "pwv": "a" * 16}
    unsigned = jwt.encode(good, None, algorithm="none")  # type: ignore[arg-type]
    cases = [
        unsigned,
        _forged(good, key=KEY * 2, algorithm="HS512"),
        _forged(good, key=b"x" * 32),
        _forged({**good, "exp": now}),
        _forged({**good, "pwv": "b" * 16}),
        _forged({key: value for key, value in good.items() if key != "sid"}),
        _forged({**good, "sid": 7}),
        _forged({**good, "exp": "later"}),
        "not-a-token",
    ]
    assert [service.verify(token) for token in cases] == [None] * len(cases)
    assert service.verify(_forged(good)) is not None


def test_logout_revokes_every_copy_of_the_session() -> None:
    clock = FakeClock()
    service = _service(clock)
    token_a = service.issue()
    clock.advance(3000)
    token_b = service.issue(token_a.sid)
    assert token_b.expires_at > token_a.expires_at
    service.revoke(token_a.sid)
    assert service.verify(token_a.token) is None and service.verify(token_b.token) is None
    clock.advance(TOKEN_LIFETIME_S - 3000 + 10)
    assert service.verify(token_b.token) is None


def test_revocation_list_is_bounded_and_cleaned() -> None:
    revocation = RevocationList(limit=2)
    revocation.revoke("a", 0.0)
    revocation.revoke("b", 1.0)
    revocation.revoke("c", 2.0)
    assert len(revocation) == 2 and not revocation.revoked("a", 3.0)
    revocation.revoke("d", 2.0 + TOKEN_LIFETIME_S)
    assert revocation.revoked("d", 3.0 + TOKEN_LIFETIME_S)
    assert not revocation.revoked("b", 1.0 + TOKEN_LIFETIME_S)


@pytest.mark.parametrize(
    ("tls", "public_https", "secure"),
    [(False, False, False), (True, False, True), (False, True, True)],
)
def test_cookie_attributes(tls: bool, public_https: bool, secure: bool) -> None:
    response = web.Response()
    token = IssuedToken("test-token", "sid", 1000.0 + TOKEN_LIFETIME_S)
    CookiePolicy(tls).set(response, token, 1000.0, public_https)
    cookie = response.cookies[COOKIE_NAME]
    assert cookie["httponly"] and cookie["samesite"] == "Strict" and cookie["path"] == "/"
    assert cookie["max-age"] == str(TOKEN_LIFETIME_S)
    assert bool(cookie["secure"]) is secure
    CookiePolicy(tls).clear(response, public_https)
    assert response.cookies[COOKIE_NAME]["max-age"] == "0"


# --- public origins (S19, NFR3.25) --------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "origins"),
    [
        ("https://panel.lan", [Origin("https", "panel.lan", 443)]),
        ("HTTP://Panel.LAN:8080", [Origin("http", "panel.lan", 8080)]),
        ("https://[fd00::1]:8443", [Origin("https", "[fd00::1]", 8443)]),
        (
            " https://panel.lan , https://panel.lan:8443,https://panel.lan ",
            [Origin("https", "panel.lan", 443), Origin("https", "panel.lan", 8443)],
        ),
        ("http://192.0.2.5", [Origin("http", "192.0.2.5", 80)]),
    ],
)
def test_valid_public_origins(text: str, origins: list[Origin]) -> None:
    parsed = PublicOrigins.parse(text)
    assert list(parsed.origins) == origins and parsed.invalid_index is None


@pytest.mark.parametrize(
    ("text", "index"),
    [
        ("ftp://panel.lan", 1),
        ("https://panel.lan/", 1),
        ("https://panel.lan/panel", 1),
        ("https://panel.lan?x=1", 1),
        ("https://user@panel.lan", 1),
        ("https://*.lan", 1),
        ("https://panel.lan:0", 1),
        ("https://panel.lan:70000", 1),
        ("panel.lan", 1),
        ("https://a.lan,,https://b.lan", 2),
        ("https://a.lan,", 2),
        ("https://pąnel.lan", 1),
        ("http://300.1.1.1", 1),
    ],
)
def test_one_bad_entry_rejects_the_whole_variable(text: str, index: int) -> None:
    parsed = PublicOrigins.parse(text)
    assert parsed.origins == () and parsed.invalid_index == index
    assert parse_origin("null") is None


# --- the command limit (S16, BR4.10) ------------------------------------------------------


def test_eleventh_command_in_ten_seconds_waits() -> None:
    limiter = CommandRateLimiter()
    for index in range(10):
        assert limiter.check("a", {"target_temperature": 22}, 100.0 + index * 0.1) is None
        limiter.record("a", {"target_temperature": 22}, f"c{index}", 100.0 + index * 0.1)
    assert limiter.check("a", {"target_temperature": 23}, 101.0) == 9
    assert limiter.check("b", {"target_temperature": 23}, 101.0) is None
    assert limiter.is_retry("a", "c3", 101.0) and not limiter.is_retry("a", "c3", 111.0)
    assert limiter.check("a", {"target_temperature": 23}, 110.01) is None


def test_power_change_within_three_seconds_waits_and_rollback_restores() -> None:
    limiter = CommandRateLimiter()
    first = limiter.record("a", {"power": True}, "p1", 0.0)
    assert limiter.check("a", {"power": False}, 2.9) == 1
    assert limiter.check("a", {"power": True}, 2.9) is None
    assert limiter.check("a", {"power": False}, 3.0) is None
    second = limiter.record("a", {"power": False}, "p2", 3.0)
    limiter.rollback(second)
    assert limiter.size("a") == 1
    assert limiter.check("a", {"power": False}, 3.1) is None
    limiter.rollback(first)
    assert limiter.size("a") == 0 and limiter.size("zz") == 0
    limiter.rollback(first)


async def test_gate_slot_comes_back_after_an_exception_and_a_cancel() -> None:
    gate = LoginGate()

    async def failing() -> bool:
        raise RuntimeError("pool closed")

    async def hanging() -> bool:
        await asyncio.sleep(10)
        return True

    async def guarded(work: Any) -> bool:
        if not gate.try_enter():
            return False
        try:
            result: bool = await work()
            return result
        finally:
            gate.leave()

    with pytest.raises(RuntimeError):
        await guarded(failing)
    task = asyncio.ensure_future(guarded(hanging))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert gate.free == 2
    started = time.monotonic()
    assert await guarded(lambda: asyncio.sleep(0, True))
    assert time.monotonic() - started < 1
