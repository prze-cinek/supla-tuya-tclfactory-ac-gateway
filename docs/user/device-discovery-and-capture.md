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
and protocol versions. Put the address into `connection.address` and the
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

The capture wizard records, step by step, which DP changes when you change
one setting with the remote control and with the Smart Life app. The result
is the evidence a profile is built from.

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --lang pl
```

`-it` is needed: the wizard asks questions. How it works:

1. **Baseline, 30 seconds: do not touch anything.** The wizard records which
   DPs change by themselves (clocks, counters). They go on the "background"
   list and are ignored later.
2. **Steps.** For each function (power, target temperature, mode, fan
   speed, swing, turbo, eco, quiet, i_feel, fresh, fresh_fan) the wizard asks
   twice: once for the remote control, once for the Smart Life app.
3. **Change the setting only after the prompt appears.** The wizard reads
   the device just before it shows the prompt. A change made earlier is
   already in that reading and the step ends as `not_visible_locally`.
4. Make **one change per step**, press Enter, then wait 15 seconds while the
   wizard collects the changes.
5. For mode, fan speed, swing and fresh_fan the wizard repeats the step per
   value: set one value, type its name (for example `cool`, `heat`, `dry`,
   `fan`, `auto` for the mode, `low` or `high` for a fan), press Enter;
   an empty answer ends the function. For the target temperature, type the
   temperature in °C you set.
6. **Keep the unit ON** for temperature, mode, fan speed and swing steps.
   Many units do not report these settings while they are off.
7. `s` skips the current step (for example when you have no Smart Life app),
   `q` ends the session. What was collected is saved after every step.

Each step ends with a status:

| Status | Meaning |
|---|---|
| `single_dp` | exactly one DP changed: good evidence |
| `multiple_dps` | several DPs changed together (for example a mode and a fan) |
| `not_visible_locally` | nothing changed: the unit was off, the change was made before the prompt, or the setting is not visible over the local protocol |

Only some functions: `--steps power,mode,fan_speed` (names from the list in
point 2, comma separated). Shorter or longer waits: `--baseline 30` and
`--window 15` (seconds).

The session file is `data/diagnostics/capture-*.json`.

<!-- section: panel-capture -->
## Capture from the panel instead

The panel has the same wizard on screen S6 ("Capture wizard"), with the same steps
and the same file format. It needs a panel password: in the open mode
without a password, capture is refused. See `docs/user/panel.md`.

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
- `validate-profile` checks the file; `--snapshot <file>` also checks it
  against a saved snapshot.
- Profiles are part of the image. A new or changed profile works after
  `make image` and an update of the container (see `docs/user/operations.md`
  and, for developers, `docs/dev/how-to.md`).

<!-- section: share -->
## What you may share

You may share the files the gateway writes to `data/diagnostics/`
(`snapshot-*.json`, `capture-*.json`): they hold no `local_key`, no full
`device_id`, no IP or MAC address; the device appears as `dev-<hash>`.

Never share `.env`, `config/gateway.yaml` (it has your IP addresses), the
`tinytuya` wizard files, a backup of `data/`, or a screenshot that shows a
key.
