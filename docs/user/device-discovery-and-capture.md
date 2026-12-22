# Finding and describing a device

This guide shows how to find an air conditioner in the network, read its raw
data, and, for a model without a profile, record which data point (DP)
changes with which setting. The Polish version is
`docs/user/device-discovery-and-capture.pl.md` and has the same sections.

Every command here runs in the running container with `docker exec`, in the
gateway folder on the host. Add `--lang pl` for Polish messages. None of
these commands writes to the air conditioner.

<!-- section: before -->
## Before you start

- The gateway runs (`docker compose ps` shows `healthy`), see
  `docs/user/install.md`.
- `.env` has `GATEWAY_TRANSPORT=tinytuya` and the `device_id` and `local_key`
  of the device (see `docs/user/tuya-keys.md`).
- A model without a profile is in `config/gateway.yaml` with
  `profile: diagnostic-only`. This profile creates no SUPLA channels; it only
  lets the diagnostic commands work.

<!-- section: discover -->
## Find devices in the network

```bash
docker exec supla-tuya-gateway gateway discover --lang pl
```

The command listens 10 seconds (`--timeout 20` listens longer) for the
broadcasts Tuya devices send in the local network, and prints their addresses
and protocol versions. Units with protocol 3.5 answer only when asked, so the
command also sends a short question to the network; it is no command and
changes nothing in the units. Put the address into `connection.address` and the
version into `connection.protocol_version` (in quotes, for example `"3.3"`)
in `config/gateway.yaml`, then `docker compose restart`.

Check the configured devices and their state:

```bash
docker exec supla-tuya-gateway gateway list-devices --lang pl
```

<!-- section: inspect -->
## Read the raw data once

```bash
docker exec supla-tuya-gateway gateway inspect --device test-ac-1 --lang pl
```

`inspect` reads every DP of the device once, prints them and saves an
anonymised snapshot to `data/diagnostics/` (a file `snapshot-*.json`). If the
command reports `auth_error`, the key or the protocol version is wrong (see
`docs/user/troubleshooting.md`). To watch changes live while you use the
remote control: `gateway monitor --device test-ac-1` (Ctrl-C ends it).

<!-- section: capture -->
## The capture wizard

