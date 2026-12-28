# Architecture of the SUPLA gateway for air conditioners

This document describes how the gateway is built: processes, components,
data on the volume and the flows of a command and of a state change. It
describes the state after unit U6. The Polish version is
`docs/architecture.pl.md` and has the same sections in the same order.
Decisions and their alternatives are in `docs/adr/` (index:
`docs/adr/index.md`).

<!-- section: purpose -->
## Purpose

The gateway connects air conditioners that speak the Tuya LAN protocol to
SUPLA Cloud. It runs as one Docker container on the user's host (a NAS or a
small Linux machine), talks to the air conditioners only in the local
network, and shows each air conditioner in SUPLA as a subdevice with an HVAC
channel, a thermometer and extra channels. The meaning of the device data
points (DPS) comes from device profiles in `profiles/`; values that were not
confirmed on a device stay `UNVERIFIED` and read-only.

<!-- section: processes -->
## Processes

```mermaid
flowchart LR
    tini["tini (PID 1)"] --> core["gateway run (Python core process)"]
    core -->|child process, stdout to the log| supla["supla-gateway (C++ SUPLA process)"]
    core <-->|"bridge.sock (C3 v2)"| supla
    cli["gateway CLI (docker exec)"] <-->|"admin.sock (C5)"| core
    core <-->|Tuya LAN| ac["air conditioners"]
    supla <-->|TLS| cloud["SUPLA Cloud"]
```

Text version: `tini` is PID 1 and starts `gateway run`, the core process in
Python. The core process starts the SUPLA process `supla-gateway` (C++ on
`supla-device`) as its child, forwards the child's output to its own log and
restarts it with backoff when it exits. The two processes talk only through
the Unix socket `/run/gateway/bridge.sock` (contract C3 version 2,
`docs/ipc-protocol.md`). The CLI in the same container talks to the core
through `/run/gateway/admin.sock` (contract C5). Only the core talks to the
air conditioners; only the SUPLA process talks to SUPLA Cloud.

Why two processes in one container: ADR 0003. Why C++ for SUPLA: ADR 0002.

- The container runs as UID and GID 10001, with `network_mode: host`.
- `SIGTERM` stops the core: admin socket, core (running commands get their
  results), then the SUPLA process (`SIGTERM`, `SIGKILL` after the grace
  time), then the bridge.
- The health check `gateway health` reads `/run/gateway/health.json`, which
  the core writes every 5 s. It is unhealthy when the SUPLA process is
  `down` or `blocked`, when it is `restarting` or `paused` for more than
  30 s, or when more than 60 s after start there was no bridge session for
  more than 30 s. A rejected SUPLA registration does not change it. The
  command (`gateway/entry.py`, `gateway/healthcheck.py`) loads no other part
  of the gateway, because Docker starts it every 5 s.
- The exit code of the SUPLA process sets what the core does next: 0 after
  `SIGTERM`, 1 restart with backoff (`down`), 3 restart at once because the
  channel set changed (`restarting`), 4 no restart (`blocked`, the reason is
  in `/data/supla/blocked-reason`). Section "SUPLA process (U6)" has the
  details.

<!-- section: components -->
## Components

