---
inclusion: fileMatch
fileMatchPattern: "profiles/**"
---

# Device profiles

Format: `contracts/device-profile.schema.json` (ADR 0005). Recipe:
`docs/dev/how-to.md`, section "Add or change a device profile". Evidence:
`docs/research/dps-evidence-table.md`.

## Evidence levels and the writable rule

| Level | `confidence` | Meaning |
|---|---|---|
| 3 | `device_confirmed_change` | change confirmed on the device |
| 2 | `device_schema` | in the schema of this device and in a local read |
| 1 | `device_read` | only in a local read; meaning `UNVERIFIED` until a capture shows it |
| — | `hypothesis`, `unverified`, others | never writable |

- `writable: true` only at level 1–3 and only when a capture or a test showed
  the function change. Never enable automatic DP writes without that.
- Document the evidence of each function in the header comment of the
  profile (session, source: remote or Smart Life).
- No brand names in the profile id or keys; no device ids, keys, IP or MAC
  addresses (`make research-check` scans `profiles/`).
- One meaning, one name: a function that another shipped profile already has
  gets the same `features.<name>` and, where it can, the same value names
  (`off`/`on`). Its place, icon and control on S3 come from that name
  (`FEATURES` in `gateway/panel/static/js/screens/device.js`, rule in
  `panel-design.md`), so a profile never decides where a function is shown.
  A new name needs a line there and the `feature.<name>` texts.
