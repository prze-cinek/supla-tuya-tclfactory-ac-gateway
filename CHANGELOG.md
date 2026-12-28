# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The version is
`version` in `pyproject.toml`; `make image` writes it, the full commit and the
commit time into the image labels `org.opencontainers.image.version`,
`.revision` and `.created`. Each entry says whether the data format or the
SUPLA channels change and how to roll back.

## [Unreleased]

## [0.1.38] - 2026-12-28

SUPLA channels do not change. Back up the data directory before the update.
`data/device-settings.json` gets an optional `room_sensor` and
`data/thermostat.json` is new; an older version ignores both.
Before a roll back uncheck "Control the air conditioner": an older version does
not turn a heating unit off. Roll back: the image of 0.1.37.

### Added

- Panel: a room thermometer for a device, off by default. The gateway reads a
  thermometer of another SUPLA device through the SUPLA server or directly in
  the home network (SupLAN) and shows what it would do with two thresholds,
  heating or cooling. Changes of the decision are in the device journal.
- Thermostat by that thermometer, off by default ("Control the air
  conditioner"): the gateway turns the unit on at one threshold and off at the
  other, with a target at least 4 °C past the second one. Each phase lasts at
  least 10 minutes. A change of the power, mode or temperature by hand pauses it
  until "Resume control". Without readings for 15 minutes nothing starts and a
  running unit gets the second threshold as its target. The author's
  first trial with a real account and air conditioner went well; a lost
  thermometer and a restart while heating are checked only in tests.
- Panel API: the source `room` of a change and the thermostat fields of
  `room_sensor` (`contracts/panel-openapi.yaml`).
- Bridge: `room_sensors` and `room_reading` (`contracts/bridge-v2.schema.json`).

## [0.1.37] - 2026-12-28

SUPLA channels and the data do not change. New: SUPLA protocol 30, not yet
checked with a real account. Back up the data directory before the update.
Roll back: the image of 0.1.36.

### Added

- Releases: the release on GitHub has the full source of the image as one file,
  with the submodules, and the changelog section (`tools/release_source.py`).
- Repository: a daily workflow keeps the downloads of the image per day, with a
  chart, on the branch `stats` (`tools/download_stats.py`). The gateway does not
  change.
- Development: `make suplan-probe` runs a separate SUPLA test device that reads
  a thermometer of another device over SupLAN or SUPLA Server (`supla/probe/`).
  It is not in the image and the gateway does not change.

### Changed

- SUPLA: the gateway registers with protocol 30 instead of 27. A server older
  than supla-core v26.12 refuses it; then the gateway connects again with
  protocol 27 by itself. SupLAN stays off. The channels, the data format and
  the bridge do not change.
- Licences: the README, `LICENSE` and the image label now say that the compiled
  `supla-gateway` is GPL-3.0-or-later as a whole (`supla-device` linked with
  OpenSSL 3), while the code of this repository stays MIT. The text of GPL-3.0
  is in `LICENSES/` and in the image.

### Confirmed on real units (2026-12-24)

- Quiet commands of `AC-like-Teta` (DP 16 = `false`): with the setting on, the
  unit does not beep.

## [0.1.36] - 2026-12-23

SUPLA channels and the data do not change. Roll back: the image of 0.1.35.

### Confirmed on real units (2026-12-23)

- Energy use of `AC-like-Teta` agrees with an energy meter; its tile no longer
  says "not confirmed".
- Louver positions of `AC-like-Fresh` and `AC-like-Teta` move as the panel shows.
- A setting chosen while a Fresh unit is off waits for the unit to be turned on,
  without the error E0.

### Changed

- Code: `gateway/core.py` is the package `gateway/core/`, one file per area. The
  API, the log names and the data do not change.
- Docs: `PROJECT_STATUS.md` holds the present state, a checklist for real units
  and the releases since 0.1.24; older entries are in `docs/archive/`.
- Docs: the SUPLA guide lists what was checked on Fresh and Teta and how to
  switch a profile in the panel; the README has new pictures and the energy
  chart; the quick start links to the list of versions (the old link was empty).

## [0.1.35] - 2026-12-23

SUPLA channels do not change. New: the file `data/energy.json` (energy sums) and
the table `energy` in `data/history.sqlite3`.
Roll back: the image of 0.1.34; it ignores both.

### Added

- Panel: the history card of a unit with an energy meter switches between
  temperature and energy: mean power in watts, use per hour or day, power now,
  and a CSV of the measurements (`history/export?kind=energy`). New table
  `energy` in `data/history.sqlite3`; an older version ignores it.
- Panel: energy use of `AC-like-Teta` in "Readings": today, yesterday and the
  last 30 days in kWh. The gateway adds up the 2-minute measurements the unit
  reports (DP 127-129, `profile.energy`), marked "not confirmed" until they are
  compared with an energy meter. What a unit uses while the gateway is stopped
  or offline is not counted.

- Panel: the raw DPS table names DPs that are no functions: of `AC-like-Teta`
  the limits of the target temperature (DP 113, 114), the energy measurement
  (127-129) and the copies (24, 111, 137, 138); of `AC-like-Fresh` the option
  flags (123), the swings and others. New optional `profile.known_dps`.

### Changed

- `AC-like-Teta`: the tiles of the compressor frequency and the outdoor fan are
  gone. The unit does not renew these values while it runs (and does not answer
  a request to), so they showed an old state.

### Fixed

- Panel: no more false warning about missing DPs of a unit that is off. After
  a power cut such a unit can leave out the data of its outdoor unit until it
  is turned on; now only reads of a unit that is not off count as missing.

## [0.1.34] - 2026-12-23

SUPLA channels and data files do not change. The images 0.1.32 and 0.1.33 were
not published (a test of the release run failed, not the gateway); this one
holds their changes. Roll back: the image of 0.1.31.

### Changed

- Panel: a new language needs only its text files and one row in
  `js/services/languages.js`. Texts it does not have yet are shown in English;
  with more than three languages the switch in the header is a list. Polish
  and English look as before.

## [0.1.33] - 2026-12-23

SUPLA channels do not change. A new file `data/held-settings.json` exists only
while settings wait for a unit to be turned on. Roll back: the image of
0.1.32; it ignores the file.

### Changed

- A setting changed while an air conditioner is off no longer goes to the unit
  at once: the fresh air fan set this way started a unit that was off and it
  showed error E0. The gateway keeps the setting, the panel marks it "applied
  after turning on" (with "Cancel changes"), and it is written about 2 s after
  the unit reports it is on, whoever turned it on. This holds for all settings
  and for the SUPLA sliders too. Only turning on (from the panel or SUPLA it
  takes the kept mode and temperature along) and stopping a running fresh air
  fan go at once.

## [0.1.32] - 2026-12-23

SUPLA channels and data files do not change. Roll back: the image of 0.1.31.

### Changed

- Panel: the picture of an air conditioner fades into the other one when it
  is turned on or off, instead of jumping (not with "reduce motion").
- Panel: an open page loads itself again after an update of the gateway, so it
  no longer runs old scripts that miss new texts and drawings. It waits while
  you type, in a dialog, in "Devices" and in the wizards. It works from the
  first update after this version.

## [0.1.31] - 2026-12-22

SUPLA channels do not change. `data/device-settings.json` can hold a second
picture (`image_off`, file `<id>.off.<type>`). Roll back: the image of
0.1.30; it shows the main picture only.

### Added

- Louver positions for `AC-like-Fresh` (DP 126 and 127) and `AC-like-Teta`
  (DP 31 and 34) in the panel, card "Settings": five up-down and five
  left-right positions, each with a small drawing. Panel only, no SUPLA
  channel. The values come from tuya-local and are not yet checked on a unit.
- A second picture of an air conditioner for when it is turned off (S7
  "Settings"). With only one picture, it is always shown.
- Panel, device page: drawings on all choices of "Settings" (fan speed,
  swing, fresh air fan, louvers) and larger mode icons. "Readings" now sits
  under "Functions" on a wide screen.
- Profiles: `read_as` says how a function reads a DP value of another
  function on the same DP. On Teta a fixed louver position reads as swing
  off.

## [0.1.30] - 2026-12-22

SUPLA channels and data files do not change. Roll back: the image of 0.1.29.

### Added

- Quiet commands for `AC-like-Teta` (panel S7 "Settings", off by default):
  with the setting on, every write also turns the beep off (DP 16). Not yet
  checked on a unit.

## [0.1.29] - 2026-12-22

SUPLA channels and data files do not change. New: one request a day to
ghcr.io, see below. Roll back: the image of 0.1.28.

### Added

- The gateway checks once a day whether a newer version is published and
  shows it on "Status" in the panel, with a dot in the menu, the list of
  changes and update steps. In SUPLA Cloud, "Check available updates" on the
  page of the gateway gives the same answer. Nothing is installed by itself.
  `GATEWAY_UPDATE_CHECK=false` switches the check off.

### Changed

- SUPLA Cloud shows the version of the gateway as the firmware version.

## [0.1.28] - 2026-12-22

The SUPLA channels stay the same; the thermostats get a new temperature range
in SUPLA Cloud after the first connection. In `data/supla/`, set points of
weekly schedule programs outside the range are moved to its limit. Other data
files do not change. Roll back: the image of 0.1.27.

### Fixed

- The SUPLA thermostat has the temperature range of the profile (16–31 °C)
  instead of the library's 5–40 °C, also on channels registered before.
  Weekly schedule programs outside the range are moved to its nearest limit.
- "Search" in the panel and `gateway discover` find units with protocol 3.5:
  these announce themselves only when asked, so the gateway now asks.

### Changed

- Only the four newest versions of the image stay on ghcr.io; a release
  removes the older ones. Their code and tags stay in git.

## [0.1.27] - 2026-12-22

SUPLA channels and data files do not change; the gateway works as in 0.1.26.
Roll back: the image of 0.1.26 (amd64 only).

### Added

- The image is published for arm64 too (64-bit ARM, for example a Raspberry
  Pi 4 or 5 with a 64-bit system); Docker picks the right one. Both
  architectures are built and tested on their own runner before a release.
- Pictures of the panel in `README.md` and `README.pl.md` (`docs/img/`),
  taken on simulated devices with made-up data.

### Changed

- A push of the image that ghcr.io refuses is tried up to three times.

## [0.1.26] - 2026-12-22

SUPLA channels and data files do not change. Roll back: the image of 0.1.25.

### Fixed

- Restore of a backup with the history: the `history.sqlite3-wal` file left
  by a hard stop goes to `restore-previous-<time>/` with the old history.
  SQLite could write it into the restored one and damage it.
- A backup over the limits of the restore (10 000 files, 2 GiB) is refused
  when it is made, not when it is needed.
- The backup says correctly whether the secret store needs
  `GATEWAY_SECRET_STORE_PASSWORD`, also with an old `store.key` in place.
- A missing `data/supla/identity` of a gateway that was already registered
  stops the SUPLA process (`blocked`, `identity_missing`). The gateway used
  to register again as a new device. To ask for a new device on purpose,
  remove `channels-registered.json` too.
- History: a wrong clock deletes at most one day of samples per hour, not
  everything at once.
- A DXF picture with a huge arc angle no longer hangs the conversion.
- Live raw values in the panel: the keep-alive goes out also while only
  other devices report.
- A message to the core that was sent only in part ends the connection and
  the SUPLA process connects again. The next message was glued to it.

### Changed

- A release is published only after all checks and browser tests pass on
  GitHub.

## [0.1.25] - 2026-12-22

SUPLA channels and data files do not change. Roll back: the image of 0.1.24.

### Fixed

- Two changes of the devices at the same moment (for example adding one
  while another is renamed) no longer write over each other. The added
  device could disappear from the file, or one could be saved twice and be
  rejected after a restart.
- History: a full disk or another failure of the volume at the start no
  longer moves the history file aside. The gateway tries to open it again
  every 5 minutes, and samples that cannot be written wait in memory (up to
  20 000). Damage found inside the file is now recognised; its check was
  ignored before.
- A log line of the SUPLA process over 64 KiB is dropped with a warning. It
  used to stop the supervision of that process without a trace.

### Security

- A panel without a password answers only to IP addresses, names without a
  dot, `localhost`, `.local`, `.lan`, `.home`, `.internal`, `.home.arpa` and
  the hosts of `GATEWAY_PANEL_PUBLIC_ORIGIN`. A foreign web page could
  otherwise reach it through the browser (DNS rebinding). A panel with a
  password works as before.

## [0.1.24] - 2026-12-22

SUPLA channels do not change. `data/supla/config.json` gets one new key per
thermostat (`<channel>_gw_sched_on`), which older versions ignore. After this
update check the weekly schedule in the SUPLA app once: 0.1.23 did not save
that it was on. Roll back: the image of 0.1.23.

### Fixed

- A start of the SUPLA process while an air conditioner was running sent it
  `auto` at 23 C. The library gives a channel without a mode its default
  one; the confirmed state is now applied again right after the start.
- An air conditioner that was away for about 3.5 days was never connected
  again until a restart of the gateway (overflow in the reconnect backoff).
- The weekly schedule of SUPLA stays on after a restart of the gateway or of
  the SUPLA process. Until now the restart switched the channel to manual
  mode.
- A countdown set in SUPLA ("cool for one hour") ended as soon as the air
  conditioner confirmed the command, so nothing happened after the hour. It
  now goes on until its end, or until another mode is set outside SUPLA.
  It is not kept over a restart; the weekly schedule behind it is.
- The first command after the connection to an air conditioner had dropped
  was lost, and the unit looked online for up to 60 s. The gateway now
  reconnects as soon as it notices the drop, and sends a command once more
  only when it is certain that nothing reached the unit.
- `gateway health`, which Docker runs every 5 s, takes about 0.02 s of CPU
  time instead of 0.9 s (measured on the development computer). It no longer
  loads the whole program, and the image contains compiled Python modules
  (about 15 MB more on disk).

### Changed

- Panel S3: a function has one fixed card, order, icon and control for every
  profile (`FEATURES` in `device.js`), no longer chosen by how the unit
  stores it. Gentle wind and quiet of `AC-like-Teta` are now switches in
  "Functions", like on `AC-like-Fresh`; read-only states there go two in a
  row on a wide screen. The commands, SUPLA channels and
  data files do not change. The rule is in the Kiro steering files.

## [0.1.23] - 2026-12-21

Anti-mould and gentle wind of the Teta profile from a capture session.
SUPLA channels and data files do not change. Roll back: the image of
0.1.22.

### Added

- Profile `AC-like-Teta`: anti-mould (DP 9) and gentle wind (DP 123) as
  panel switches, from the capture session of 2026-12-21 (`device_read`,
  `local_only`; no gateway write checked yet). The session also showed that
  "quiet" (DP 126) is Smart Life's sleep mode; the name and SUPLA channel 5
  stay. SUPLA channels do not change by themselves.

## [0.1.22] - 2026-12-21

The device screen gets a separate "Readings" card. SUPLA channels and data
files do not change. Roll back: the image of 0.1.21.

### Changed

- Panel S3: the "Functions and readings" card is split. "Functions" (next
  to the settings) keeps the switches and the read-only states of
  functions; "Readings" spans the width under them with the read-only
  numbers, texts and the "not confirmed" values in columns, so the right
  card no longer grows far past the settings.

## [0.1.21] - 2026-12-21

The gateway version in the panel header. SUPLA channels and data files do
not change. Roll back: the image of 0.1.20.

### Added

- Panel: the gateway version in the header, next to the name (under it below
  1100 px); a password-protected panel shows it after the login.

## [0.1.20] - 2026-12-21

tuya-local's sensors of the Teta profile as read-only panel tiles. SUPLA
channels and data files do not change. Roll back: the image of 0.1.19.

### Added

- Profile `AC-like-Teta`: tuya-local's sensors as read-only panel tiles
  marked "not confirmed" (filter DP 110, outdoor temperature DP 116,
  outdoor fan DP 117, compressor frequency DP 119 in Hz). SUPLA channels do
  not change.

## [0.1.19] - 2026-12-21

Light, UV and gentle wind of the Fresh profile, tuya-local's sensors as
read-only panel tiles and new capture steps. SUPLA channels do not change by
themselves (the new switches are panel only; each can get a channel in S7).
Data files do not change. Roll back: the image of 0.1.18.

### Added

- Profile `AC-like-Fresh`: light (bit `0x0008` of DP 123), UV sterilisation
  (`0x0020`) and gentle wind (`0x8000`, cooling only) as panel switches,
  beep (`0x0010`) as a read-only panel value, from the capture session of
  2026-12-21 (`device_read`, `local_only`; no gateway write checked yet).
  SUPLA channels do not change by themselves.
- Profile `AC-like-Fresh`: tuya-local's sensors as read-only panel tiles
  marked "not confirmed" (fault code DP 20, dirty filters DP 131 and 103,
  air quality DP 125, PM2.5 DP 101, eco temperature DP 130); louver
  positions (DP 126/127) and DP 119, 120, 129, 132 as hidden hypotheses.
- Capture wizard: steps for automatic display brightness, anti-mould,
  frost protection and the fixed vertical and horizontal louver positions.
- Panel S3: switches first, then readings, then the not confirmed ones; on
  a phone the switch alone shows the state and "not confirmed" goes under
  the value; a dirty filter reads yes / no; PM2.5 in µg/m³.

### Changed

- A read-only hypothesis may be a visible panel tile (`local_only`); it is
  never a SUPLA channel choice and the profile match no longer counts
  hypotheses.
- Quiet commands of `AC-like-Fresh` checked on the unit: with the setting
  on, a command from the panel no longer beeps. Docs and the Kiro steering
  files (`device-profiles.md`, `panel-ui.md`) describe `mask`,
  `quiet_command` and the levels confirmed in 0.1.17.

## [0.1.18] - 2026-12-20

Eco and sleep mode of the Fresh profile, bit functions in profiles and
quiet commands. SUPLA channels do not change by themselves (eco and sleep
are panel only; eco can get a channel in S7). Data files: an optional
`quiet_commands` per device in `data/device-settings.json`, ignored by
older versions. Rollback: the image of 0.1.17.

### Added

- Profiles: `mask` (a hex string such as `"0001"`, `boolean` only) makes a
  function one bit of a DP that holds a hex string of flags. A write
  changes only those bits of the last read value; a command for it waits
  until the DP has been read. `profile.quiet_command` names the bit that
  silences the unit.
- Panel S7 "Settings": "Quiet commands" (`POST
  /api/v1/devices/{id}/quiet-commands`, field `quiet_commands` of a device):
  every write of the gateway also carries the profile's no-beep value.
  Off by default and not yet checked on a unit.
- Profile `AC-like-Fresh`: eco as bit `0x0001` of DP 123 (a panel switch,
  `local_only`, `device_read`; seen in two capture sessions, no gateway
  write checked yet) and sleep mode (DP 105) as a read-only panel tile,
  from the capture session of 2026-12-20. The other bits of DP 123 from
  tuya-local (display, beep, cleaning, UV, auto brightness, anti-mould,
  frost protection, gentle wind) are hidden hypotheses; the beep bit is
  the profile's `quiet_command`.

### Fixed

- Panel S3: "not confirmed" marks only a value whose function has no level
  1-3 evidence (the capability carries `unconfirmed: true`), not every
  read-only value such as the room humidity.

## [0.1.17] - 2026-12-20

Writes checked on real units. Nothing changes for SUPLA channels or data
files: every function was already writable. Rollback: the image of 0.1.16.

### Changed

- Profiles `AC-like-Fresh` and `AC-like-Teta`: the author's write check of
  2026-12-19 confirmed every writable function on the unit (Fresh: target
  temperature, mode, fan speed, swing, fresh-air fan; Teta: power, target
  temperature, mode, fan speed, swing, eco, quiet). Their evidence level is
  now `device_confirmed_change` with physical confirmation `write`; the
  README tables and `docs/research/dps-evidence-table.md` say the same.

## [0.1.16] - 2026-12-19

TV mode of the panel and lighter first load. Nothing changes for SUPLA
channels or data files. Rollback: the image of 0.1.15 (no file format
changes).

### Added

- Panel TV mode (`#/tv`, button "TV mode" in S2): full screen, one large
  card per unit with power, target temperature and modes, driven by a TV
  remote alone (arrows, OK, +/-, Back). Its styles load with the screen.

### Changed

- Panel texts: the core dictionary `i18n/<lang>.json` loads first, the
  texts of screens S3-S9 load with the screen from `i18n/<lang>/<part>.json`.
  The first load is about 40 KB lighter.

## [0.1.15] - 2026-12-19

Pausing one unit's connection, so a test on another computer can use it
while the NAS keeps the rest. Nothing changes for SUPLA channels or data
files. Rollback: the image of 0.1.14 (no file format changes; a pause is
kept only in memory).

### Added

- Panel S7 "Pause the connection": the gateway leaves a unit's one local
  connection to another program for 15 min to 2 h (API 1-720 min,
  `POST /devices/{id}/pause`, 409 `pause_refused`) and connects again by
  itself; "Connect now" ends it early. Devices get `paused_until`. Kept in
  memory only: a restart ends it.
- `tools/dev-takeover.sh`: take a unit from the NAS for a test on this
  computer and give it back at the end (`api`: pause one device and renew
  it; `ssh`: stop and start the whole container).

## [0.1.14] - 2026-12-18

How much room the SUPLA channel range has left, and confirmed hypotheses
as panel-only functions. Nothing changes for channels already given.
Rollback: the image of 0.1.13 (`channels.json` and
`device-settings.json` keep their format; the new device fields are only
read by the panel).

### Added

- Panel S7, "Channels in SUPLA": "Free places for extra function channels:
  N of M" for the device's range. With no place left a function that never
  had a channel cannot be checked; the API refuses it with 409
  `channel_range_full`. Devices get `supla_channel_room` and
  `supla_channels[].has_channel`.
- `propose-profile --base` and the panel's "Compare with the profile":
  a hidden hypothesis that the sessions saw change on its DP is confirmed
  (`hypothesis_confirmed`) as a visible function with `local_only: true`,
  so its SUPLA channel is a choice in S7.

### Changed

- A function that finds no free channel in its range
  (`extra_channel_range_full`) is now an error in "Recent errors" of S1,
  not only a warning in the log.

## [0.1.13] - 2026-12-18

Hypotheses from the tuya-local device files in both profiles and a way to
confirm them from the wizard. Nothing visible changes in SUPLA: the
hypotheses are hidden functions. Rollback: the image of 0.1.12 (the
profiles ship in the image; no data file changes).

### Added

- Hypotheses from the tuya-local device files in both profiles, as hidden
  functions (no tile, no SUPLA channel; a name in the raw DPS table of S5):
  Fresh DP 20 fault code, 103 and 131 dirty filters, 105 sleep; Teta DP 7
  fan auto, 9 anti-mould, 110 filter, 116 outdoor temperature, 117 outdoor
  fan, 119 compressor frequency, 123 gentle wind; Fresh eco somewhere in DP
  123 and Teta sleep without a DP yet. The evidence table has
  the comparison (DP 123 of Fresh is probably a bit mask with eco on
  `0x0001`; DP 126 of Teta may be the sleep mode).
- Capture wizard step "sleep mode" for every model (55 steps).
- Panel S6, discover mode: the card "Hypotheses to confirm" runs a discover
  session of only the hypotheses' steps ("Check only the hypotheses") and
  lists the DPs to watch in S5 with what to look for. API
  `GET /diagnostics/{id}/hypotheses`; `functions` of
  `POST /diagnostics/{id}/capture` now also takes discover step names.

## [0.1.12] - 2026-12-18

Fixes after a day with 0.1.11: no false DP-change warning, no stream error
in the log, a tidier S5 and S7. `data/device-dps.json` moves to format 2
(an unaccepted warning of 0.1.11 is dropped). Rollback: the image of 0.1.11
(it reads format 2 as broken, moves the file aside and learns again).

### Fixed

- The DP-change warning appeared right after the start: the first read after
  a connection can carry a single DP, and it became the reference. The
  reference is now the union of the first ten reads; a DP counts as missing
  after about an hour without it (60 reads), another protocol after three
  reads, and new DPs join the reference by themselves. A warning stored by
  0.1.11 is dropped once.
- S7 device settings: name, picture and SUPLA channels are three sections
  one under the other with the same titles; the picture sits beside its
  controls (an empty frame when there is none) and each channel is a tile
  with its default note under the name.
- S5 Diagnostics is split into sections like S1: "Whole gateway" (the
  support bundle and the backup, now above the devices) and "Device" (the
  device tiles, its tools and its raw DPS).
- "Task exception was never retrieved (StopAsyncIteration)" in the log when
  a panel event stream closed (a page change, a logout).

## [0.1.11] - 2026-12-18

Encrypted backup of `data/` from the panel and the CLI, a warning when an air
conditioner changes its DPs (firmware update), SUPLA channels of the extras
chosen per device, and new wizard steps for every model. New files in
`data/`: `device-dps.json`, `backups/`; `device-settings.json` gains
`supla`. Rollback: the image of 0.1.10 (it ignores the new files and the
`supla` choices: the extras follow `local_only` again).

### Added

- Capture (discover): steps for the display light, the beep, health,
  self-cleaning and gentle wind (every model), and a last "another function"
  step whose changed DPs the summary shows.
- Verify of only some functions: `--steps` in `gateway capture --mode verify`
  names functions of the profile; the panel's comparison offers "Check only
  these" for the functions it found not checked (API: `functions`).
- Profile flag `local_only` (`features.*`): shown and set in the panel, no
  SUPLA channel. `AC-like-Teta` uses it for light, beep, health, cleaning.
- Panel S7 "Settings" → "Channels in SUPLA": per device, a checkbox for each
  extra function gives it a SUPLA channel or keeps it in the panel only
  (default: the profile's `local_only`; kept in `data/device-settings.json`;
  API `POST /devices/{id}/supla-channels`). Turned off, a channel stays
  inactive and comes back on the same number.
- Encrypted backup of `data/` made by the running gateway (format `GWBK` 1:
  scrypt and AES-GCM, a password of 12-128 characters that is never stored):
  panel S5 "Gateway backup" (the last three stay in `data/backups/` with a
  download link; API `GET/POST /backups`, `GET /backups/{name}`) and
  `gateway backup create | list | verify | restore`. `restore` checks the
  backup and stages it; the next start puts it in place before any file
  opens and keeps the replaced entries in `data/restore-previous-<time>/`.
- Changed data of an air conditioner: the gateway keeps each device's DP ids
  and protocol (`data/device-dps.json`); another set or protocol in three
  reads in a row (e.g. a firmware update) shows a warning in S3 with the
  missing DPs and the functions they carry, a link to the wizard's verify
  mode and "Accept the change" (API `POST /devices/{id}/dp-baseline`).

### Changed

- Comparison with a profile: a measurement no step can set (the room
  temperature) that was in the reads is `measured`, not `not_checked`.
- Panel: function names drop `features.` everywhere (no more
  `features.beep` in lists).

## [0.1.10] - 2026-12-18

New SUPLA channels for Teta units (fan, swing, eco, quiet and four read-only
switches); Fresh is unchanged. Rollback: the image of 0.1.9 (Teta is then
read only again; its new channels stay in SUPLA as offline).

### Changed

- Profile `AC-like-Teta` rebuilt from capture session T1 (2026-12-18): the
  mode is DP 4 (digits 0-4), not the flags 7, 9, 12; fan DP 5 (digits 0-7),
  swing DP 31/34, target and room temperature x 100, eco DP 8 and quiet
  DP 126 are writable at `device_read`. Light, beep, health and cleaning
  stay read only; DP 39 is gone. The panel names these four functions.
  The target temperature steps by 1 °C: the unit takes whole degrees only.

## [0.1.9] - 2026-12-18

Panel layout only: no change to the data, the API or the SUPLA channels.
Rollback: the image of 0.1.8.

### Changed

- Panel S3: the device picture is a card left of the main card (temperature,
  target, power), above it on screens narrower than 1100 px.
- Panel S7: "Settings" is a plain button in its own last column.

## [0.1.8] - 2026-12-18

A name and a picture for each air conditioner, a clearer Diagnostics screen
and many more tests. New files on the data volume: `device-settings.json` and `device-images/`
(created on the first change). `gateway.yaml`, `channels.json`, the SUPLA
identity and the channels do not change. Rollback: the image of 0.1.7
ignores both (a `gateway.yaml` device shows its name from the file again).

### Added

- Panel S7 Devices: "Settings" below each device with its name and picture.
  A new name is shown at once; a `gateway.yaml` device keeps it in
  `data/device-settings.json` with "Restore the name from the file", a panel
  device in `devices.panel.yaml`. SUPLA Cloud keeps its own channel names.
- Device picture: JPG, PNG, SVG (checked for scripts and external links) or
  a DXF drawing turned into an SVG outline by the gateway (DWG: save as DXF
  first); shown in S3 and S5, served sandboxed. API: `POST
  /devices/{id}/name`, `GET`/`POST`/`DELETE /devices/{id}/image` (changes need
  a panel password), the `Device` fields `image` and `file_name`, the error
  code `invalid_image`.
- Tests: the panel API client, browser flows for the device health screen
  (check, new address, journal), the diagnostics device tiles and the
  support bundle download, the tile schedule line, the history chart
  controls and switching a device without a profile to a profile.

### Changed

- Panel S5 Diagnostics: "New device" is a banner at the top and the support
  bundle a "whole gateway" button right below it; the device is chosen on
  small tiles with the connection state (a radio group; a device without a
  profile says so and links to its wizard) instead of a drop-down; the tools
  are headed "Tools for: <device>".

## [0.1.7] - 2026-12-17

Diagnostic tools for a device that already works: connection quality, a
connection check, a new key or address without losing the SUPLA channels,
the device, the gateway and SUPLA side by side, a device journal and a
support bundle. The history file gets the table `events` (created at the
first start); `channels.json`, the SUPLA identity and the channels do not
change. Rollback: the image of 0.1.6 (it ignores the table `events`).

### Added

- Panel: device health screen (S9, `#/diagnostics/{id}/health`, password
  only) with the connection quality (answer times, errors by kind,
  reconnections, an availability bar of 1 h to 7 days), a timed connection
  check that reconnects an offline device, a new `local_key`, Tuya id or
  address for a panel device without losing its SUPLA channels (an offline
  device is tested first), the device, the gateway and SUPLA side by side
  (confirmed, wanted and published fields; planned against registered
  channels) and the device journal (commands with result and confirmation
  time, state changes with their source, raw DP changes, connection
  changes; 7 days, filter, CSV).
- Panel: support bundle (ZIP: status, recent errors, per device quality,
  comparison and 24 h of journal), anonymised and redacted.
- API: `GET /devices/{id}/journal`, `/journal/export`, `/quality`,
  `/comparison`, `POST /devices/{id}/check-connection`,
  `POST /devices/{id}/connection`, `GET /diagnostics/bundle`.

### Changed

- `data/history.sqlite3` gets the table `events` (the journal, kept 7 days);
  the history settings switch it on and off.
- Light theme: the success colour is darker (contrast of the badges in
  tables).

## [0.1.6] - 2026-12-17

Temperature history, the "New device" wizard and a quick start for SUPLA
users. The data folder gets two new entries (`history.sqlite3` and, when a
profile is saved from the panel, `profiles/`); `channels.json`, the SUPLA
identity and the existing channels do not change. Rollback: the image of
0.1.5 (it ignores `history.sqlite3` and `data/profiles/`; a device switched
to a saved profile needs that profile, so switch it back to
`diagnostic-only` first or keep the file).

### Added

- Panel: temperature history in the device details. A chart of the room
  temperature (with its min-max range), the target and the periods of work,
  and a humidity chart below it; ranges 24 h to 90 days, zoom and pan with
  the wheel, a pinch, dragging, a marked stretch, buttons or keys, finer
  data when zoomed in, a summary (min, mean, max, running time, time to
  reach the target), a table view and a CSV export
  (`GET /api/v1/devices/{id}/history` and `.../history/export`).
- Core: the history is kept in `data/history.sqlite3` (Python's SQLite, no
  extra package): one reading per device per minute, written every 5
  minutes, kept 90 days and at most 100 MB (`GATEWAY_HISTORY_DAYS`,
  `GATEWAY_HISTORY_MAX_MB`); removing a device removes its history.
- Panel: a tile shows the next change of the SUPLA schedule.
- Panel: a "New device" wizard (S8, from S7 "New model" or the S5 tools)
  for a model without a profile: a network search (UDP, listen only), add
  it with `diagnostic-only`, the known profiles that fit its DPs best (a
  hint, never write evidence), a function checklist from the capture
  sessions, saving a session's proposal as `data/profiles/<id>.yaml`
  without a new image, switching a panel device to a profile (its SUPLA
  channels are added in its range) and an anonymised report to share
  (`POST /api/v1/discovery`, `GET /api/v1/diagnostics/{id}/onboarding`,
  `GET /api/v1/diagnostics/{id}/report`,
  `POST /api/v1/diagnostics/capture/{capture_id}/profile`,
  `POST /api/v1/devices/{id}/profile`; all need a panel password).
- Docs: a quick start in English and Polish (`docs/user/quickstart.md`,
  `docs/user/quickstart.pl.md`) for a SUPLA user who is not a programmer:
  the Smart Life / Tuya Smart requirement, the Tuya developer account and
  the keys, the published image, the first start, the "New device" wizard
  and the SUPLA connection, with a troubleshooting table.

### Changed

- Panel: the schedule uses one colour per program (a tetradic palette) and
  marks the current time with a red frame; the device page is loaded when
  first opened, which keeps the first load within its budget.
- Panel API: a discovery already running answers `409 busy` (was
  `internal_error`); the panel may call the read-only `discover` of the
  core, while raw DP writes stay out of the panel (NFR3.19).
- The end-to-end test leaves `history.sqlite3` out of the volume
  checksums: it changes while the gateway runs.

## [0.1.5] - 2026-12-17

Read-only preview of the SUPLA weekly schedule in the device details, and a
faster `make check`. The data format and the SUPLA channels do not change;
the bridge gets a new message (`schedule`) from the SUPLA process. Rollback:
the image of 0.1.4.

### Added

- Panel: the device details show the SUPLA weekly schedule, read only:
  whether it is running or the channel is in manual mode, the program now
  and until when, the programs with their mode and temperature, and the
  week as seven coloured bars with the current time marked. The SUPLA
  process sends it over the bridge (new message `schedule`) and the panel
  reads it from `GET /api/v1/devices/{id}/schedule`. Verification on a real
  SUPLA account is `UNVERIFIED`.

### Changed

- Development: clang-tidy in `make check` checks the files in parallel
  (`CLANG_TIDY_JOBS`, default the number of CPUs); the lint step went from
  about 9 minutes to about 1, with the same files and checks.
- Development: `make check-changed` runs only the steps of the gate that
  the changed files need (`tools/changed_scope.py`; an unknown path runs
  everything) and never the resources report; `make check-scope` shows
  them. `make lint` is split into `lint-python` and `lint-cpp`. The full
  `make check` stays the gate before a release.

## [0.1.4] - 2026-12-17

New tiles and device page, missing value texts. The data format and the
SUPLA channels do not change. Rollback: the image of 0.1.3.

### Changed

- Panel tiles: the power button is a round button in the head of the tile
  with "on"/"off" under it, the mode is a coloured badge, the target
  temperature has its own panel; a unit that is on is tinted in the colour
  of its mode.
- Device page: a main card (room temperature, mode, target temperature,
  power), a card "Settings" with icons and the chosen option highlighted in
  the colour of the mode, and a card "Functions and readings" with feature
  switches and read-only values (humidity with "%").

### Fixed

- Fan speeds "medium_low", "medium_high", "silent", "turbo" and the fresh
  air fan values had no Polish or English text in the panel; a value
  without a text is now shown readable instead of as a raw code.

## [0.1.3] - 2026-12-17

New look of the panel and of the capture wizard, fixes of the energy mode.
The data format and the SUPLA channels do not change. Rollback: the image
of 0.1.2.

### Fixed

- Panel capture wizard: "Done" sent the value of the field as it was when
  the screen was drawn, not the typed one. A meter reading in the energy
  mode was lost, read as "no meter", and the next readings were not asked.
  A temperature typed in the discover mode was replaced by the target of
  the script.
- An empty meter reading is saved as `skipped`, not as a reading of `null`.

### Changed

- Panel look: a one-row header with the gateway name, compact language,
  unit and theme switches and an icon-only "Log out" on wide screens;
  cards with soft borders; tiles show the mode by the colour of the top
  edge and dim a unit that is off; the power button shows "on"/"off" in a
  badge instead of capitals; diagnostic tools are cards with a
  description; the device page is split into two cards. Screen names:
  "Sterowanie"/"Control" (was "Kafle"/"Tiles") and "Urządzenia"/"Devices"
  (was "Klimatyzatory"/"Air conditioners"). Polish texts that were left in
  English are translated ("połączony", "Wachlowanie", "Klucz lokalny").
  On a phone the caption of a table no longer breaks into single letters.
- Capture wizard in the panel: the title names the mode and the subtitle
  the air conditioner; the start screen has numbered sections (mode,
  base state, how you change the settings, rules); each step is one card
  "What to do now" with a large instruction, the way to make the change and
  a clear countdown, and while the wizard watches only "Stop and save" is
  offered; the summary has a table of steps with result badges and the
  session file name.
- Energy mode: the default windows are 6 minutes off and 10 minutes under
  load (before: 3 and 5), because a power DP may be refreshed only every 2
  minutes. Without the reading after the off window the scale comes from
  the readings at the start and after the load. The report lists the
  values of each DP in both windows; the API field `meter_load_kwh` is now
  `meter_kwh` with `meter_window` (`load` or `off_load`).
- `docs/research/dps-evidence-table.md`: the first energy session shows that
  DP 116 of family B is not an energy counter. It changes every 2 minutes
  with the load. The hypothesis is power in 0.1 W.

## [0.1.2] - 2026-12-17

Diagnostic tools: a guided capture wizard, profile verification, an energy
mode and a comparison with an existing profile. The data format of the
gateway and the SUPLA channels do not change: the profile schema gets two
optional fields (`hidden`, `unit`) and the capture file stays `format: 1`
with new fields. No shipped profile uses `hidden`. Rollback: the image of
0.1.1; before that remove `hidden` functions from your own profiles, because
0.1.1 ignores `hidden` and would turn such a function into a SUPLA channel.

### Added

- Capture modes (`gateway capture --mode`, panel S5 "Diagnostic tools"):
  `verify` checks every value of the device's profile against the DPs that
  change (verdicts `match`, `match_with_others`, `already_set`,
  `not_visible`, `mismatch`); `verify --write` lets the gateway set each
  writable value through the normal command path, after the device id is
  typed (panel: "Send"), and asks whether the unit did it; `energy` watches
  the unit off and under load, with optional readings of a plug-in energy
  meter, and names the DP that follows the power use with its scale.
- `gateway propose-profile --base profiles/<id>.yaml`: compares sessions
  with an existing profile (mismatches, confirmed writes and reads, new
  functions, energy DPs) and writes a merged copy to
  `data/diagnostics/proposal-<id>.yaml`; the base file is never changed.
  The panel summary has "Compare with the profile" with a download of the
  merged profile (`GET /api/v1/diagnostics/capture/{id}/proposal`).
- Profiles: optional `hidden: true` and `unit` (`W`, `Wh`, `kWh`) for a DP
  kept for later (an energy counter): no state, no SUPLA channel, no tile.
- Admin socket (C5): `command` (with `confirmed: true`) for the verify mode.

### Changed

- The capture wizard (`gateway capture` and panel S6) is guided: it lists a
  base state to start from (on, Cool, 24 °C, fan Auto, swing and extras
  off), asks for one concrete value per step ("set 25.5 °C", "set the fan to
  Low") and ends every function with a measured return to the base state.
  The target value is filled in by the wizard; nothing has to be typed.
- New `--source smart_life|remote|both` (panel: a choice on the start
  screen); the default is Smart Life only, so a session is half as long as
  before. `f` skips the rest of a function.
- The capture file stays `format: 1`; new fields `mode`, `profile_id`,
  `sources` and per step `instruction`, `kind`, `expected_dps`, `verdict`,
  `command`, `user_confirmed`, `window_s`. `propose-profile` reads old and
  new files.

## [0.1.1] - 2026-12-17

Fixes from the audit of 2026-12-17 (P1). No change of the data format or of
the SUPLA channels; rollback is the image of 0.1.0.

### Fixed

- A change made in the SUPLA app while the previous command of the same air
  conditioner still waited for its result was overwritten by that result and
  never sent. The SUPLA process now keeps such a change and sends it as the
  next command (thermostat and extra channels).
- A write still waiting in a device queue could reach the air conditioner
  after its command had already ended with `timeout` (the device stays
  `online` for up to 3 failed calls or 30 s). Such a write is now dropped
  once every command of its batch has a final status.

### Documentation

- README: table "Checked on a real device" with the evidence level of every
  `AC-like-Fresh` function (only on/off was written on a real unit so far);
  limits: setpoint range shown by the SUPLA app, fan slider at 0 % = auto,
  8 air conditioners with the default `range_size: 16`; the Teta draft.
- User guides (SUPLA app, install), IPC protocol, architecture, ADR 0006 and
  the DPS evidence table updated (EN and PL).

### Tests

- Every shipped profile must load and validate; the capabilities and the
  channel plan of `AC-like-Fresh` and the Teta draft are pinned; the README
  verification table (EN and PL) must match the profile.

## [0.1.0] - 2026-12-14

First version for one NAS with Docker Compose.

### Added

- Python core: Tuya LAN transport (TinyTuya, protocol 3.3 and newer), device
  registry with stable ids and channel ranges, encrypted secret store, state
  synchronisation where the state confirmed by the device wins.
- C++ SUPLA process on `supla-device`: one SUPLA device with a native HVAC
  channel, thermometer and extra channels per air conditioner, persistent
  identity, identity reset after a rejection.
- Bridge contract v2 (JSON Lines on a Unix socket) between the two processes.
- Device profile `AC-like-Fresh` (power, temperature, mode, fan, swing, fresh
  air fan, humidity); draft `AC-like-Teta` (read only).
- Diagnostics CLI: discovery, inspect, capture wizard, profile proposal.
- Local web panel on port 9040 (Polish and English, password login).
- Image: OCI labels with version and commit, licence texts in
  `/usr/share/doc/supla-tuya-gateway/`.
- Compose: `restart: unless-stopped`, `GATEWAY_IMAGE` (full image name for
  pinning and rollback), `GATEWAY_CONTAINER_NAME`.
- Release workflow: a `vX.Y.Z` tag builds, tests and publishes
  `ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:X.Y.Z` (linux/amd64).
- Panel without a password listens on `127.0.0.1` unless
  `GATEWAY_PANEL_BIND` is set.

### Security

- `config/gateway.yaml`, `.env`, data backups and key files are ignored by
  git and the image build context; `make repo` fails when one is tracked or
  in the history.
- `make backup-data` writes to `build/backups/` by default (was the
  repository root).

### Known limitations

- `dry` and `fan` modes show as `OFF` in SUPLA (library limitation).
- Eco is `UNVERIFIED` and not offered; I Feel is not visible locally.
- Several functions of `AC-like-Fresh` are only at evidence level
  `device_read`; capture sessions on the device are still to be done.
- The image is built for `linux/amd64` only.

Data format change: none (first version).
SUPLA channels: first registration.
Rollback: not applicable.
