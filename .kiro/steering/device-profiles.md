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

## Capture workflow

1. Device on `diagnostic-only` in `gateway.yaml`.
2. `gateway capture --device <id>` (or panel S6): 30 s baseline without
   touching; change only after the prompt; one change per step; unit ON for
   temperature, mode, fan and swing; `s` skip, `q` quit; `--steps` subset.
3. `make diagnostics-export` → `build/diagnostics/`.
4. `uv run --locked gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id <Id>`.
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
- Eco: `UNVERIFIED` (DP 123 `"0088"`/`"0089"`, probably a bit field); left
  out. I Feel: remote only, not visible locally; not supported.
- DP 116 and DP 134 change by themselves (counter, clock).
- On protocol 3.3 a status read can be partial; capture merges reads with
  the last known values.
- `dry` and `fan` modes show as `OFF` in SUPLA (library limitation 1B).

Only `power` was written and checked on the unit (2026-12-11); every other
writable function is `device_read` from capture session P1 (2026-12-13), so
its write is `REQUIRES_PHYSICAL_DEVICE`.

`AC-like-Teta` (family A) is a draft: every entry `hypothesis`, nothing
writable until a local read and a capture session exist. Its read-only
`features.*` booleans would still become read-only switch channels.