- `local_only: true` (optional, `features.*` only): state, panel tile and
  panel setting, but no SUPLA channel (`channel_kind` leaves it out; an old
  slot stays inactive). Teta uses it for light, beep, health, cleaning.
  It is the default only: S7 "Settings" overrides it per device
  (`supla` in `data/device-settings.json`, `with_channel_choices`; the
  core rebuilds the device's channel plan without a gateway restart).
- `hidden: true` (optional) keeps a known DP in the profile without a state,
  a SUPLA channel or a panel tile (access `hidden`); `unit` (`W`, `Wh`,
  `kWh`, optional) gives the unit of an energy or power function. Used for
  `features.energy_total` / `features.power_current` from the energy mode.
- A meaning from another project (tuya-local device files, issues) is a
  hypothesis: `hidden: true`, `writable: false`, `confidence: hypothesis`,
  `physical_confirmation: none`, on a DP no confirmed function uses, with
  its source in `docs/research/dps-evidence-table.md`. It only names the DP
  in the raw DPS table of S5. Exception (the author's choice of 2026-12-21):
  a read-only sensor may stay visible with `local_only: true` instead of
  `hidden: true`; the panel marks it "not confirmed" (`unconfirmed`), S7
  offers no channel for it (`channel_choice_functions` takes levels 1-3
  only) and `matching.py` does not count it. Never a switch or a choice
  (`tests/test_profiles.py` checks both forms). A capture session turns a
  hypothesis into a real function. The panel
  (S6 discover, "Hypotheses to confirm", `hypothesis_plan` in
  `gateway/diagnostics/capture_verify.py`) runs their steps and lists the
  rest to watch; a hypothesis with a capture step gets it from its name.
  `propose-profile --base` turns a hypothesis that the sessions saw change
  on its DP (levels 1-3) into a visible function with `local_only: true`
  (finding `hypothesis_confirmed`): a SUPLA channel is the user's choice
  in S7, because every slot of a range is kept for good (12 for
  `features.*` at `range_size: 16`).
- A control on values from another project needs the author's explicit
  decision for that function, a DP seen in a local read, `local_only: true`
  and `UNVERIFIED` in the header comment and the evidence table until the
  author sees the unit do it. So far: the louver positions of both profiles
  (2026-12-22).
- `read_as` (optional, `enum` and `composite`): DP value -> the DP value it
  counts as, for two functions on one DP (family A, DP 31/34: swing and
  louver positions). Reads only; both functions then always have a value,
  so neither shows an old one.
- `mask` (optional, a hex string such as `"0001"`, `boolean` only) makes
  the function one bit of a DP that holds a hex string of flags (DP 123
  of family B). The state is `flags & mask == mask`; a write changes only
  those bits of the last read value and keeps its width and case
  (`DeviceProfile.dps_from_changes`, `known` = the confirmed raw DPS). A
  command for a bit function is refused (`out_of_range`) until the DP has
  been read. Verify mode (`capture_verify.settable`) leaves mask functions
  out; `matching.py` matches them on a hex string.
- `profile.quiet_command` (optional, `{function, value}`) names a boolean
  function with a DP, usually a bit, whose value silences the unit. With
  "Quiet commands" on in S7 (`quiet_commands` in
  `data/device-settings.json`, `with_quiet_commands`, `POST
  /devices/{id}/quiet-commands`, password only) every non-empty write of
  the gateway also carries that value; changing the setting rebuilds the
  device's channel plan like a channel choice. Off by default.
- `profile.energy` (optional) names the DPs of a unit's energy windows: the
  energy (kWh = value / 10**scale), start and end (unix time). It is no
  function. `gateway/energy.py` adds each window once from status reads (never
  from pushes, which can carry half a window) and the panel shows the days in
  "Readings". Used by `AC-like-Teta` (DP 127-129, hypothesis).
- `profile.known_dps` (optional) names DPs that are no function (a limit, a
  copy, a window time) or carry several functions: `"113": {meaning:
  target_maximum, confidence: device_read}`. Only a name in the raw DPS table
  (S5, it wins over a function on the same DP): no state, no write, no SUPLA
  channel. Every meaning needs the text `function.<meaning>` in each
  language. When a DP's meaning becomes known, add it here (or as a function)
  so that it does not stay "unknown".
- A read-only value shows "not confirmed" in the panel only when its
  capability has `unconfirmed: true` (access read only and level below 1).

## Capture workflow

1. Device on `diagnostic-only` in `gateway.yaml`.
2. `gateway capture --device <id>` (or panel S6): a guided script
   (`gateway/diagnostics/capture_script.py`). The user sets the base state
   (on, Cool, 24 °C, fan Auto, swing and extras off), then 30 s baseline;
   every prompt asks for one concrete value and every function ends with a
   measured return to the base state; `setup` items are not measured. The
   extras light, beep, health, cleaning, gentle_wind, sleep, auto_brightness,
   anti_mould, anti_frost, louver_vertical, louver_horizontal are steps for
   every model; `other` lets the user change any unnamed function (the proposal
   skips it).
   `--source smart_life` (default), `remote` or `both`; Enter done, `s`
   skip, `f` rest of the function, `q` quit; `--steps` subset. A new
   instruction needs texts in `gateway/diagnostics/messages.py`
   (`guide_<id>`) and `gateway/panel/static/i18n/*.json`
   (`capture_guide.<id>`), EN and PL; a test checks both.
   Modes (`--mode`, panel S5 "Diagnostic tools"): `discover` (above),
   `verify` (script from the profile, `capture_verify.py`; `--steps` or the
   panel's `functions` pick functions of the profile, e.g. the not checked
   ones; each step gets a verdict against the profile's DPs; `--write` adds gateway writes through
   the command path with a yes / no / unsure answer) and `energy` (off and
   load windows with plug-in meter readings; `energy.py` classifies numeric
   DPs as `energy_counter` or `power` and guesses the scale).
3. `make diagnostics-export` → `build/diagnostics/`.
4. `uv run --locked gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id <Id>`.
   For an existing profile: `--base profiles/<id>.yaml` prints the findings
   (`profile_compare.py`) and writes a merged copy to
   `data/diagnostics/proposal-<id>.yaml`; only a confirmed gateway write
   (verdict match + user yes) raises a function to
   `device_confirmed_change`, and a read never makes a function writable.
   The panel summary has the same ("Compare with the profile").
5. Edit, then `uv run --locked gateway validate-profile profiles/<id>.yaml`.
6. Tests: `tests/test_profiles.py`, `tests/core/test_profiles.py`,
   `tests/core/test_composite_profiles.py`, `tests/core/test_extra_channels.py`.
7. Update `docs/research/dps-evidence-table.md`; `make research-check`.
   For `AC-like-Fresh` also update the pinned capabilities in
   `tests/test_profiles.py` and the table "Checked on a real device" in
   `README.md` and `README.pl.md` (`<!-- section: verification -->`): a test
   compares it with each function's `confidence` and
   `physical_confirmation`. A write tested on the unit becomes
   `device_confirmed_change` with `physical_confirmation: write`.
8. Profiles ship in the image: `make image`.

Panel path (S8 "New device", `gateway/panel/static/js/screens/new-device.js`):
discovery (`POST /discovery`), add with `diagnostic-only`, the match against
known profiles (`gateway/profiles/matching.py`: DP number and value type,
a hint only, never evidence), the checklist from the finished capture
sessions in memory (`CaptureService.evidence_for`), then
`POST /diagnostics/capture/{id}/profile` saves the session's proposal as
`/data/profiles/<id>.yaml` (`GatewayCore.save_profile`: schema, brand rule,
round trip; an existing id in the image or the volume is refused, so the
volume never shadows an image profile) and `POST /devices/{id}/profile`
moves a panel device off `diagnostic-only` (`GatewayCore.change_profile`;
channels are added in its range). A useful saved profile still goes into
`profiles/` with its evidence comments, the evidence table and tests.

## `AC-like-Fresh` (family B, protocol 3.3)

| Function | DP | Type | Writable | Level |
|---|---|---|---|---|
| `power` | 1 | boolean | yes | `device_confirmed_change` |
| `target_temperature` | 2 | integer, value = °C × 10, 16–31 step 0.5 | yes | `device_confirmed_change` |
| `current_temperature` | 3 | integer, scale 0 | no | `device_schema` |
| `mode` | 4 | enum cool=`cold`, heat=`hot`, dry=`wet`, fan=`wind`, auto=`auto` | yes | `device_confirmed_change` |
| `fan_speed` | 5 | enum auto, silent=`mute`, low, medium_low=`mid_low`, medium=`mid`, medium_high=`mid_high`, high, turbo=`strong` | yes | `device_confirmed_change` |
| `swing` | 113 (horizontal), 114 (vertical) | composite `"0"`/`"1"`: off, horizontal, vertical | yes | `device_confirmed_change` |
| `features.fresh_fan` | 102 | enum off, low, medium=`mid`, high=`strong`, auto | yes | `device_confirmed_change` |
| `features.humidity_current` | 18 | integer | no | `device_schema` |
| `features.sleep` | 105 | enum off, standard=`normal` (old, child from tuya-local, not seen), `local_only` | no | `device_read` |
| `features.eco` | 123 bit `0x0001` | boolean, `mask: "0001"`, `local_only` | yes | `device_read` |
| `features.light` | 123 bit `0x0008` | boolean, `mask`, `local_only` | yes | `device_read` |
| `features.beep` | 123 bit `0x0010` | boolean, `mask`, `local_only` | no | `device_read` |
| `features.uv` | 123 bit `0x0020` | boolean, `mask`, `local_only` (UV sterilisation, "health") | yes | `device_read` |
| `features.gentle_wind` | 123 bit `0x8000` | boolean, `mask`, `local_only`, cooling only | yes | `device_read` |
| `features.louver_vertical`, `louver_horizontal` | 126, 127 | enum off=`"0"`, `"1"`–`"5"` (values from tuya-local), `local_only` | yes | `device_read`, `UNVERIFIED` |

`quiet_command`: `features.beep` = false (bit `0x0010` of DP 123, read
only, because the quiet commands set it in every write). The author checked on 2026-12-21 that with "Quiet commands"
on the unit no longer beeps at a command from the panel.

- Fresh has no own on/off DP: DP 102 = `off` is Fresh off; it is also off
  while the unit is off.
- Turbo = fan `strong`, quiet = fan `mute`.
- DP 133 is a combined swing state (0/1/2), not written.
- DP 123 is a hex string of flags (tuya-local, Royal Clima Fresh with the
  same DP set). Seen: `0x0001` eco (P1, 2026-12-20), `0x0008` light,
  `0x0010` beep, `0x0020` UV (the capture step `cleaning` set it in Smart
  Life), `0x8000` gentle wind (all 2026-12-21). Hidden hypotheses with
  masks: `0x0004` evaporator cleaning, `0x0080` auto brightness, `0x0100`
  anti-mould, `0x1000` anti-frost. `"0089"` = eco, light and auto
  brightness on.
- Gentle wind exists in cooling only (the app hides it in heating); the
  unit's switch to cooling also turned eco off.
- Read-only hypotheses shown in the panel ("not confirmed"): DP 20 fault
  code, DP 131 and DP 103 dirty filters, DP 125 air quality, DP 101 PM2.5,
  DP 130 eco temperature. Hidden hypotheses with capture steps: the DP 123
  bits above. Names only: DP 119, 120, 129,
  132. Other hidden hypotheses: DP 20 fault code,
  DP 103 and 131 dirty filters. I Feel: remote only, not visible locally;
  not supported.
- DP 116 and DP 134 change by themselves (DP 116 every 2 minutes, DP 134
  every ~3 s). tuya-local names DP 116 `totalP`, an energy counter, but the
  first energy session (2026-12-17) showed it goes up and down with the
  load: not a counter. `HYPOTHESIS`: power in 0.1 W; a second session with
  meter readings must confirm the scale before it enters the profile.
- On protocol 3.3 a status read can be partial; capture merges reads with
  the last known values.
- `dry` and `fan` modes show as `OFF` in SUPLA (library limitation 1B).

The author's write check of 2026-12-19 confirmed every writable function
except the bits of DP 123 (`device_confirmed_change`,
`physical_confirmation: write`). Writes of eco, light, UV and gentle wind
through the gateway are `REQUIRES_PHYSICAL_DEVICE`.

## `AC-like-Teta` (family A, protocol 3.5)

From capture session T1 (2026-12-18, Smart Life). The old draft (mode as the
flags 7, 9, 12 from the cloud schema) was wrong.

| Function | DP | Type | Writable | Level |
|---|---|---|---|---|
| `power` | 1 | boolean | yes | `device_confirmed_change` |
| `target_temperature` | 2 | integer, value = °C × 100, 16–31 step 1 (whole degrees only) | yes | `device_confirmed_change` |
| `current_temperature` | 3 | integer, scale 2 | no | `device_read` |
| `mode` | 4 | enum auto=`0`, cool=`1`, dry=`2`, fan=`3`, heat=`4` | yes | `device_confirmed_change` |
| `fan_speed` | 5 | enum auto=`0`, silent=`1` … high=`6`, turbo=`7` | yes | `device_confirmed_change` |
| `swing` | 31 (vertical), 34 (horizontal) | composite `"8"` off / `"1"` on | yes | `device_confirmed_change` |
| `features.eco` | 8 | boolean | yes | `device_confirmed_change` |
| `features.quiet` | 126 | enum off=`"0"`, on=`"1"` | yes | `device_confirmed_change` |
| `features.light`, `beep`, `health`, `cleaning` | 13, 16, 26, 27 | boolean, `local_only` (panel only) | no | `device_read` |
| `features.anti_mould` | 9 | boolean, `local_only` | yes | `device_read` (capture 2026-12-21) |
| `features.gentle_wind` | 123 | enum off=`"0"`, on=`"1"`, `local_only`, seen in cooling | yes | `device_read` (capture 2026-12-21) |
| `features.louver_vertical`, `louver_horizontal` | 31, 34 (shared with `swing`) | enum off=`"8"`, `"9"`–`"13"` (values from tuya-local), `local_only`, `read_as` | yes | `device_read`, `UNVERIFIED` |

- DP 111 copies eco, DP 137/138 copy the swings, DP 24 is the target in °F:
  none is written. DP 39 (not in the local read) is left out. Read-only
  hypotheses shown in the panel ("not confirmed", author's choice of
  2026-12-21): DP 110 filter, 116 outdoor temperature (x 100). Hidden
  hypotheses from tuya-local: DP 7 fan auto, 117 outdoor fan and 119
  compressor frequency (both stand still while the unit runs, and it does not
  answer UPDATEDPS: do not show them again). The capture session of 2026-12-21 saw Smart Life's sleep
  mode change DP 126: `features.quiet` is the sleep mode, and the author
  keeps the name (SUPLA channel 5 unchanged). tuya-local also says DP 126 is the sleep mode.
- The author's write check of 2026-12-19 confirmed every writable
  function (`device_confirmed_change`, `physical_confirmation: write`).
  `quiet_command` is DP 16 = `false` (panel setting, off by default),
  `UNVERIFIED` on the unit: one tuya-local device says DP 16 is inverted. If
  the author still hears the beep, try `value: true`.