| Component | Code | Task |
|---|---|---|
| DeviceRegistry | `gateway/registry/` | `gateway.yaml` and `devices.panel.yaml`, stable channel ranges, `SubDeviceId` and extra channels in `channels.json` |
| SecretStore | `gateway/secrets/` | device secrets from variables, files, Docker secrets or the encrypted store |
| TuyaTransport | `gateway/transport/` | one connection per air conditioner (TinyTuya); `FakeTuyaTransport` for tests and the simulator |
| DeviceProfiles | `gateway/profiles/`, `profiles/` | mapping DPS to the HVAC model, access per function (`writable` only with evidence levels 1-3) |
| StateSync | `gateway/state/` | confirmed state, commands and batches, one supervisor thread per device, hang watchdog, events |
| CoreRuntime | `gateway/core/` | core API (C7) used by the bridge, the admin socket and later the panel |
| GatewayBridge | `gateway/bridge.py` | C3 v2 server: validation, handshake, snapshot, events, commands |
| SuplaGateway | `supla/src/` | SUPLA process: `BridgeClient`, `StartupGuard`, `GatewayConfig`, `ChannelRegistry`, HVAC channels (`GatewayHvac`, `ModeMap`, `CommandDeduper`), thermometers, extra channels (`switch`, `level`, `measurement`), identity store, link to SUPLA Cloud |
| SuplaSupervisor, IdentityResetter | `gateway/runtime.py`, `gateway/supla_identity.py` | start, restart, `pause()`/`resume()` of the SUPLA process by exit code; `gateway supla-identity reset` with a journal and recovery |
| Diagnostics | `gateway/diagnostics/` | CLI `gateway inspect`, `capture`, `propose-profile`, `validate-profile`, `status` |
| Observability | `gateway/observability/` | logs with redaction, error log, health file, status board (SUPLA status) |
| Admin socket | `gateway/admin/` | C5 server for the CLI |
| UpdateChecker | `gateway/updates.py` | once a day the newest published version from ghcr.io (information for the panel and SUPLA Cloud) |

The local web panel (LocalPanel) comes in unit U7.

```mermaid
flowchart TD
    Bridge[GatewayBridge] --> Core[CoreRuntime C7]
    Admin[Admin socket C5] --> Core
    Core --> StateSync
    Core --> DeviceRegistry
    Core --> DeviceProfiles
    Core --> Observability
    DeviceRegistry --> SecretStore
    StateSync --> TuyaTransport
    StateSync --> DeviceProfiles
    SuplaGateway -->|C3 v2| Bridge
```

Text version: the bridge and the admin socket use only the core API
(`CoreRuntime`, C7). The core holds StateSync, DeviceRegistry,
DeviceProfiles and Observability. DeviceRegistry resolves secrets through
SecretStore. StateSync calls TuyaTransport and maps data with
DeviceProfiles. The SUPLA process reaches the core only through the bridge.
The graph has no cycles: StateSync publishes events, and its clients
subscribe (ADR 0006).

<!-- section: data -->
## Data on the volume

The volume `/data` (mode 0700, owner 10001) holds:

| File | Content | Owner |
|---|---|---|
| `channels.json` | format 3: per device id a channel range, `subdevice_id`, status (`active` or `reserved`) and `extra_channels` (`function -> {offset, kind}`) | DeviceRegistry |
| `channels.json.v1.bak`, `channels.json.v2.bak` | copies of older formats made before a migration | DeviceRegistry |
| `supla/identity` | GUID and AUTHKEY of the SUPLA device, created once on the first start with `SUPLA_EMAIL` and `SUPLA_SERVER` | SuplaGateway |
| `supla/config.json` | SUPLA configuration the library and SUPLA Cloud write, including the weekly schedule | SuplaGateway (`GatewayConfig`) |
| `supla/channels-registered.json` | channels registered in SUPLA Cloud; a channel missing from the snapshot stays as an offline channel | SuplaGateway (`ChannelRegistry`) |
| `supla/rejected`, `supla/blocked-reason` | rejection marker (no connection to SUPLA Cloud until a reset) and the reason of exit code 4 | SuplaGateway |
| `supla/identity-backup-<time>/` | the old SUPLA files after `gateway supla-identity reset`; never removed automatically | IdentityResetter |
| `secrets/store.enc`, `secrets/store.key` | encrypted secrets of devices added in the panel, and the key in `keyfile` mode | SecretStore |
| `config/devices.panel.yaml` | devices added in the panel (secrets only as references) | DeviceRegistry |
| `diagnostics/` | anonymised snapshots and captures | Diagnostics |
| `logs/` | optional log file with rotation | Observability |
| `profiles/` | profiles saved from the panel's new-device wizard (S8), read with the image profiles; an id may exist only once | Core (`save_profile`), DeviceProfiles |
| `history.sqlite3` (with `-wal`, `-shm`) | history for the panel chart: one sample per device per minute (room and target temperature, humidity, power, mode) and one row per energy measuring window (2 minutes, seconds and Wh), SQLite `WITHOUT ROWID` keyed by device and time; kept `GATEWAY_HISTORY_DAYS` days (90) and at most `GATEWAY_HISTORY_MAX_MB` (100); a broken file is moved to `history.sqlite3.broken`; the table `events` is the device journal (DP changes, state changes, commands, connection changes; 7 days) | Core (`gateway/history.py`, `gateway/journal.py`) |
| `energy.json` | energy use per device and day in Wh (400 days) and the last measuring window, for profiles with `profile.energy`; written at most every 10 minutes and at the stop; a broken file is moved to `energy.json.broken` | Core (`gateway/energy.py`) |
| `thermostat.json` | the phase of each room thermostat (running, idle, paused), since when and what was sent; exists only while a thermostat works, never in a backup | Core (`gateway/thermostat.py`) |
| `held-settings.json` | settings changed while a device is off, until they are written after it is turned on; exists only while something waits, never in a backup | Core (`gateway/held.py`) |
| `device-settings.json`, `device-images/<id>[.off].<png\|jpg\|svg>` | names given in the panel to `gateway.yaml` devices (the file is read-only) and the device pictures; a broken file is moved to `device-settings.json.broken` and the settings start empty; a removed device loses its name and picture | Core (`gateway/device_settings.py`, `gateway/media.py`) |

