"""CLI messages in English and Polish (OD-U3-1, NFR9.12; BR2.1).

``MESSAGES`` has the same keys in ``en`` and ``pl`` (a test checks it).
The language comes from ``--lang``, then ``GATEWAY_CLI_LANG``, and is ``en``
by default. Only messages for people are translated: keys and values in
result files, status names (``single_dp``) and the gateway logs stay in
English.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

LANGUAGES = ("en", "pl")
DEFAULT_LANGUAGE = "en"
LANGUAGE_ENV = "GATEWAY_CLI_LANG"

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "remote_error": "gateway error {code}: {message}",
        "gateway_not_running": (
            "gateway is not running; start it with docker compose up (no answer on {path})"
        ),
        "gateway_closed": "the gateway closed the connection ({path})",
        "gateway_timeout": "the gateway did not answer in time",
        "gateway_bad_answer": "the gateway sent an answer the CLI does not understand",
        "schema_unreadable": "cannot read the schema file {path}",
        "schema_invalid": "the schema file {path} is not valid JSON (line {line})",
        "schema_shape": "the schema file {path} has no list of devices",
        "schema_field": "the schema file {path}: device {index} has no field {field}",
        "not_a_snapshot": "{path} is not a snapshot file",
        "not_a_capture": "{path} is not a capture session file",
        "file_write_failed": "cannot write {path}: {error}",
        "file_unreadable": "cannot read {path}",
        "file_invalid_json": "{path} is not valid JSON (line {line})",
        "unknown_dp": "unknown DP {dp}: it is not in the last read of the device",
        "wrong_type": "DP {dp} expects a value of type {expected}",
        "not_confirmed": "write not confirmed; nothing was sent",
        "too_short": "{name} must be at least {minimum} s",
        "timeout_range": "--timeout must be between 1 and {maximum} s",
        "unknown_command": "unknown command",
        "unknown_steps": "unknown capture steps: {steps} (allowed: {allowed})",
        "brand_in_profile_id": (
            "the profile id contains a brand name ({term}); use e.g. AC-like-Fresh"
        ),
        "invalid_profile_id": "the profile id {id} may contain only letters, digits and -",
        "no_evidence": "the capture files contain no usable evidence",
        "profile_exists": "{path} already exists; use --force to replace it",
        "profile_invalid": "the proposed profile is not valid: {issues}",
        "interrupted": "interrupted",
        "saved": "saved {path}",
        "devices_none": "no devices configured",
        "discover_listening": "listening for device broadcasts for {seconds} s ...",
        "discover_none": "no device answered",
        "monitor_started": "raw DPS changes of {device}; Ctrl-C ends",
        "reset_done": "device {device} got a fresh supervisor",
        "confirm_prompt": "Type the device id ({device}) to confirm the write: ",
        "write_aborted": "write aborted; nothing was sent",
        "write_sent": "wrote DP {dp} = {value}",
        "write_failed": "the write was refused ({code}); nothing was changed",
        "observing": "watching DP {dp} for up to {seconds} s ...",
        "no_change": "no DP changed",
        "diff_added": "added",
        "diff_removed": "removed",
        "diff_changed": "changed",
        "restore_prompt": "Restore previous value? [Y/n] ",
        "restored": "restored DP {dp} = {value}",
        "restore_failed": "restore failed: DP {dp} reads {value}",
        "kept": "the new value is kept",
        "not_needed": "the value did not change; nothing to restore",
        "interrupted_restore": "interrupted after the write; restore with: {command}",
        "restore_error": "restore failed ({code}); DP {dp} may keep the test value",
        "restore_with": "restore with: {command}",
        "capture_baseline": "baseline: do not touch the device for {seconds} s ...",
        "capture_background": "DPs that change by themselves (ignored): {dps}",
        "capture_change_prompt": (
            "Change {function} with {source} now, then press Enter (s = skip, q = quit): "
        ),
        "capture_value_prompt": (
            "Set {function} with {source} to one value, then type its name, e.g. {example}"
            " (empty = done, s = skip, q = quit): "
        ),
        "capture_temperature_prompt": (
            "Set the target temperature with {source}, then type it in degrees C"
            " (s = skip, q = quit): "
        ),
        "capture_collecting": "collecting changes for {seconds} s ...",
        "capture_step_result": "{function} / {source}: {status} {dps}",
        "capture_size_limit": "the session file reached {limit} bytes; the session ends here",
        "capture_quit": "session ended; collected steps are saved",
        "capture_summary": "summary",
        "capture_summary_line": "{status}: {functions}",
        "source_remote": "the remote",
        "source_smart_life": "the Smart Life app",
        "proposal_written": "profile proposal written to {path}",
        "proposal_conflict": "conflicting evidence for {function}: DPs {values}",
        "proposal_unmatched_schema": "no schema entry matches the capture devices",
        "validate_ok": "{path}: OK",
        "status_bridge": "SUPLA process bridge: {state}",
        "status_cloud": "SUPLA Cloud connection: {state}",
        "status_registration": "SUPLA registration: {state}",
        "status_last_error": "last SUPLA error: {error}",
        "status_hint": "what to do ({code}): {text}",
        "hint_enable_registration": (
            "enable device registration in SUPLA Cloud and wait for the next attempt"
        ),
        "hint_device_removed": (
            "the device was removed in SUPLA Cloud; follow the instructions in docs/next-steps/"
        ),
    },
    "pl": {
        "remote_error": "błąd bramki {code}: {message}",
        "gateway_not_running": (
            "bramka nie działa; uruchom ją poleceniem docker compose up (brak odpowiedzi na {path})"
        ),
        "gateway_closed": "bramka zamknęła połączenie ({path})",
        "gateway_timeout": "bramka nie odpowiedziała na czas",
        "gateway_bad_answer": "bramka wysłała odpowiedź, której CLI nie rozumie",
        "schema_unreadable": "nie można odczytać pliku schematu {path}",
        "schema_invalid": "plik schematu {path} nie jest poprawnym JSON (linia {line})",
        "schema_shape": "plik schematu {path} nie zawiera listy urządzeń",
        "schema_field": "plik schematu {path}: urządzenie {index} nie ma pola {field}",
        "not_a_snapshot": "{path} nie jest plikiem snapshotu",
        "not_a_capture": "{path} nie jest plikiem sesji capture",
        "file_write_failed": "nie można zapisać {path}: {error}",
        "file_unreadable": "nie można odczytać {path}",
        "file_invalid_json": "{path} nie jest poprawnym JSON (linia {line})",
        "unknown_dp": "nieznany DP {dp}: nie ma go w ostatnim odczycie urządzenia",
        "wrong_type": "DP {dp} oczekuje wartości typu {expected}",
        "not_confirmed": "zapis niepotwierdzony; nic nie zostało wysłane",
        "too_short": "{name} musi wynosić co najmniej {minimum} s",
        "timeout_range": "--timeout musi wynosić od 1 do {maximum} s",
        "unknown_command": "nieznana komenda",
        "unknown_steps": "nieznane kroki capture: {steps} (dozwolone: {allowed})",
        "brand_in_profile_id": (
            "identyfikator profilu zawiera nazwę marki ({term}); użyj np. AC-like-Fresh"
        ),
        "invalid_profile_id": "identyfikator profilu {id} może zawierać tylko litery, cyfry i -",
        "no_evidence": "pliki capture nie zawierają użytecznych dowodów",
        "profile_exists": "{path} już istnieje; użyj --force, aby go zastąpić",
        "profile_invalid": "proponowany profil jest niepoprawny: {issues}",
        "interrupted": "przerwano",
        "saved": "zapisano {path}",
        "devices_none": "brak skonfigurowanych urządzeń",
        "discover_listening": "nasłuch rozgłoszeń urządzeń przez {seconds} s ...",
        "discover_none": "żadne urządzenie nie odpowiedziało",
        "monitor_started": "zmiany surowych DPS urządzenia {device}; Ctrl-C kończy",
        "reset_done": "urządzenie {device} dostało nowego nadzorcę",
        "confirm_prompt": "Wpisz id urządzenia ({device}), aby potwierdzić zapis: ",
        "write_aborted": "zapis przerwany; nic nie zostało wysłane",
        "write_sent": "zapisano DP {dp} = {value}",
        "write_failed": "zapis odrzucony ({code}); nic się nie zmieniło",
        "observing": "obserwacja DP {dp} przez najwyżej {seconds} s ...",
        "no_change": "żaden DP się nie zmienił",
        "diff_added": "dodane",
        "diff_removed": "usunięte",
        "diff_changed": "zmienione",
        "restore_prompt": "Przywrócić poprzednią wartość? [Y/n] ",
        "restored": "przywrócono DP {dp} = {value}",
        "restore_failed": "przywracanie nieudane: DP {dp} ma wartość {value}",
        "kept": "nowa wartość zostaje",
        "not_needed": "wartość się nie zmieniła; nie ma czego przywracać",
        "interrupted_restore": "przerwano po zapisie; przywróć poleceniem: {command}",
        "restore_error": "przywracanie nieudane ({code}); DP {dp} może mieć wartość testową",
        "restore_with": "przywróć poleceniem: {command}",
        "capture_baseline": "baseline: nie dotykaj urządzenia przez {seconds} s ...",
        "capture_background": "DP, które zmieniają się same (pomijane): {dps}",
        "capture_change_prompt": (
            "Zmień {function} za pomocą: {source}, potem naciśnij Enter (s = pomiń, q = zakończ): "
        ),
        "capture_value_prompt": (
            "Ustaw {function} za pomocą: {source} na jedną wartość i wpisz jej nazwę, np. {example}"
            " (puste = koniec, s = pomiń, q = zakończ): "
        ),
        "capture_temperature_prompt": (
            "Ustaw temperaturę zadaną za pomocą: {source} i wpisz ją w stopniach C"
            " (s = pomiń, q = zakończ): "
        ),
        "capture_collecting": "zbieranie zmian przez {seconds} s ...",
        "capture_step_result": "{function} / {source}: {status} {dps}",
        "capture_size_limit": "plik sesji osiągnął {limit} bajtów; sesja kończy się tutaj",
        "capture_quit": "sesja zakończona; zebrane kroki są zapisane",
        "capture_summary": "podsumowanie",
        "capture_summary_line": "{status}: {functions}",
        "source_remote": "pilot",
        "source_smart_life": "aplikacja Smart Life",
        "proposal_written": "propozycję profilu zapisano w {path}",
        "proposal_conflict": "sprzeczne dowody dla {function}: DP {values}",
        "proposal_unmatched_schema": "żaden wpis schematu nie pasuje do urządzeń z sesji",
        "validate_ok": "{path}: OK",
        "status_bridge": "most procesu SUPLA: {state}",
        "status_cloud": "połączenie z SUPLA Cloud: {state}",
        "status_registration": "rejestracja w SUPLA: {state}",
        "status_last_error": "ostatni błąd SUPLA: {error}",
        "status_hint": "co zrobić ({code}): {text}",
        "hint_enable_registration": (
            "włącz rejestrację urządzeń w SUPLA Cloud i poczekaj na ponowną próbę"
        ),
        "hint_device_removed": (
            "urządzenie usunięto w SUPLA Cloud; postępuj według instrukcji w docs/next-steps/"
        ),
    },
}


def resolve_language(requested: str | None, environ: Mapping[str, str]) -> str:
    """``--lang``, then ``GATEWAY_CLI_LANG``, then ``en``; an unknown value gives ``en``."""
    for candidate in (requested, environ.get(LANGUAGE_ENV)):
        if candidate:
            value = candidate.strip().lower()
            if value in LANGUAGES:
                return value
    return DEFAULT_LANGUAGE


class Messages:
    """``t(key, **args)`` in one language; a missing key falls back to English."""

    def __init__(self, language: str = DEFAULT_LANGUAGE) -> None:
        self.language = language if language in LANGUAGES else DEFAULT_LANGUAGE

    def __call__(self, key: str, **args: Any) -> str:
        template = MESSAGES[self.language].get(key) or MESSAGES[DEFAULT_LANGUAGE].get(key, key)
        try:
            return template.format(**args)
        except (KeyError, IndexError, ValueError):
            return template
