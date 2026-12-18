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
  in the raw DPS table of S5; a capture session turns it into a real
  function (`tests/test_profiles.py` keeps such entries hidden). The panel
  (S6 discover, "Hypotheses to confirm", `hypothesis_plan` in
  `gateway/diagnostics/capture_verify.py`) runs their steps and lists the
  rest to watch; a hypothesis with a capture step gets it from its name.
  `propose-profile --base` turns a hypothesis that the sessions saw change
  on its DP (levels 1-3) into a visible function with `local_only: true`
  (finding `hypothesis_confirmed`): a SUPLA channel is the user's choice
  in S7, because every slot of a range is kept for good (12 for
  `features.*` at `range_size: 16`).

## Capture workflow

1. Device on `diagnostic-only` in `gateway.yaml`.
2. `gateway capture --device <id>` (or panel S6): a guided script
   (`gateway/diagnostics/capture_script.py`). The user sets the base state
   (on, Cool, 24 °C, fan Auto, swing and extras off), then 30 s baseline;
   every prompt asks for one concrete value and every function ends with a
   measured return to the base state; `setup` items are not measured. The
   extras light, beep, health, cleaning, gentle_wind, sleep are steps for every
   model; `other` lets the user change any unnamed function (the proposal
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
| `target_temperature` | 2 | integer, value = °C × 10, 16–31 step 0.5 | yes | `device_read` |
| `current_temperature` | 3 | integer, scale 0 | no | `device_schema` |
| `mode` | 4 | enum cool=`cold`, heat=`hot`, dry=`wet`, fan=`wind`, auto=`auto` | yes | `device_read` |
| `fan_speed` | 5 | enum auto, silent=`mute`, low, medium_low=`mid_low`, medium=`mid`, medium_high=`mid_high`, high, turbo=`strong` | yes | `device_read` |
| `swing` | 113 (horizontal), 114 (vertical) | composite `"0"`/`"1"`: off, horizontal, vertical | yes | `device_read` |
| `features.fresh_fan` | 102 | enum off, low, medium=`mid`, high=`strong`, auto | yes | `device_read` |
| `features.humidity_current` | 18 | integer | no | `device_schema` |

- Fresh has no own on/off DP: DP 102 = `off` is Fresh off; it is also off
  while the unit is off.
- Turbo = fan `strong`, quiet = fan `mute`.
- DP 133 is a combined swing state (0/1/2), not written.
- Eco: `UNVERIFIED`; tuya-local says DP 123 is a bit mask (eco `0x0001`,
  display `0x0008`, beep `0x0010`, ...), which fits `"0088"` -> `"0089"`.
  Left out: a profile cannot describe one bit of a DP yet. Hidden
  hypotheses: DP 20 fault code, DP 103 and 131 dirty filters, DP 105 sleep. I Feel: remote only, not visible locally; not supported.
- DP 116 and DP 134 change by themselves (DP 116 every 2 minutes, DP 134
  every ~3 s). tuya-local names DP 116 `totalP`, an energy counter, but the
  first energy session (2026-12-17) showed it goes up and down with the
  load: not a counter. `HYPOTHESIS`: power in 0.1 W; a second session with
  meter readings must confirm the scale before it enters the profile.
- On protocol 3.3 a status read can be partial; capture merges reads with
  the last known values.
- `dry` and `fan` modes show as `OFF` in SUPLA (library limitation 1B).

Only `power` was written and checked on the unit (2026-12-11); every other
writable function is `device_read` from capture session P1 (2026-12-13), so
its write is `REQUIRES_PHYSICAL_DEVICE`.

## `AC-like-Teta` (family A, protocol 3.5)

From capture session T1 (2026-12-18, Smart Life). The old draft (mode as the
flags 7, 9, 12 from the cloud schema) was wrong.

| Function | DP | Type | Writable | Level |
|---|---|---|---|---|
| `power` | 1 | boolean | yes | `device_read` |
| `target_temperature` | 2 | integer, value = °C × 100, 16–31 step 1 (whole degrees only) | yes | `device_read` |
| `current_temperature` | 3 | integer, scale 2 | no | `device_read` |
| `mode` | 4 | enum auto=`0`, cool=`1`, dry=`2`, fan=`3`, heat=`4` | yes | `device_read` |
| `fan_speed` | 5 | enum auto=`0`, silent=`1` … high=`6`, turbo=`7` | yes | `device_read` |
| `swing` | 31 (vertical), 34 (horizontal) | composite `"8"` off / `"1"` on | yes | `device_read` |
| `features.eco` | 8 | boolean | yes | `device_read` |
| `features.quiet` | 126 | enum off=`"0"`, on=`"1"` | yes | `device_read` |
| `features.light`, `beep`, `health`, `cleaning` | 13, 16, 26, 27 | boolean, `local_only` (panel only) | no | `device_read` |

- DP 111 copies eco, DP 137/138 copy the swings, DP 24 is the target in °F:
  none is written. DP 39 (not in the local read) is left out. Hidden
  hypotheses from tuya-local: DP 7 fan auto, 9 anti-mould, 110 filter, 116
  outdoor temperature, 117 outdoor fan, 119 compressor frequency, 123 gentle
  wind. tuya-local also says DP 126 is the sleep mode and DP 16 is inverted:
  the capture steps `sleep` and `beep` must decide before a change.
- No gateway write was checked yet: every write is
  `REQUIRES_PHYSICAL_DEVICE` until a verify session with writes.