Every file is written atomically (temporary file, `fsync`, `rename`) with
mode 0600; `/data/supla` has mode 0700. `/config/gateway.yaml` is mounted
read-only. Secrets of devices
never go into `gateway.yaml`, logs, the bridge or the image.

<!-- section: channels -->
## Channel numbers

Every device id gets a fixed range of SUPLA channel numbers (16 by default)
and a fixed `SubDeviceId` (ADR 0001). Inside the range:

| Offset | Channel |
|---|---|
| 0 | HVAC channel |
| 1 | thermometer (main thermometer of the HVAC channel) |
| 2 | `fan_speed` (reserved) |
| 3 | `swing` (reserved) |
| 4 and up | `features.*`, the lowest offset never used, new functions in alphabetical order |

A number, once assigned, never changes its kind and is never removed: SUPLA
Cloud reports a channel conflict when a channel disappears or changes its
type. A function that is gone stays as an inactive channel (ADR 0007). A
disabled or removed device keeps its range as `reserved`.

<!-- section: flow-state -->
## Flow of a state change

```mermaid
sequenceDiagram
    participant AC as air conditioner
    participant T as TuyaTransport (supervisor thread)
    participant S as StateSync
    participant B as GatewayBridge
    participant P as SUPLA process
    participant C as SUPLA Cloud
    AC->>T: DPS report or read
    T->>S: raw DPS (call_soon_threadsafe)
    S->>S: profile mapping, compare with the last published state
    S-->>B: StateUpdate event
    B->>P: state_update (v 2)
    P->>C: channel values
```

Text version: the supervisor thread of a device gets a DPS report or reads
the state. The raw DPS go to the asyncio loop. StateSync maps them with the
profile into the HVAC model and publishes `StateUpdate` only when the
confirmed state differs from the last published one (always after a
reconnection). The bridge sends `state_update` to every connected session,
and the SUPLA process sets the channel values in SUPLA Cloud. A change made
with the remote control or the phone app takes the same way and never
becomes a command (no loop).

<!-- section: flow-command -->
## Flow of a command

```mermaid
sequenceDiagram
    participant C as SUPLA Cloud
    participant P as SUPLA process
    participant B as GatewayBridge
    participant S as StateSync
    participant T as TuyaTransport (supervisor thread)
    C->>P: new value of a channel
    P->>B: command (command_id, changes)
    B->>S: submit_command
    S->>S: checks, batch (300 ms of quiet, at most 1 s)
    S->>T: write DPS
    T->>S: confirming read
    S-->>B: result and StateUpdate
    B->>P: command_result, state_update
```

