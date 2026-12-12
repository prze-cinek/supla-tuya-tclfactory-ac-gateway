"""``gateway supla-identity reset`` and the U6 part of ``gateway status`` (BR5.4, OD-U6-5).

Messages are checked in English and Polish; the client is a stub, so no
gateway is needed. Every value is a test value; GUID and AUTHKEY are
generated per test and must never reach the output (NFR3.44).
"""

from __future__ import annotations

import io
import secrets
from pathlib import Path
from typing import Any

import pytest

from gateway.cli import main
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import RemoteError
from gateway.diagnostics.messages import MESSAGES, Messages
from gateway.observability.redaction import RedactionList

GUID = secrets.token_hex(16).upper()


class StubClient:
    """C5 answers for ``supla_identity_reset`` and ``status``."""

    def __init__(self, error: str | None = None, supla: dict[str, Any] | None = None) -> None:
        self.error = error
        self.supla = supla or {}
        self.confirms: list[str] = []

    def supla_identity_reset(self, confirm: str) -> dict[str, Any]:
        self.confirms.append(confirm)
        if self.error is not None:
            raise RemoteError(self.error, f"{self.error} {GUID}")
        return {"outcome": "reset", "backup_dir": "identity-backup-20261211T090000Z"}

    def status(self) -> dict[str, Any]:
        return {"bridge_connected": True, "supla": dict(self.supla), "devices": []}


def run(arguments: list[str], client: StubClient) -> tuple[int, str]:
    out = io.StringIO()

    def make(messages: Messages, redaction: RedactionList, environ: Any) -> CliContext:
        redaction.add(GUID)
        return CliContext(
            t=messages,
            environ=environ,
            redaction=redaction,
            out=out,
            err=out,
            read_client=lambda _path: client,  # type: ignore[arg-type,return-value]
        )

    code = main(arguments, environ={}, make_context=make)
    return code, out.getvalue()


@pytest.mark.parametrize(
    ("language", "done", "next_step"),
    [
        (
            "en",
            "SUPLA identity reset; the old files are in /data/supla/identity-backup-",
            "enabled",
        ),
        (
            "pl",
            "tożsamość SUPLA zresetowana; stare pliki są w /data/supla/identity-backup-",
            "włączona",
        ),
    ],
)
def test_reset_prints_the_backup_and_the_registration_instruction(
    language: str, done: str, next_step: str
) -> None:
    client = StubClient()
    code, text = run(
        ["supla-identity", "reset", "--confirm", "Test gateway", "--lang", language], client
    )
    assert code == 0
    assert client.confirms == ["Test gateway"]
    assert done in text and next_step in text and "SUPLA Cloud" in text


@pytest.mark.parametrize(
    ("error", "english", "polish"),
    [
        ("confirm_mismatch", "does not match gateway.name", "nie zgadza się z gateway.name"),
        ("supla_not_rejected", "has not rejected this gateway", "nie odrzucił tej bramki"),
        ("device_busy", "Try again in a minute.", "Spróbuj ponownie za minutę."),
        ("reset_timeout", "did not finish in 20 s", "nie skończył się w 20 s"),
        ("io_error", "the old identity stays", "zostaje stara tożsamość"),
        ("invalid", "--confirm needs the gateway name", "--confirm wymaga nazwy bramki"),
    ],
)
def test_reset_errors_have_their_own_text_and_exit_1(error: str, english: str, polish: str) -> None:
    for language, expected in (("en", english), ("pl", polish)):
        code, text = run(
            ["supla-identity", "reset", "--confirm", "x", "--lang", language], StubClient(error)
        )
        assert code == 1
        assert expected in text
        assert GUID not in text


def test_other_remote_errors_and_wrong_usage() -> None:
    code, text = run(["supla-identity", "reset", "--confirm", "x"], StubClient("unsupported"))
    assert code == 1 and "gateway error unsupported" in text and GUID not in text
    code, text = run(["supla-identity"], StubClient())
    assert code == 2
    with pytest.raises(SystemExit):
        run(["supla-identity", "reset"], StubClient())  # --confirm is required


@pytest.mark.parametrize(
    ("supla", "english", "polish"),
    [
        ({"supla_process": "running"}, "SUPLA process: running", "proces SUPLA: running"),
        (
            {"supla_process": "restarting", "channel_set_restarts": 2},
            "restarts after a channel set change: 2",
            "restarty po zmianie zestawu kanałów: 2",
        ),
        (
            {"supla_process": "blocked", "blocked_reason": "identity_corrupt"},
            "blocked (identity_corrupt): the file /data/supla/identity is damaged",
            "zablokowany (identity_corrupt): plik /data/supla/identity jest uszkodzony",
        ),
        (
            {"supla_process": "blocked", "blocked_reason": "channel_registry_corrupt"},
            "channels-registered.json is damaged",
            "channels-registered.json jest uszkodzony",
        ),
        (
            {"supla_process": "blocked", "blocked_reason": "reset_in_progress"},
            "an identity reset was interrupted",
            "reset tożsamości został przerwany",
        ),
        (
            {"supla_process": "blocked", "blocked_reason": "io_error"},
            "move the files named in the gateway log back by hand",
            "przenieś ręcznie pliki wymienione w logu bramki",
        ),
        (
            {"supla_process": "blocked", "blocked_reason": "new_code"},
            "blocked (new_code): see the gateway log",
            "zablokowany (new_code): sprawdź log bramki",
        ),
        (
            {
                "registration": "rejected_registration_disabled",
                "registration_hint": "enable_registration",
            },
            "gateway supla-identity reset --confirm <gateway.name from gateway.yaml>",
            "gateway supla-identity reset --confirm <gateway.name z gateway.yaml>",
        ),
        (
            {"last_error": "channel_conflict 5"},
            "a channel number is taken by a channel of another type",
            "numer kanału zajmuje kanał innego typu",
        ),
    ],
)
def test_status_shows_the_u6_state_in_both_languages(
    supla: dict[str, Any], english: str, polish: str
) -> None:
    for language, expected in (("en", english), ("pl", polish)):
        code, text = run(["status", "--lang", language], StubClient(supla=supla))
        assert code == 0
        assert expected in text
        assert ("modes dry and fan show as OFF" if language == "en" else "tryby dry i fan") in text


def test_every_new_message_has_both_languages(tmp_path: Path) -> None:
    new = [
        key for key in MESSAGES["en"] if key.startswith(("identity_reset_", "blocked_", "status_"))
    ]
    assert len(new) >= 20
    assert all(key in MESSAGES["pl"] for key in new)
