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
        "unknown_functions": (
            "functions to verify not in the profile or not settable: {functions}"
            " (allowed: {allowed})"
        ),
        "unknown_source": "unknown capture source: {source} (allowed: {allowed})",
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
        "value_on": "on",
        "value_off": "off",
        "capture_prepare": "Before the start, set the air conditioner to the base state:",
        "capture_prepare_item": "  - {text}",
        "capture_rules": (
            "In every step change only the one thing the wizard asks for, wait until the "
            "unit confirms it (beep) and press Enter. After every function the wizard asks "
            "you to return to the base state."
        ),
        "capture_ready": "When the unit is in this state, press Enter (q = quit): ",
        "capture_bad_value": ("not a number; press Enter for the value above or type a number"),
        "capture_guided_prompt": (
            "[{step}/{total}] {source}: {instruction}\n  Enter = done, s = skip (no such "
            "value), f = skip the rest of this function, q = quit: "
        ),
        "capture_setup_prompt": (
            "[{step}/{total}] {instruction}\n  Enter = done, s = skip, q = quit: "
        ),
        "source_title_remote": "Remote",
        "source_title_smart_life": "Smart Life",
        "guide_base_power": "the unit is on",
        "guide_base_mode": "mode Cool",
        "guide_base_temperature": "target temperature {value}",
        "guide_base_fan": "fan Auto",
        "guide_base_swing": "vertical and horizontal swing off",
        "guide_base_extras": (
            "Turbo, Eco, quiet (Mute/Sleep), I FEEL, health, self-cleaning and gentle wind"
            " off; display light and beep on"
        ),
        "guide_base_fresh": "fresh air (Fresh) off, if the model has it",
        "guide_power_off": "Turn the unit off.",
        "guide_power_on": "Turn the unit back on.",
        "guide_temperature_cool": "Set the target temperature to {value} (mode Cool).",
        "guide_temperature_heat": "Set the target temperature to {value} (mode Heat).",
        "guide_setup_heat": (
            "Switch the mode to Heat and leave the temperature as it is. This step is not measured."
        ),
        "guide_setup_cool": (
            "Switch the mode back to Cool and set {value} if the temperature differs. This "
            "step is not measured."
        ),
        "guide_mode_heat": "Set the mode to Heat (sun).",
        "guide_mode_dry": "Set the mode to Dry (drop).",
        "guide_mode_fan": "Set the mode to Fan only.",
        "guide_mode_auto": "Set the mode to Auto.",
        "guide_mode_cool": "Set the mode back to Cool (snowflake).",
        "guide_fan_speed_silent": (
            "Set the fan to the silent speed (Mute, the lowest). Skip if there is none."
        ),
        "guide_fan_speed_low": "Set the fan to Low.",
        "guide_fan_speed_medium_low": "Set the fan to Medium-low. Skip if there is none.",
        "guide_fan_speed_medium": "Set the fan to Medium.",
        "guide_fan_speed_medium_high": "Set the fan to Medium-high. Skip if there is none.",
        "guide_fan_speed_high": "Set the fan to High.",
        "guide_fan_speed_turbo": (
            "Set the fan to the strongest speed (Strong or Turbo). Skip if there is none."
        ),
        "guide_fan_speed_auto": "Set the fan back to Auto.",
        "guide_swing_vertical_on": (
            "Turn on vertical swing only (up and down); leave horizontal swing off."
        ),
        "guide_swing_vertical_off": "Turn vertical swing off.",
        "guide_swing_horizontal_on": (
            "Turn on horizontal swing only (left and right). Skip if there is none."
        ),
        "guide_swing_horizontal_off": "Turn horizontal swing off.",
        "guide_turbo_on": "Turn Turbo on (the Turbo button). Skip if there is none.",
        "guide_turbo_off": "Turn Turbo off.",
        "guide_eco_on": "Turn Eco on. Skip if there is none.",
        "guide_eco_off": "Turn Eco off.",
        "guide_quiet_on": (
            "Turn the quiet mode on (Mute or Sleep, if it is a separate button). Skip if "
            "there is none."
        ),
        "guide_quiet_off": "Turn the quiet mode off.",
        "guide_i_feel_on": (
            "Turn I FEEL on (the sensor in the remote). It usually works only from the "
            "remote; skip if there is none."
        ),
        "guide_i_feel_off": "Turn I FEEL off.",
        "guide_fresh_on": "Turn fresh air (Fresh) on. Skip if the model has none.",
        "guide_fresh_off": "Turn fresh air off.",
        "guide_fresh_fan_low": (
            "Set the fresh air fan to Low (this can turn Fresh on). Skip if there is none."
        ),
        "guide_fresh_fan_medium": "Set the fresh air fan to Medium.",
        "guide_fresh_fan_high": "Set the fresh air fan to High (Strong).",
        "guide_fresh_fan_auto": "Set the fresh air fan to Auto.",
        "guide_fresh_fan_off": "Turn the fresh air fan off (Off).",
        "guide_light_off": "Turn the display light off (Light or Display). Skip if there is none.",
        "guide_light_on": "Turn the display light on again.",
        "guide_beep_off": "Turn the beep off (Beep or Sound). Skip if there is none.",
        "guide_beep_on": "Turn the beep on again.",
        "guide_health_on": "Turn Health (ionizer) on. Skip if there is none.",
        "guide_health_off": "Turn Health off.",
        "guide_cleaning_on": (
            "Turn self-cleaning on (Clean). Skip if there is none; it may start a cleaning cycle."
        ),
        "guide_cleaning_off": "Turn self-cleaning off at once.",
        "guide_gentle_wind_on": (
            "Turn gentle wind on (Gentle wind or Soft wind). Skip if there is none."
        ),
        "guide_gentle_wind_off": "Turn gentle wind off.",
        "guide_sleep_on": (
            "Turn the sleep mode on (Sleep; with several kinds choose the standard one)."
            " Skip if there is none."
        ),
        "guide_sleep_off": "Turn the sleep mode off.",
        "guide_auto_brightness_off": (
            "Turn the automatic display brightness off (Auto brightness). Skip if there is none."
        ),
        "guide_auto_brightness_on": "Turn the automatic display brightness on again.",
        "guide_anti_mould_on": (
            "Turn anti-mould on (Anti-mildew or Mould protection). Skip if there is none."
        ),
        "guide_anti_mould_off": "Turn anti-mould off.",
        "guide_anti_frost_on": (
            "Turn frost protection on (Anti-frost or 8 °C heating). Skip if there is none"
            " or it is not offered in this mode."
        ),
        "guide_anti_frost_off": "Turn frost protection off.",
        "guide_louver_vertical_top": (
            "Set the vertical louver to a fixed position at the top (Vertical position)."
            " Skip if there is none."
        ),
        "guide_louver_vertical_bottom": "Set the vertical louver to the bottom position.",
        "guide_louver_vertical_off": "Turn the fixed vertical position off again (Disabled).",
        "guide_louver_horizontal_left": (
            "Set the horizontal louver to a fixed position on the far left (Horizontal"
            " position). Skip if there is none."
        ),
        "guide_louver_horizontal_right": "Set the horizontal louver to the far right position.",
        "guide_louver_horizontal_off": "Turn the fixed horizontal position off again (Disabled).",
        "guide_other_change": (
            "Change one function the script did not name (in Smart Life or on the remote)."
            " Skip if there is none."
        ),
        "guide_other_restore": "Set that function back as it was.",
        "capture_meter_prompt": (
            "[{step}/{total}] {instruction}\n  kWh (Enter = no meter, q = quit): "
        ),
        "capture_confirm_prompt": "  Did the unit do it? y = yes, n = no, Enter = not sure: ",
        "capture_command_result": "  gateway command: {status}",
        "capture_verdict": "  {function} = {value}: {verdict}",
        "capture_no_profile": "device {device} has no usable profile; verify needs one",
        "unknown_mode": "unknown capture mode: {mode} (allowed: {allowed})",
        "verdict_match": "matches the profile",
        "verdict_match_with_others": "matches the profile, other DPs changed too",
        "verdict_mismatch": "DOES NOT match the profile",
        "verdict_not_visible": "change not visible",
        "verdict_already_set": "the value was already set",
        "capture_energy_summary": "energy: DP {dp} off {off} -> load {load} ({kind})",
        "capture_energy_meter": "energy meter: {kwh} kWh during the load window",
        "capture_energy_meter_all": (
            "energy meter: {kwh} kWh from the start to the end of the load window"
        ),
        "capture_energy_none": "energy: no DP followed the load",
        "guide_verify_set": "Set {function} to {value}.",
        "guide_verify_on": "Turn {function} on.",
        "guide_verify_off": "Turn {function} off.",
        "guide_verify_write_set": (
            "The gateway sets {function} to {value}. Confirm, then watch the unit."
        ),
        "guide_verify_write_on": "The gateway turns {function} on. Confirm, then watch the unit.",
        "guide_verify_write_off": "The gateway turns {function} off. Confirm, then watch the unit.",
        "guide_energy_meter_start": (
            "Read the plug-in energy meter and type its total in kWh. Leave it empty if you "
            "have no meter."
        ),
        "guide_energy_off": "Turn the unit off and do not touch it until the countdown ends.",
        "guide_energy_meter_off": (
            "Type the meter total in kWh now. Skip a missed reading: the scale then comes "
            "from the first and the last one."
        ),
        "guide_energy_load": (
            "Turn the unit on: Cool at 16 °C (Heat at 30 °C if the room is cold), fan at the "
            "highest speed. Do not touch it until the countdown ends; the compressor should "
            "run."
        ),
        "guide_energy_meter_load": (
            "Type the meter total in kWh now, before you change anything on the unit."
        ),
        "guide_energy_restore": (
            "Set the base state again: Cool, {value}, fan Auto. This step is not measured."
        ),
        "fn_power": "power",
        "fn_target_temperature": "target temperature",
        "fn_mode": "mode",
        "fn_fan_speed": "fan speed",
        "fn_swing": "swing",
        "fn_turbo": "Turbo",
        "fn_eco": "Eco",
        "fn_quiet": "quiet mode",
        "fn_i_feel": "I FEEL",
        "fn_fresh": "fresh air",
        "fn_fresh_fan": "fresh air fan",
        "val_mode_cool": "Cool",
        "val_mode_heat": "Heat",
        "val_mode_dry": "Dry",
        "val_mode_fan": "Fan only",
        "val_mode_auto": "Auto",
        "val_fan_auto": "Auto",
        "val_fan_silent": "Silent (Mute)",
        "val_fan_low": "Low",
        "val_fan_medium_low": "Medium-low",
        "val_fan_medium": "Medium",
        "val_fan_medium_high": "Medium-high",
        "val_fan_high": "High",
        "val_fan_turbo": "Strongest (Turbo)",
        "val_fan_off": "Off",
        "val_swing_off": "off",
        "val_swing_vertical": "vertical only",
        "val_swing_horizontal": "horizontal only",
        "val_swing_both": "vertical and horizontal",
        "val_louver_off": "not set",
        "val_louver_top": "top",
        "val_louver_upper": "upper",
        "val_louver_middle": "middle",
        "val_louver_lower": "lower",
        "val_louver_bottom": "bottom",
        "val_louver_left": "left",
        "val_louver_left_centre": "slightly left",
        "val_louver_centre": "centre",
        "val_louver_right_centre": "slightly right",
        "val_louver_right": "right",
        "capture_collecting": "collecting changes for {seconds} s ...",
        "capture_step_result": "{function} / {source}: {status} {dps}",
        "capture_size_limit": "the session file reached {limit} bytes; the session ends here",
        "capture_quit": "session ended; collected steps are saved",
        "capture_summary": "summary",
        "capture_summary_line": "{status}: {functions}",
        "source_remote": "the remote",
        "source_smart_life": "the Smart Life app",
        "base_unreadable": "{path} is not a readable profile",
        "profile_id_needed": "give --profile-id or --base",
        "compare_title": "Comparison with the base profile ({count} findings):",
        "compare_mismatch": "  MISMATCH  {function} ({values}): {detail}",
        "compare_write_not_seen": (
            "  CHECK     {function}: the unit did not do the gateway write ({values})"
        ),
        "compare_write_confirmed": (
            "  WRITE OK  {function} ({values}): confidence device_confirmed_change"
        ),
        "compare_read_confirmed": "  READ OK   {function} ({values})",
        "compare_measured": "  MEASURED  {function}: raw DP {values}, {detail} reads",
        "compare_other_dp": "  OTHER DP  {function}: {detail} (not changed)",
        "compare_new_function": "  NEW       {function}: {detail}",
        "compare_hypothesis_confirmed": (
            "  CONFIRMED {function}: {detail} (hypothesis; panel only, SUPLA channel in S7)"
        ),
        "compare_energy": "  ENERGY    {function}: {detail} (hidden function)",
        "compare_not_checked": "  -         {function}: not checked in these sessions",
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
        "status_process": "SUPLA process: {state}",
        "status_channel_set_restarts": "restarts after a channel set change: {count}",
        "status_blocked": "the SUPLA process is blocked ({code}): {text}",
        "blocked_identity_corrupt": (
            "the file /data/supla/identity is damaged; restore it from a backup "
            "(docs/next-steps/nas-deployment.md), then docker compose restart"
        ),
        "blocked_identity_missing": (
            "the file /data/supla/identity is missing although this gateway was registered; "
            "restore it from a backup (docs/next-steps/nas-deployment.md), then docker compose "
            "restart. A new device in SUPLA Cloud needs channels-registered.json removed too"
        ),
        "blocked_channel_registry_corrupt": (
            "the file /data/supla/channels-registered.json is damaged; restore it from a backup "
            "(docs/next-steps/nas-deployment.md), then docker compose restart"
        ),
        "blocked_reset_in_progress": (
            "an identity reset was interrupted; docker compose restart completes or rolls it back"
        ),
        "blocked_io_error": (
            "an interrupted identity reset could not be completed; move the files named in the "
            "gateway log back by hand (docs/next-steps/nas-deployment.md), then docker compose "
            "restart"
        ),
        "blocked_unknown": (
            "see the gateway log (docker compose logs) and docs/next-steps/nas-deployment.md, "
            "then docker compose restart"
        ),
        "status_reset_hint": (
            "after enabling registration in SUPLA Cloud, register the gateway again with: "
            "gateway supla-identity reset --confirm <gateway.name from gateway.yaml>"
        ),
        "status_channel_conflict": (
            "a channel number is taken by a channel of another type; reset the identity "
            "(gateway supla-identity reset) or bring back the previous device"
        ),
        "status_limit_1b": (
            "limitation: the modes dry and fan show as OFF in the SUPLA app; to use them choose "
            "the mode, then OFF, or use the remote or the panel; in the weekly schedule a point "
            "with OFF switches the device off"
        ),
        "identity_reset_done": "SUPLA identity reset; the old files are in /data/supla/{backup}",
        "identity_reset_next": (
            "the gateway now registers as a new device: make sure device registration is "
            "enabled in SUPLA Cloud, then add the device to your account there"
        ),
        "identity_reset_invalid": "--confirm needs the gateway name (gateway.name in gateway.yaml)",
        "identity_reset_confirm_mismatch": (
            "the confirmation does not match gateway.name in gateway.yaml; nothing was changed"
        ),
        "identity_reset_supla_not_rejected": (
            "SUPLA Cloud has not rejected this gateway; the reset is only for a rejected "
            "registration; nothing was changed"
        ),
        "identity_reset_device_busy": (
            "The SUPLA process is restarting or another reset runs. Try again in a minute."
        ),
        "identity_reset_reset_timeout": (
            "the reset did not finish in 20 s and was rolled back; the old identity stays; "
            "try again"
        ),
        "identity_reset_io_error": (
            "a file error stopped the reset; the old identity stays; see the gateway log and "
            "docs/next-steps/nas-deployment.md"
        ),
        "backup_password_prompt": "backup password: ",
        "backup_password_again": "the same password again: ",
        "backup_password_needed": (
            "a password is needed: run in a terminal (docker exec -it) or give --password-file"
        ),
        "backup_password_file": "cannot read the password file {path}",
        "backup_password_mismatch": "the passwords differ; nothing was written",
        "backup_password_length": "the backup password needs {minimum}-{maximum} characters",
        "backup_created": "backup written: {path} ({size} bytes)",
        "backup_contents": "made {created} by gateway {version}: {files} files, {size} bytes",
        "backup_entries": "it replaces in /data: {entries}",
        "backup_store_keyfile": "the secret store and its key are in the backup",
        "backup_store_password": (
            "the secret store needs the same GATEWAY_SECRET_STORE_PASSWORD after a restore"
        ),
        "backup_store_none": "there is no secret store in the backup",
        "backup_keep_safe": (
            "copy the file off this machine and keep the password apart from it; without the "
            "password the backup cannot be opened"
        ),
        "backup_none": "no backups in /data/backups",
        "backup_ok": "the backup opens and every file matches its checksum",
        "backup_restore_confirm": "restore replaces the gateway data: add --confirm",
        "backup_staged": "backup checked and staged in /data/restore-pending",
        "backup_restart": (
            "restart the container (docker compose restart); at its start the gateway puts the "
            "backup in place and moves the replaced files to /data/restore-previous-<time>"
        ),
        "backup_not_a_backup": "this is not a gateway backup",
        "backup_unknown_format": "unknown backup format {detail}",
        "backup_wrong_password": "wrong password",
        "backup_damaged": "the backup is damaged ({detail})",
        "backup_too_large": "the backup is larger than allowed",
        "backup_read_failed": "cannot read the backup ({detail})",
        "backup_write_failed": "cannot write ({detail})",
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
        "unknown_functions": (
            "funkcje do weryfikacji spoza profilu albo nie do ustawienia: {functions}"
            " (dozwolone: {allowed})"
        ),
        "unknown_source": "nieznane źródło capture: {source} (dozwolone: {allowed})",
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
        "value_on": "włączone",
        "value_off": "wyłączone",
        "capture_prepare": "Przed startem ustaw klimatyzator w stanie bazowym:",
        "capture_prepare_item": "  - {text}",
        "capture_rules": (
            "W każdym kroku zmień tylko to jedno, o co prosi kreator, poczekaj, aż "
            "klimatyzator potwierdzi (sygnał), i naciśnij Enter. Po każdej funkcji kreator "
            "poprosi o powrót do stanu bazowego."
        ),
        "capture_ready": "Gdy klimatyzator jest w tym stanie, naciśnij Enter (q = zakończ): ",
        "capture_bad_value": (
            "to nie jest liczba; naciśnij Enter dla wartości z polecenia albo wpisz liczbę"
        ),
        "capture_guided_prompt": (
            "[{step}/{total}] {source}: {instruction}\n  Enter = zrobione, s = pomiń (brak "
            "tej wartości), f = pomiń resztę funkcji, q = zakończ: "
        ),
        "capture_setup_prompt": (
            "[{step}/{total}] {instruction}\n  Enter = zrobione, s = pomiń, q = zakończ: "
        ),
        "source_title_remote": "Pilot",
        "source_title_smart_life": "Smart Life",
        "guide_base_power": "klimatyzator włączony",
        "guide_base_mode": "tryb Chłodzenie",
        "guide_base_temperature": "temperatura zadana {value}",
        "guide_base_fan": "wentylator Auto",
        "guide_base_swing": "wachlowanie (swing) pionowe i poziome wyłączone",
        "guide_base_extras": (
            "Turbo, Eco, tryb cichy (Mute/Sleep), I FEEL, health, samoczyszczenie i łagodny"
            " nawiew wyłączone; podświetlenie i dźwięk włączone"
        ),
        "guide_base_fresh": "świeże powietrze (Fresh) wyłączone, jeśli model je ma",
        "guide_power_off": "Wyłącz klimatyzator.",
        "guide_power_on": "Włącz klimatyzator z powrotem.",
        "guide_temperature_cool": "Ustaw temperaturę zadaną na {value} (tryb Chłodzenie).",
        "guide_temperature_heat": "Ustaw temperaturę zadaną na {value} (tryb Grzanie).",
        "guide_setup_heat": (
            "Przełącz tryb na Grzanie, temperaturę zostaw. Ten krok nie jest mierzony."
        ),
        "guide_setup_cool": (
            "Przełącz tryb z powrotem na Chłodzenie i ustaw {value}, jeśli temperatura jest "
            "inna. Ten krok nie jest mierzony."
        ),
        "guide_mode_heat": "Ustaw tryb Grzanie (słońce).",
        "guide_mode_dry": "Ustaw tryb Osuszanie (kropla).",
        "guide_mode_fan": "Ustaw tryb Wentylator (sam nawiew).",
        "guide_mode_auto": "Ustaw tryb Auto.",
        "guide_mode_cool": "Ustaw z powrotem tryb Chłodzenie (śnieżynka).",
        "guide_fan_speed_silent": (
            "Ustaw wentylator na bieg cichy (Mute, najniższy). Pomiń, jeśli go nie ma."
        ),
        "guide_fan_speed_low": "Ustaw wentylator na bieg niski (Low).",
        "guide_fan_speed_medium_low": (
            "Ustaw wentylator na bieg średnio-niski (Mid-low). Pomiń, jeśli go nie ma."
        ),
        "guide_fan_speed_medium": "Ustaw wentylator na bieg średni (Mid).",
        "guide_fan_speed_medium_high": (
            "Ustaw wentylator na bieg średnio-wysoki (Mid-high). Pomiń, jeśli go nie ma."
        ),
        "guide_fan_speed_high": "Ustaw wentylator na bieg wysoki (High).",
        "guide_fan_speed_turbo": (
            "Ustaw wentylator na najwyższy bieg (Strong albo Turbo). Pomiń, jeśli go nie ma."
        ),
        "guide_fan_speed_auto": "Ustaw wentylator z powrotem na Auto.",
        "guide_swing_vertical_on": (
            "Włącz tylko wachlowanie pionowe (góra-dół); poziome zostaw wyłączone."
        ),
        "guide_swing_vertical_off": "Wyłącz wachlowanie pionowe.",
        "guide_swing_horizontal_on": (
            "Włącz tylko wachlowanie poziome (lewo-prawo). Pomiń, jeśli go nie ma."
        ),
        "guide_swing_horizontal_off": "Wyłącz wachlowanie poziome.",
        "guide_turbo_on": "Włącz Turbo (przycisk Turbo). Pomiń, jeśli go nie ma.",
        "guide_turbo_off": "Wyłącz Turbo.",
        "guide_eco_on": "Włącz Eco. Pomiń, jeśli go nie ma.",
        "guide_eco_off": "Wyłącz Eco.",
        "guide_quiet_on": (
            "Włącz tryb cichy (Mute albo Sleep, jeśli to osobny przycisk). Pomiń, jeśli go nie ma."
        ),
        "guide_quiet_off": "Wyłącz tryb cichy.",
        "guide_i_feel_on": (
            "Włącz I FEEL (czujnik w pilocie). Zwykle działa tylko z pilota; pomiń, jeśli go "
            "nie ma."
        ),
        "guide_i_feel_off": "Wyłącz I FEEL.",
        "guide_fresh_on": "Włącz świeże powietrze (Fresh). Pomiń, jeśli model go nie ma.",
        "guide_fresh_off": "Wyłącz świeże powietrze.",
        "guide_fresh_fan_low": (
            "Ustaw wentylator świeżego powietrza na niski (Low); to może włączyć Fresh. "
            "Pomiń, jeśli go nie ma."
        ),
        "guide_fresh_fan_medium": "Ustaw wentylator świeżego powietrza na średni (Mid).",
        "guide_fresh_fan_high": "Ustaw wentylator świeżego powietrza na wysoki (Strong).",
        "guide_fresh_fan_auto": "Ustaw wentylator świeżego powietrza na Auto.",
        "guide_fresh_fan_off": "Wyłącz wentylator świeżego powietrza (Off).",
        "guide_light_off": (
            "Wyłącz podświetlenie wyświetlacza (Light albo Display). Pomiń, jeśli go nie ma."
        ),
        "guide_light_on": "Włącz z powrotem podświetlenie wyświetlacza.",
        "guide_beep_off": "Wyłącz sygnał dźwiękowy (Beep albo Sound). Pomiń, jeśli go nie ma.",
        "guide_beep_on": "Włącz z powrotem sygnał dźwiękowy.",
        "guide_health_on": "Włącz Health (jonizator). Pomiń, jeśli go nie ma.",
        "guide_health_off": "Wyłącz Health.",
        "guide_cleaning_on": (
            "Włącz samoczyszczenie (Clean). Pomiń, jeśli go nie ma; może zacząć cykl czyszczenia."
        ),
        "guide_cleaning_off": "Od razu wyłącz samoczyszczenie.",
        "guide_gentle_wind_on": (
            "Włącz łagodny nawiew (Gentle wind albo Soft wind). Pomiń, jeśli go nie ma."
        ),
        "guide_gentle_wind_off": "Wyłącz łagodny nawiew.",
        "guide_sleep_on": (
            "Włącz tryb snu (Sleep; gdy jest kilka rodzajów, wybierz standardowy)."
            " Pomiń, jeśli go nie ma."
        ),
        "guide_sleep_off": "Wyłącz tryb snu.",
        "guide_auto_brightness_off": (
            "Wyłącz automatyczną jasność wyświetlacza (Auto brightness). Pomiń, jeśli jej nie ma."
        ),
        "guide_auto_brightness_on": "Włącz z powrotem automatyczną jasność wyświetlacza.",
        "guide_anti_mould_on": (
            "Włącz ochronę przed pleśnią (Anti-mildew). Pomiń, jeśli jej nie ma."
        ),
        "guide_anti_mould_off": "Wyłącz ochronę przed pleśnią.",
        "guide_anti_frost_on": (
            "Włącz ochronę przed zamarzaniem (Anti-frost albo grzanie 8 °C). Pomiń, jeśli"
            " jej nie ma albo nie jest dostępna w tym trybie."
        ),
        "guide_anti_frost_off": "Wyłącz ochronę przed zamarzaniem.",
        "guide_louver_vertical_top": (
            "Ustaw żaluzję pionową na stałe w górnym położeniu (położenie pionowe). Pomiń,"
            " jeśli tego nie ma."
        ),
        "guide_louver_vertical_bottom": "Ustaw żaluzję pionową w dolnym położeniu.",
        "guide_louver_vertical_off": "Wyłącz z powrotem stałe położenie pionowe.",
        "guide_louver_horizontal_left": (
            "Ustaw żaluzję poziomą na stałe skrajnie w lewo (położenie poziome). Pomiń,"
            " jeśli tego nie ma."
        ),
        "guide_louver_horizontal_right": "Ustaw żaluzję poziomą skrajnie w prawo.",
        "guide_louver_horizontal_off": "Wyłącz z powrotem stałe położenie poziome.",
        "guide_other_change": (
            "Zmień jedną funkcję, której skrypt nie wymienił (w Smart Life albo pilotem)."
            " Pomiń, jeśli nie ma takiej."
        ),
        "guide_other_restore": "Ustaw tę funkcję z powrotem tak, jak była.",
        "capture_meter_prompt": (
            "[{step}/{total}] {instruction}\n  kWh (Enter = nie mam gniazdka, q = zakończ): "
        ),
        "capture_confirm_prompt": (
            "  Czy klimatyzator to zrobił? t = tak, n = nie, Enter = nie wiem: "
        ),
        "capture_command_result": "  komenda bramki: {status}",
        "capture_verdict": "  {function} = {value}: {verdict}",
        "capture_no_profile": (
            "urządzenie {device} nie ma używalnego profilu; weryfikacja go wymaga"
        ),
        "unknown_mode": "nieznany tryb capture: {mode} (dozwolone: {allowed})",
        "verdict_match": "zgodne z profilem",
        "verdict_match_with_others": "zgodne z profilem, zmieniły się też inne DP",
        "verdict_mismatch": "NIEZGODNE z profilem",
        "verdict_not_visible": "zmiana niewidoczna",
        "verdict_already_set": "wartość już była ustawiona",
        "capture_energy_summary": "energia: DP {dp} wyłączony {off} -> obciążenie {load} ({kind})",
        "capture_energy_meter": "gniazdko: {kwh} kWh w czasie obciążenia",
        "capture_energy_meter_all": "gniazdko: {kwh} kWh od początku do końca obciążenia",
        "capture_energy_none": "energia: żaden DP nie śledził obciążenia",
        "guide_verify_set": "Ustaw {function}: {value}.",
        "guide_verify_on": "Włącz: {function}.",
        "guide_verify_off": "Wyłącz: {function}.",
        "guide_verify_write_set": (
            "Bramka ustawi {function}: {value}. Zatwierdź i patrz na klimatyzator."
        ),
        "guide_verify_write_on": "Bramka włączy: {function}. Zatwierdź i patrz na klimatyzator.",
        "guide_verify_write_off": "Bramka wyłączy: {function}. Zatwierdź i patrz na klimatyzator.",
        "guide_energy_meter_start": (
            "Odczytaj gniazdko z pomiarem energii i wpisz stan licznika w kWh. Zostaw puste, "
            "jeśli nie masz gniazdka."
        ),
        "guide_energy_off": "Wyłącz klimatyzator i nie dotykaj go do końca odliczania.",
        "guide_energy_meter_off": (
            "Wpisz teraz stan licznika gniazdka w kWh. Przegapiony odczyt pomiń: skala "
            "zostanie policzona z pierwszego i ostatniego."
        ),
        "guide_energy_load": (
            "Włącz klimatyzator: Chłodzenie 16 °C (Grzanie 30 °C, jeśli w pokoju jest "
            "chłodno), wentylator na najwyższy bieg. Nie dotykaj go do końca odliczania; "
            "sprężarka powinna pracować."
        ),
        "guide_energy_meter_load": (
            "Wpisz teraz stan licznika gniazdka w kWh, zanim zmienisz cokolwiek w klimatyzatorze."
        ),
        "guide_energy_restore": (
            "Przywróć stan bazowy: Chłodzenie, {value}, wentylator Auto. Ten krok nie jest "
            "mierzony."
        ),
        "fn_power": "zasilanie",
        "fn_target_temperature": "temperatura zadana",
        "fn_mode": "tryb",
        "fn_fan_speed": "wentylator",
        "fn_swing": "wachlowanie",
        "fn_turbo": "Turbo",
        "fn_eco": "Eco",
        "fn_quiet": "tryb cichy",
        "fn_i_feel": "I FEEL",
        "fn_fresh": "świeże powietrze",
        "fn_fresh_fan": "wentylator świeżego powietrza",
        "val_mode_cool": "Chłodzenie",
        "val_mode_heat": "Grzanie",
        "val_mode_dry": "Osuszanie",
        "val_mode_fan": "Wentylator",
        "val_mode_auto": "Auto",
        "val_fan_auto": "Auto",
        "val_fan_silent": "Cichy (Mute)",
        "val_fan_low": "Niski",
        "val_fan_medium_low": "Średnio-niski",
        "val_fan_medium": "Średni",
        "val_fan_medium_high": "Średnio-wysoki",
        "val_fan_high": "Wysoki",
        "val_fan_turbo": "Najmocniejszy (Turbo)",
        "val_fan_off": "Wyłączony",
        "val_swing_off": "wyłączone",
        "val_swing_vertical": "tylko pionowe",
        "val_swing_horizontal": "tylko poziome",
        "val_swing_both": "pionowe i poziome",
        "val_louver_off": "bez pozycji",
        "val_louver_top": "u góry",
        "val_louver_upper": "wyżej",
        "val_louver_middle": "środek",
        "val_louver_lower": "niżej",
        "val_louver_bottom": "na dole",
        "val_louver_left": "w lewo",
        "val_louver_left_centre": "lekko w lewo",
        "val_louver_centre": "środek",
        "val_louver_right_centre": "lekko w prawo",
        "val_louver_right": "w prawo",
        "capture_collecting": "zbieranie zmian przez {seconds} s ...",
        "capture_step_result": "{function} / {source}: {status} {dps}",
        "capture_size_limit": "plik sesji osiągnął {limit} bajtów; sesja kończy się tutaj",
        "capture_quit": "sesja zakończona; zebrane kroki są zapisane",
        "capture_summary": "podsumowanie",
        "capture_summary_line": "{status}: {functions}",
        "source_remote": "pilot",
        "source_smart_life": "aplikacja Smart Life",
        "base_unreadable": "{path} nie jest czytelnym profilem",
        "profile_id_needed": "podaj --profile-id albo --base",
        "compare_title": "Porównanie z profilem bazowym (ustalenia: {count}):",
        "compare_mismatch": "  NIEZGODNE  {function} ({values}): {detail}",
        "compare_write_not_seen": (
            "  SPRAWDŹ    {function}: klimatyzator nie wykonał zapisu bramki ({values})"
        ),
        "compare_write_confirmed": (
            "  ZAPIS OK   {function} ({values}): pewność device_confirmed_change"
        ),
        "compare_read_confirmed": "  ODCZYT OK  {function} ({values})",
        "compare_measured": "  POMIAR     {function}: surowy DP {values}, odczyty: {detail}",
        "compare_other_dp": "  INNY DP    {function}: {detail} (bez zmian)",
        "compare_new_function": "  NOWA       {function}: {detail}",
        "compare_hypothesis_confirmed": (
            "  POTWIERDZONA {function}: {detail} (hipoteza; tylko w panelu, kanał SUPLA w S7)"
        ),
        "compare_energy": "  ENERGIA    {function}: {detail} (funkcja ukryta)",
        "compare_not_checked": "  -          {function}: nie sprawdzona w tych sesjach",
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
        "status_process": "proces SUPLA: {state}",
        "status_channel_set_restarts": "restarty po zmianie zestawu kanałów: {count}",
        "status_blocked": "proces SUPLA jest zablokowany ({code}): {text}",
        "blocked_identity_corrupt": (
            "plik /data/supla/identity jest uszkodzony; przywróć go z kopii "
            "(docs/next-steps/nas-deployment.md), potem docker compose restart"
        ),
        "blocked_identity_missing": (
            "brakuje pliku /data/supla/identity, choć bramka była już zarejestrowana; przywróć "
            "go z kopii (docs/next-steps/nas-deployment.md), potem docker compose restart. Nowe "
            "urządzenie w SUPLA Cloud wymaga usunięcia także channels-registered.json"
        ),
        "blocked_channel_registry_corrupt": (
            "plik /data/supla/channels-registered.json jest uszkodzony; przywróć go z kopii "
            "(docs/next-steps/nas-deployment.md), potem docker compose restart"
        ),
        "blocked_reset_in_progress": (
            "reset tożsamości został przerwany; docker compose restart dokończy go albo wycofa"
        ),
        "blocked_io_error": (
            "nie udało się dokończyć przerwanego resetu tożsamości; przenieś ręcznie pliki "
            "wymienione w logu bramki (docs/next-steps/nas-deployment.md), potem docker compose "
            "restart"
        ),
        "blocked_unknown": (
            "sprawdź log bramki (docker compose logs) i docs/next-steps/nas-deployment.md, "
            "potem docker compose restart"
        ),
        "status_reset_hint": (
            "po włączeniu rejestracji w SUPLA Cloud zarejestruj bramkę od nowa poleceniem: "
            "gateway supla-identity reset --confirm <gateway.name z gateway.yaml>"
        ),
        "status_channel_conflict": (
            "numer kanału zajmuje kanał innego typu; zresetuj tożsamość "
            "(gateway supla-identity reset) albo przywróć poprzednie urządzenie"
        ),
        "status_limit_1b": (
            "ograniczenie: tryby dry i fan są widoczne w aplikacji SUPLA jako OFF; aby ich użyć, "
            "wybierz tryb, potem OFF, albo użyj pilota lub panelu; w harmonogramie tygodniowym "
            "punkt z OFF wyłącza urządzenie"
        ),
        "identity_reset_done": (
            "tożsamość SUPLA zresetowana; stare pliki są w /data/supla/{backup}"
        ),
        "identity_reset_next": (
            "bramka zarejestruje się teraz jako nowe urządzenie: upewnij się, że rejestracja "
            "urządzeń jest włączona w SUPLA Cloud, a potem dodaj urządzenie do swojego konta"
        ),
        "identity_reset_invalid": "--confirm wymaga nazwy bramki (gateway.name w gateway.yaml)",
        "identity_reset_confirm_mismatch": (
            "potwierdzenie nie zgadza się z gateway.name w gateway.yaml; nic nie zostało zmienione"
        ),
        "identity_reset_supla_not_rejected": (
            "SUPLA Cloud nie odrzucił tej bramki; reset służy tylko do odrzuconej rejestracji; "
            "nic nie zostało zmienione"
        ),
        "identity_reset_device_busy": "Proces SUPLA się restartuje. Spróbuj ponownie za minutę.",
        "identity_reset_reset_timeout": (
            "reset nie skończył się w 20 s i został wycofany; zostaje stara tożsamość; "
            "spróbuj ponownie"
        ),
        "identity_reset_io_error": (
            "błąd pliku przerwał reset; zostaje stara tożsamość; sprawdź log bramki i "
            "docs/next-steps/nas-deployment.md"
        ),
        "backup_password_prompt": "hasło kopii: ",
        "backup_password_again": "to samo hasło jeszcze raz: ",
        "backup_password_needed": (
            "potrzebne hasło: uruchom w terminalu (docker exec -it) albo podaj --password-file"
        ),
        "backup_password_file": "nie można odczytać pliku z hasłem {path}",
        "backup_password_mismatch": "hasła się różnią; nic nie zostało zapisane",
        "backup_password_length": "hasło kopii musi mieć od {minimum} do {maximum} znaków",
        "backup_created": "zapisano kopię: {path} ({size} bajtów)",
        "backup_contents": (
            "utworzona {created} przez bramkę {version}: plików {files}, bajtów {size}"
        ),
        "backup_entries": "zastępuje w /data: {entries}",
        "backup_store_keyfile": "magazyn sekretów i jego klucz są w kopii",
        "backup_store_password": (
            "magazyn sekretów po odtworzeniu wymaga tego samego GATEWAY_SECRET_STORE_PASSWORD"
        ),
        "backup_store_none": "w kopii nie ma magazynu sekretów",
        "backup_keep_safe": (
            "skopiuj plik poza ten komputer, a hasło trzymaj osobno; bez hasła kopii nie da się "
            "otworzyć"
        ),
        "backup_none": "brak kopii w /data/backups",
        "backup_ok": "kopia się otwiera i każdy plik zgadza się z sumą kontrolną",
        "backup_restore_confirm": "odtworzenie zastępuje dane bramki: dodaj --confirm",
        "backup_staged": "kopia sprawdzona i przygotowana w /data/restore-pending",
        "backup_restart": (
            "uruchom ponownie kontener (docker compose restart); przy starcie bramka wstawi kopię, "
            "a zastąpione pliki przeniesie do /data/restore-previous-<czas>"
        ),
        "backup_not_a_backup": "to nie jest kopia bramki",
        "backup_unknown_format": "nieznany format kopii {detail}",
        "backup_wrong_password": "złe hasło",
        "backup_damaged": "kopia jest uszkodzona ({detail})",
        "backup_too_large": "kopia jest większa, niż to dozwolone",
        "backup_read_failed": "nie można odczytać kopii ({detail})",
        "backup_write_failed": "nie można zapisać ({detail})",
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