Text version: SUPLA Cloud sends a new value to the SUPLA process, which
sends `command` with a unique `command_id`. The bridge validates the line
and calls `submit_command`. StateSync checks the command (known device,
function with confirmed write access, valid value) and puts it into the
collecting batch of the device; the batch closes after 300 ms of quiet or
1 s after its first command. The supervisor thread writes the DPS, then
reads the state again. Only the confirmed state ends the command:
`command_result` with `confirmed`, `superseded`, `timeout` or another
status, and `state_update`. Without confirmation within `command_confirm_s`
the result is `timeout`, and a write of that batch still waiting in the
supervisor queue is dropped, so the device never gets a change already
reported as failed.

<!-- section: supla-process -->
## SUPLA process (U6)

```mermaid
flowchart TD
    start["supla-gateway start (umask 077)"] --> guard["StartupGuard"]
    guard -->|"reset journal, damaged or lost identity, damaged registry"| blocked["exit code 4 (blocked)"]
    guard -->|"rejected marker"| offline["channels, no SUPLA Cloud"]
    guard -->|ready| config["GatewayConfig.init()"]
    config --> snapshot["channels from snapshot and registry"]
    snapshot --> cloud["StartCloud: begin() with SUPLA_EMAIL and SUPLA_SERVER"]
    cloud -->|"channel set changed, 5 s window"| restart["commit(), exit code 3"]
```

Text version: at start the SUPLA process sets `umask 077` and runs
`StartupGuard`. A leftover reset journal, a damaged identity, an identity
missing although the channel registry has channels, or a damaged channel
registry write `blocked-reason` and end the process with exit code 4;
the core then keeps it stopped (`blocked`) and the container becomes
unhealthy without a restart loop. A rejection marker keeps the process away
from SUPLA Cloud. Otherwise `GatewayConfig` reads `/data/supla/config.json`
once, the channels are created from the bridge `snapshot` and the channel
registry, and only then `StartCloud` calls `begin()`. A change of the
channel set (new device, new extra channel) waits 5 s, saves the
configuration with `commit()` and ends with exit code 3; the core restarts
the process at once.

- **Identity.** A new identity is created only when both `SUPLA_EMAIL` and
  `SUPLA_SERVER` are set (as in U1); the log then shows
  `.../supla/identity: new identity created`. Without them no identity file
  is created and the process does not connect. An existing file is loaded
  and its values go to the redactor at once.
- **Fixed connection values.** `GatewayConfig` always uses port 2016 with
  TLS (`security_level` 0) and the SUPLA protocol; GUID, AUTHKEY, e-mail and
  server never come from `config.json`.
- **Channels.** HVAC channel with the function `HVAC_THERMOSTAT_HEAT_COOL`
  (`cool` -> `COOL`, `heat` -> `HEAT`, `auto` -> `HEAT_COOL`), thermometer,
  and extra channels by kind: `switch` (`VirtualRelay`), `level`
  (`GatewayDimmer`), `measurement` (`VirtualHygroMeter`). Every channel shows
  only the confirmed state; a change in SUPLA that is not confirmed goes
  back. A channel that SUPLA Cloud knows and the snapshot no longer has stays
  as an offline channel.
- **Rejection and reset.** When SUPLA Cloud rejects the gateway, the process
  writes `/data/supla/rejected` and stops connecting, also after a restart.
  `gateway supla-identity reset --confirm <gateway.name>` (C5) pauses the
  SUPLA process, moves `config.json`, `channels-registered.json`, `rejected`
  and `identity` into `identity-backup-<time>/` with a journal, and resumes
  it with a new identity. Refusals: `confirm_mismatch`, `supla_not_rejected`,
  `device_busy`, `reset_timeout`, `io_error`.
- **Time zone.** The weekly schedule uses the local time of the container
  (`TZ`, `Europe/Warsaw` in `docker-compose.yml`); the image has no `ENV TZ`.

