---
inclusion: always
---

# Architecture map

Full map: `docs/dev/index.md`; details: `docs/architecture.md`,
`docs/ipc-protocol.md`, `docs/panel.md`, `docs/adr/index.md`.

## Processes (one container, UID 10001, `network_mode: host`)

- `tini` (PID 1) → `gateway run`: Python core (`gateway/runtime.py`). It
  talks to the air conditioners over Tuya LAN and supervises the SUPLA
  process by exit code (0 stop, 1 restart with backoff, 3 restart now after a
  channel set change, 4 blocked).
- `supla-gateway`: C++ on `supla-device` v26.12 (`supla/src/`), the only
  part that talks to SUPLA Cloud.
- Local panel: aiohttp inside the core process, port 9040 (`gateway/panel/`).
- CLI `gateway ...` via `docker exec`, through the admin socket.

## Contracts

| Id | What | Source of truth |
|---|---|---|
| C1 | transport | `gateway/transport/base.py` |
| C2 | device profile | `contracts/device-profile.schema.json` |
| C3 | bridge core ↔ SUPLA process, v2 only, JSON Lines on `/run/gateway/bridge.sock` | `contracts/bridge-v2.schema.json`, `contracts/bridge-cases/` |
| C4 | panel API | `contracts/panel-openapi.yaml` |
| C5 | admin socket `/run/gateway/admin.sock` | `gateway/admin/server.py` |
| C6 | `gateway.yaml` | `contracts/gateway-config.schema.json` |
| C7 | core API | `gateway/core.py` |

Changes stay backward compatible (additive only).

## Where to change what

| Change | Place |
|---|---|
| CLI command | `gateway/cli.py`, `gateway/diagnostics/` |
| device connection, discovery | `gateway/transport/` |
| state, commands, batches | `gateway/state/` (a queued write of a batch whose commands all ended is cancelled: `StateSync._drop_stale_write`) |
| settings of a unit that is off (held, written 2 s after `power` is true) | `gateway/state/statesync.py` (`_to_hold`, `_apply_held`, `START_FIELDS`, `RUNS_WHEN_OFF`), file `gateway/held.py`, core `drop_held`, API `DELETE /devices/{id}/held`, panel `components/held.js` and `shownValue().held`; the bridge shows held values as the state |
| SUPLA process commands (one pending per device, user change kept after the result) | `supla/src/app.cc` (`PollUserChanges`, `FinishCommand`, `ApplyConfirmedAfterCommand`) |
| config, channel ranges, extra channels | `gateway/registry/` |
| secrets | `gateway/secrets/` |
| profile meaning of DPs | `profiles/*.yaml`, `gateway/profiles/` (profiles saved from the panel: `/data/profiles/`) |
| device health (S9), journal, support bundle | `gateway/panel/static/js/screens/device-health.js`, API in `gateway/panel/api.py` (`get_journal`, `export_journal`, `get_quality`, `get_comparison`, `check_connection`, `update_connection`, `support_bundle`), journal `gateway/journal.py` + table `events` in `gateway/history.py`, call stats `CallStats` in `gateway/state/supervisor.py`, core `device_journal` / `connection_quality` / `device_comparison` / `check_connection` / `update_connection` |
| encrypted backup of `/data` and its restore | `gateway/backup.py` (format GWBK 1, `create_backup`, `verify_backup`, `stage_restore`, `apply_pending_restore`), CLI `gateway/diagnostics/backup_commands.py`, restore at start in `Gateway._apply_restore` (`gateway/runtime.py`, before `CoreRuntime.open`), core `create_backup` / `backups` / `backup_file`, API `list_backups`, `create_backup`, `download_backup`, panel `components/backup.js` (S5) |
| changed DP set or protocol of a device (firmware update) | `gateway/dp_watch.py` (`DpWatchStore`, `data/device-dps.json`: baseline = union of 10 reads, a DP missing in 60 reads of a unit that is not off or another protocol in 3), `StateSync.status_observer` (connect and poll reads), core `_observe_status`, `dp_change`, `accept_dp_change`, API `accept_dp_change`, panel `components/dp-change.js` (S3) |
| device name and pictures (`image`, `image_off` while turned off; S7 settings, S3, S5) | `gateway/panel/static/js/screens/devices.js` (settings row), `components/picture.js`, API `rename_device`, `get_device_image`, `upload_device_image`, `remove_device_image` in `gateway/panel/api.py` (served with `IMAGE_CSP`), core `rename_device` / `set_device_image` / `remove_device_image` / `device_image`, store `gateway/device_settings.py`, checks and DXF to SVG `gateway/media.py`; a rename publishes `DeviceUpdated` (panel only, the bridge ignores it) |
| new-device wizard (S8) | `gateway/panel/static/js/screens/new-device.js`, API in `gateway/panel/api.py` (`discover_devices`, `onboarding`, `save_capture_profile`, `change_device_profile`, `device_report`), profile match `gateway/profiles/matching.py`, core `save_profile` / `change_profile` |
| newer version check (daily, ghcr.io tags; information only, never installs) | `gateway/updates.py`, core `update_probe`, C3 `check_update` / `update_info`, `supla/src/update_check.cc` (only the device flag, not the library's update policy), panel `versionCard` in `screens/status.js` |
| an open page loads again after a gateway update | `gateway/panel/static/js/services/version.js` (`PageVersion`), wired in `app.js` (`userIsBusy`: never while typing, in a dialog, in S7 or in a wizard) |
| temperature and energy history | `gateway/history.py` (SQLite: `samples`, `energy`), core `record_history_sample`, `_observe_energy`, panel `components/history.js` |
| capture wizard | `gateway/diagnostics/capture_engine.py` (shared with the panel), steps and base state in `gateway/diagnostics/capture_script.py`, verify script `capture_verify.py`, energy analysis `energy.py`; CLI driver `capture.py`, panel driver `gateway/panel/capture.py` |
| profile proposal, `--base` comparison | `gateway/diagnostics/proposal.py`, `gateway/diagnostics/profile_compare.py` |
| admin socket requests (C5) | `gateway/admin/server.py` (`command` for capture verify), client `gateway/diagnostics/client.py` |
| SUPLA channels, HVAC, modes | `supla/src/hvac_channel.cc`, `supla/src/mode_map.cc` |
| extra channel kinds, captions | `supla/src/channel_adapters.cc` (`kAdapters`, `ChannelCaption`) |
| panel server | `gateway/panel/*.py` |
| panel UI (no build step) | `gateway/panel/static/` |
| image contents | `Dockerfile`, `tools/image-allowlist.txt` |

## Channels per device (fixed range, 16 by default)

Offset 0 HVAC, 1 thermometer, 2 `fan_speed`, 3 `swing`, 4+ `features.*`
(lowest unused offset, alphabetical for new ones). Offsets and kinds never
change; a vanished function stays as an inactive channel (ADR 0007).
Profile type → kind: `boolean` switch, `enum`/`composite` level,
`integer` measurement, `string` none.

## State on `/data` (mode 0700, files 0600, atomic writes)

`channels.json`, `supla/` (identity, config, registered channels, rejected,
blocked-reason, identity backups), `secrets/` (encrypted store),
`config/devices.panel.yaml`, `panel/jwt.key`, `diagnostics/`, `logs/`,
`history.sqlite3` (temperature history), `profiles/` (profiles saved from
the panel), `energy.json` (energy use per day, `gateway/energy.py`), `held-settings.json` (only while settings wait), `device-settings.json` and `device-images/` (names of
`gateway.yaml` devices and pictures from the panel).
`/config/gateway.yaml` is mounted read-only.