The capture wizard leads you through one concrete change at a time ("set
23 °C", "set the fan to Low", "turn Turbo off") and records which DP changed.
The result is the evidence a profile is built from. The wizard only reads;
it sends nothing to the air conditioner (except in the "verify the writing"
mode, see below).

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --lang pl
```

`-it` is needed: the wizard asks questions. How it works:

1. **Base state.** The wizard lists the state to start from: unit on, mode
   Cool, 24 °C, fan Auto, vertical and horizontal swing off, Turbo, Eco,
   quiet, I FEEL, health, self-cleaning and gentle wind off, fresh air off,
   display light and beep on. Set it, then press Enter. Every
   function starts from this state, so each step sees only one change.
2. **Baseline, 30 seconds: do not touch anything.** The wizard records which
   DPs change by themselves (clocks, counters). They go on the "background"
   list and are ignored later.
3. **Steps.** Each prompt says exactly what to set, for example
   `[5/53] Smart Life: Set the target temperature to 25.5 °C (mode Cool).`
   Make that one change only after the prompt appears, wait for the beep,
   press Enter, then wait 15 seconds while the wizard collects the changes.
   The order: power (off, on), target temperature (23, 25.5, 24 °C in Cool,
   then 22 and 24 °C in Heat), mode (Heat, Dry, Fan, Auto, Cool), fan speed
   (silent to the strongest, then Auto), swing (vertical on and off,
   horizontal on and off), Turbo, Eco, quiet, I FEEL, fresh air, the
   fresh air fan, the display light and the beep (off, on), health,
   self-cleaning and gentle wind. The last step, "another function", asks
   you to change one function the script did not name and set it back; the
   summary shows which DPs it changed (it never goes into a proposed
   profile on its own). These steps are for every model: skip the ones your
   unit does not have.
4. **Every function ends with a return to the base state** (for example
   "turn Turbo off", "set the fan back to Auto"). That step is measured too:
   it shows the other direction of the change.
5. Some steps are only instructions, marked "not measured" (switch to Heat
   before the heat setpoints, back to Cool after them).
6. Keys: Enter = done; `s` = skip this step (your model has no such value);
   `f` = skip the rest of this function (the return to the base state is
   still asked for when you changed something); `q` = end the session. For
   a temperature you can type the number you actually set (for example `25`
   when the remote has whole degrees only). What was collected is saved
   after every step.
7. **Where to make the changes:** `--source smart_life` (default, the app
   shows exact values), `--source remote` or `--source both` (the whole
   list with the remote, then again in the app; twice as long). A function
   that exists only on the remote (for example I FEEL) needs `remote` or
   `both`.

Each step ends with a status:

| Status | Meaning |
|---|---|
| `single_dp` | exactly one DP changed: good evidence |
| `multiple_dps` | several DPs changed together (for example a mode and a fan) |
| `not_visible_locally` | nothing changed: the unit was off, the change was made before the prompt, the value was already set, or the setting is not visible over the local protocol |

Only some functions: `--steps power,mode,fan_speed` (names: power,
target_temperature, mode, fan_speed, swing, turbo, eco, quiet, i_feel,
fresh, fresh_fan, light, beep, health, cleaning, gentle_wind, sleep, other; comma
separated). Shorter or longer waits: `--baseline 30`
and `--window 15` (seconds).

The session file is `data/diagnostics/capture-*.json`. Each step in it has
the asked value (`target_value`) and the instruction id (`instruction`).

<!-- section: capture-modes -->
## Verify a profile and look for energy data

`gateway capture --mode` has three modes. The panel shows the same ones in
the "Diagnostic tools" menu of screen S5.

| Mode | What it does | Writes to the unit |
|---|---|---|
| `discover` (default) | the guided steps above: finds the DPs of every function | no |
| `verify` | builds the steps from the device's profile: every value of every function, and checks each change against the profile | no |
| `verify --write` | the gateway itself sets every writable value of the profile, and you say what the unit did | yes, through the normal command path |
| `energy` | the unit off for 6 minutes, then under load for 10 minutes; finds the DP that follows the power use | no |

**Verify the reading** (`--mode verify`): you change each value with the
app or the remote (`--source` as above) and the wizard compares the DPs that
changed with the ones the profile expects. Each step gets a verdict:

| Verdict | Meaning |
|---|---|
| `match` | exactly the DPs and values the profile says |
| `match_with_others` | the profile's DPs changed, and other DPs too |
| `already_set` | nothing changed, the value was already set |
| `not_visible` | nothing changed |
| `mismatch` | other DPs or other values than the profile says: the profile is wrong |

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --mode verify --lang pl
```

**Only what is not checked yet.** In `verify`, `--steps` names functions of
the profile instead of discover steps (`--steps light,beep` or
`features.light`): the script then has only those. A function that cannot
be set (the room temperature) is left out; a name the profile does not have
ends with code 2. In the panel, the comparison with the profile offers
"Check only these" when it found functions not checked.

**Hypotheses.** A profile may name DPs after the descriptions of similar
devices (the tuya-local project): hidden functions at the level
`hypothesis`, with no tile and no SUPLA channel, only a name in the raw DPS
table of S5 (`docs/research/dps-evidence-table.md` says where each one comes
from). To confirm them, the discover mode of the panel shows the card
"Hypotheses to confirm": "Check only the hypotheses" runs a short discover
session with only their steps (for example eco and the sleep mode), and the
list "To watch in Diagnostics" names the DPs you cannot switch (a fault
code, a filter, the outdoor temperature, the compressor) with what to look
for. The same steps from the command line:

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --steps eco,sleep --lang pl
```

Send the session file with the change you saw. "Compare with the profile"
(or `propose-profile --base`) then shows "Hypothesis confirmed": in the
merged profile the function is no longer hidden and gets `local_only:
true`, a tile in the panel and no SUPLA channel. You give it a channel in
S7 if you want one (each channel takes a place of the range for good). A
session that saw another DP only reports it.

**Verify the writing** (`--mode verify --write`): before the first command
you type the device id (or give `--confirm`). Then for every writable
function the wizard shows what the gateway will set; press Enter to send it,
watch the unit, and answer `y` (it did it), `n` (it did nothing) or Enter
(not sure). The command goes through the same path as a command from SUPLA:
a function without write evidence is refused there, nothing else is ever
written. `--source none` checks only the writing; another source checks the
reading first.

**Energy** (`--mode energy`): the mode looks for the DP that follows the
power use. In family B the first session showed that DP 116 is not a
counter: it changes every 2 minutes with the load (see
`docs/research/dps-evidence-table.md`). Its scale still needs a second
session with the meter readings:

1. Plug the air conditioner into a socket with an energy meter (a plug-in
   meter is enough) if you have one.
2. The wizard asks for the meter total in kWh at the start, after the off
   window and after the load window. Type every digit the meter shows (for
   example 0.43). Leave it empty if you have no meter (in the panel: "I have
   no meter"): then the remaining readings are skipped and the scale stays
   unknown. Skip a missed reading after the off window: the scale then
   comes from the reading at the start and the one after the load.
3. The unit stays off for 6 minutes (`--energy-off`, seconds), then works
   under load for 10 minutes (`--energy-load`): Cool at 16 °C (Heat at
   30 °C in a cold room), fan at the highest speed. Do not touch it then.
   The windows are this long because a power DP may be refreshed only every
   2 minutes and the compressor takes minutes to reach full speed.
4. At the end the wizard names the DP that counted up only under load
   (`energy_counter`) or followed the power (`power`), and with the meter
   readings the scale (for example 2 = 0.01 kWh per step, 1 for power =
   0.1 W). The panel
   report (`energy` in the API) also lists the values of each DP in both
   windows.

<!-- section: panel-capture -->
## Capture from the panel instead

The panel has the same wizard on screen S6 ("Diagnostic wizard"). The
"Diagnostic tools" menu of screen S5 opens it in a chosen mode: "Discover
the functions", "Verify the reading", "Verify the writing" and "Energy
measurement". The start screen has numbered sections: the mode, the base
state to set, the way you change the settings and the rules. Each step is
one card "What to do now" with the instruction, the way to change it and,
while the wizard watches, a countdown; then only "Stop and save" is
offered. The steps and the file format are the same. In a
temperature step the field is filled with the asked value; change it only
if you set another one. In "Verify the writing" each step has a "Send"
button and then the question "Did the unit do it?" (Yes, No, Not sure). An
energy step asks for the meter total in kWh or "I have no meter".

At the end the summary shows the session file, a table of the steps with
a result badge (OK, Check, Problem, Skipped, Reading) and, for energy, the
DP found. "Compare with the profile" runs `propose-profile --base` on
this one session (see below): the findings and a "Download the merged
profile" button. When some functions were not checked, "Check only these"
starts a verify session of just those functions (the reading, with the
source chosen before). Nothing is written to the profiles. Capture needs a panel
password: in the open mode without a password it is refused. See
`docs/user/panel.md`.

**The whole path in the panel.** For a model without a profile, screen S8
"New device" (S7 "New model") puts the steps of this guide together:
search the network, add the unit with `diagnostic-only`, compare its DPs
with the known profiles, the function checklist, then "Save the profile and
switch" stores the proposal of the last discovery session as
`data/profiles/<name>.yaml` and switches the device to it, without the
repository and without a new image. "Download the report" gives an
anonymised file to share. See `docs/user/panel.md`.

<!-- section: export -->
## Copy the files out of the container

The files in `data/diagnostics/` belong to user 10001. On the computer with
the repository (data folder next to it, or `GATEWAY_DATA_HOST_DIR` pointing
to it):

```bash
make diagnostics-export
```

This copies them into `build/diagnostics/`, owned by you. On the NAS without
`make`, the same with one helper container (replace `<sha>` with your image
tag):

```bash
mkdir -p diagnostics-export
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data:ro -v "$PWD/diagnostics-export":/out gateway:<sha> \
  -c "cp -r /data/diagnostics/. /out/ && chown -R $(id -u):$(id -g) /out && chmod -R u+rwX,go-rwx /out"
```

<!-- section: profile -->
## From the capture to a profile

These commands run on the computer with the repository and need no running
gateway:

```bash
uv run --locked gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id AC-like-Mine
uv run --locked gateway validate-profile profiles/AC-like-Mine.yaml
```

- `propose-profile` writes `profiles/<id>.yaml` (`--out` another file,
  `--force` replaces an existing one). It marks a function writable only when
  a capture showed it change.
- The profile id must not contain a brand name.
- Energy sessions add a hidden function: `features.energy_total` (`unit:
  kWh`) or `features.power_current` (`unit: W`) with `hidden: true`. A
  hidden function has no SUPLA channel and no panel tile; it records the DP
  for later. Its confidence is `hypothesis` until two sessions with meter
  readings give the same scale.
- `local_only: true` (only on `features.*`) keeps a function in the panel
  (tile, state, setting) without a SUPLA channel: for extras the SUPLA app
  does not need, such as the display light or the beep. A channel the
  function had before stays in SUPLA as inactive. It is only the default:
  the panel (S7 "Settings", "Channels in SUPLA") can turn the channel on or
  off per device.
- `validate-profile` checks the file; `--snapshot <file>` also checks it
  against a saved snapshot.
- Profiles in `profiles/` are part of the image. A new or changed profile
  there works after `make image` and an update of the container. A profile
  saved from the panel (S8) lives in `data/profiles/` and works at once; to
  share it with others, copy it into `profiles/` in the repository (see `docs/user/operations.md`
  and, for developers, `docs/dev/how-to.md`).

**Compare with an existing profile.** `--base` takes a profile and any
sessions (discover, verify, energy) and prints what they say about it:

```bash
uv run --locked gateway propose-profile --base profiles/AC-like-Fresh.yaml --capture build/diagnostics/capture-*.json
```

| Line | Meaning | In the merged profile |
|---|---|---|
| `MISMATCH` | a value changed other DPs or values than the profile says | unchanged, check the mapping |
| `CHECK` | the unit did not do a gateway write | unchanged |
| `WRITE OK` | every gateway write matched and you saw it | `device_confirmed_change`, `physical_confirmation: write` |
| `READ OK` | every read check matched | at least `physical_confirmation: read`; a lower confidence becomes `device_read` with `writable: false` |
| `MEASURED` | a measurement no step can set (the room temperature) was in the reads | at least `physical_confirmation: read`, a lower confidence becomes `device_read`; read only |
| `OTHER DP` | the sessions point at another DP | unchanged |
| `NEW` | a function the profile lacks | added from the sessions |
| `ENERGY` | an energy DP | added as a hidden function |
| `-` | a function no session touched | unchanged |

The merged profile goes to `data/diagnostics/proposal-<id>.yaml` (`--out`
another file); the base file is never changed. Review the merged file, then
copy it over the profile yourself and run `validate-profile`.

<!-- section: share -->
## What you may share

You may share the files the gateway writes to `data/diagnostics/`
(`snapshot-*.json`, `capture-*.json`): they hold no `local_key`, no full
`device_id`, no IP or MAC address; the device appears as `dev-<hash>`.

Never share `.env`, `config/gateway.yaml` (it has your IP addresses), the
`tinytuya` wizard files, a backup of `data/`, or a screenshot that shows a
key.