<!-- section: supla-limits -->
## Schedule rule and mode limitation

- **Schedule rule (decision 2B).** While the HVAC channel is in schedule
  mode, the program wins over changes from the remote control and the vendor
  phone app: the process sends a command that restores the program, at most
  once per 60 s per device, and one program point gives at most one command.
  To let the remote control win again, switch the channel to manual mode in
  the SUPLA app. In manual mode the confirmed state wins.
- **Limitation 1B.** `supla-device` v26.12 does not support the `dry` and
  `fan` modes. When the air conditioner confirms one of them, the HVAC
  channel shows `OFF` while the device runs. This `OFF` sends no command
  (`shadow_off`). Turning the device off from the SUPLA app is then not one
  step, because the channel already shows `OFF`. Workaround: choose a mode in
  the app (for example `COOL`), then `OFF`, or turn the device off with the
  remote control or its panel. `gateway status` shows this limitation.
- In schedule mode a confirmed `dry`/`fan` from the remote control wins over
  the program until the device returns to a mode SUPLA supports; a new
  program point with `OFF` still turns the device off.
- All mode mapping is in one place (`ModeMap`), so `DRY` and `FAN_ONLY` can be
  turned on with one change once the library supports them. The behaviour on
  a real air conditioner is `UNVERIFIED` (`REQUIRES_PHYSICAL_DEVICE`).

<!-- section: isolation -->
## Fault isolation

- Each device has its own supervisor thread, queue, transport instance,
  reconnect backoff and hang watchdog. A hanging or broken air conditioner
  does not delay the others.
- Each bridge command runs in its own task.
- A device with a configuration error, a missing profile or an unknown
  secret gets `config_error`; the other devices start.
- A failure of the SUPLA process does not stop the core; the core restarts
  it with backoff (exit code 1) or at once (exit code 3). Exit code 4 is not
  restarted: the state on disk needs a person. A broken bridge connection ends with a new `snapshot`
  after the reconnection.
- An unreadable `channels.json` or one of an unknown format is never
  overwritten; no device starts until the file is fixed or restored.

<!-- section: security -->
## Security

- Secrets (`local_key`, GUID, AUTHKEY, passwords) are never logged; every
  log line and the output of the SUPLA process go through redaction.
- The SUPLA process gets only an allowed list of environment variables.
- Sockets have mode 0600 in a directory with mode 0700; the bridge checks
  every incoming line (size, JSON, type, version, schema).
- Writing to a device is allowed only for functions with evidence levels
  1-3 (read from the device, schema of the device, change confirmed on the
  device).
- The image holds no test data, contract cases, development packages or
  files from `helpers/`; `tools/check_image_files.py` checks it.

<!-- section: build -->
## Build and quality gate

The image is built in stages: `builder-cpp` builds `supla-gateway` with CMake
and pinned submodules, `builder-python` installs the production packages
with `uv`, and `runtime` holds only what runs. `make check` is the local and
CI gate: repository checks (including `tools/check_doc_sections.py` for this
document pair), lint, types, dependencies, secrets, vulnerabilities, tests
with line coverage of at least 80% for Python and for C++, image, end-to-end
test in the container, and a resource report.

<!-- section: adr -->
## Decisions

| ADR | Decision |
|---|---|
| [0001](adr/0001-supla-device-model.md) | one SUPLA device with air conditioners as subdevices, fixed channel ranges |
| [0002](adr/0002-supla-integration-language.md) | SUPLA process in C++ on `supla-device` |
| [0003](adr/0003-process-architecture.md) | two processes in one container, the core supervises the SUPLA process |
| [0004](adr/0004-ipc-protocol.md) | Unix socket with JSON Lines, version 2 only, shared contract cases |
| [0005](adr/0005-device-profile-format.md) | device profiles as YAML files with evidence levels |
| [0006](adr/0006-state-synchronization.md) | confirmed state as the only truth, batches, events |
| [0007](adr/0007-channel-identity.md) | stable extra channels that never change or disappear |
