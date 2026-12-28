# GatewayBridge protocol (contract C3, version 2)

This document describes the messages between the core process (Python,
`gateway/bridge.py`) and the SUPLA process (C++, `supla/src/bridge_client.cc`).
The machine-readable schema is `contracts/bridge-v2.schema.json`; the shared
contract cases are in `contracts/bridge-cases/`. The Polish version is
`docs/ipc-protocol.pl.md` and has the same sections in the same order.

Words used below: **gateway** is the core process, **SUPLA process** is the
`supla-gateway` binary, **session** is one socket connection.

<!-- section: overview -->
## Overview

The SUPLA process is a child of the core process in the same container
(ADR 0003). It knows nothing about Tuya: it gets the list of devices, their
fixed channel numbers and their confirmed state from the gateway, and sends
back commands from SUPLA Cloud and its own connection status. The gateway is
the only source of truth for device state (ADR 0006).

| Direction | Messages |
|---|---|
| SUPLA process to gateway | `hello`, `heartbeat`, `command`, `supla_status`, `schedule`, `check_update`, `room_reading` |
| gateway to SUPLA process | `welcome`, `heartbeat`, `snapshot`, `device_added`, `device_removed`, `state_update`, `command_result`, `update_info`, `room_sensors`, `error` |

<!-- section: transport -->
## Transport and framing

- Unix domain socket `/run/gateway/bridge.sock` (the path comes to the SUPLA
  process in `GATEWAY_BRIDGE_SOCKET`). The socket file has mode 0600 before
  `listen` and belongs to the container user (UID 10001); `/run/gateway` is a
  tmpfs with mode 0700.
- JSON Lines: one UTF-8 JSON object per line, ended by `\n`.
- At most 64 KiB (65 536 bytes) per line, newline not counted.
- Unknown fields are ignored by both sides. New optional fields can be added
  without a new version.
- Several sessions may be open at once (the SUPLA process and, in tests, a
  test client). Events go to every session that finished the handshake;
  `command_result` goes only to the session that sent the command.

<!-- section: versioning -->
## Version and handshake

Version 2 is the only version both sides speak (ADR 0004). Version 1 (U1 to
U4) is gone, together with `contracts/bridge-v1.schema.json`.

1. The SUPLA process connects and sends `hello` with `supported_versions: [2]`.
2. The gateway answers `welcome` with `version: 2` and the time limits, then
   `snapshot`.
3. From then on every message on both sides carries `v: 2`.

Rules:

- A `hello` without 2 in `supported_versions` gets `error`
  `unsupported_version`, and the gateway closes the connection after the error.
- After the handshake a message with `v` other than 2 gets `error`
  `unsupported_version`; the connection stays open.
- Before `hello` the gateway accepts only `hello`. Any other message gets
  `error` `unknown_type`, and the session keeps waiting for `hello`.
- Without `hello` for `heartbeat_timeout_s` (15 s by default) the gateway
  closes the connection.

<!-- section: validation -->
## Validation order of incoming lines

The gateway checks every incoming line in this order and stops at the first
problem. Each problem gets one `error`; the connection stays open (except for
the `hello` without version 2 above), and only a valid message reaches the
core.

| Step | Problem | `error.code` |
|---|---|---|
| 1 | line longer than 64 KiB | `message_too_large` |
| 2 | not JSON, or not a JSON object | `malformed_json` |
| 3 | `type` unknown, not sent by the SUPLA process, or not `hello` before the handshake | `unknown_type` |
| 4 | `v` other than 2 (after the handshake) | `unsupported_version` |
| 5 | message does not match its schema definition (also `hello`) | `malformed_json` |
| 6 | `command` for a device that is not configured | `unknown_device` |

A `hello` that does not match the schema gets `malformed_json`, and the
session keeps waiting for a valid `hello`. Validators are built once per
message type. Outgoing messages are validated against the schema in tests,
not at run time.

<!-- section: session -->
## Session lifecycle

```mermaid
stateDiagram-v2
    [*] --> Connected: accept
    Connected --> Ready: hello v2 / welcome + snapshot
    Connected --> Closed: hello without v2 / unsupported_version
    Connected --> Closed: no hello for 15 s, or EOF
    Connected --> Connected: other message or bad line / error
    Ready --> Ready: heartbeat, command, supla_status, schedule, check_update, room_reading, bad line / error
    Ready --> Closed: no heartbeat for 15 s, or EOF
    Closed --> [*]
```

Text version: after `accept` the session waits for `hello`. Other messages
and bad lines before `hello` get `error`, and the session keeps waiting. A
`hello` with version 2 moves the session to Ready (`welcome`, then
`snapshot`); a `hello` without version 2 ends with an error and closes the
session. No `hello` or no heartbeat for `heartbeat_timeout_s`, or the other
side closing the socket, ends the session. The SUPLA process then connects
again (backoff from 0.5 s to 10 s) and gets a new `snapshot`.

<!-- section: shared-types -->
## Shared types

These definitions are in `$defs` of the schema and are shared with the core
API (C7) and the CLI status (C5).

- `HvacState`: `power` (boolean), `mode` (string, open list: `cool`, `heat`,
  `dry`, `fan`, `auto`), `target_temperature` (number, always °C),
  `current_temperature` (number or null), `fan_speed` (string or null) and
  `swing` (string, boolean for a yes/no profile function (U6), or null; values
  from the profile), `features` (object of boolean, string or
  number values, one key per extra function). Every field is optional in a
  command. A receiver that does not know a `mode` value shows the mode as
  unknown and does not reject the message.
- `ConnectionState`: `online`, `offline`, `connecting`, `config_error`,
  `auth_error`, `disabled`.
- `Capabilities`: object keyed by function (`power`, `mode`,
  `target_temperature`, `current_temperature`, `fan_speed`, `swing`,
  `features.<name>`). Each value has `access` (`writable`, `read_only`,
  `hidden`) and optional `type` (`boolean`, `integer`, `enum`, `string`,
  `composite`, from the device profile), `values`, `minimum`, `maximum`,
  `step`.
- `ChannelRange`: `first` (integer ≥ 0) and `size` (integer ≥ 1).
- `CommandStatus`: `confirmed`, `timeout`, `superseded`,
  `rejected_unconfirmed_function`, `device_offline`, `invalid`, `duplicate`.
  `superseded` means the device confirmed another value during the command
  (remote control, phone app or another command); the confirmed state wins.
  `duplicate` means a repeated `command_id`; the command is not run again.
- `ExtraChannel`: see the section on extra channels.
- `DeviceEntry`: `device_id` (the fixed id from `gateway.yaml`, never the Tuya
  id), `name`, `channel_range`, `subdevice_id` (1 to 255, stored in
  `channels.json`, ADR 0001), `capabilities`, `extra_channels` (list, may be
  empty), `state`, `connection_state`, `state_revision` (integer ≥ 0).

<!-- section: msg-hello -->
## `hello`

SUPLA process to gateway, first message of every session.

```json
{"v": 2, "type": "hello", "client": "supla-gateway", "supported_versions": [2]}
```

Required: `v`, `type`, `client`, `supported_versions`. The gateway answers
`welcome` and `snapshot`, or `error` `unsupported_version` and closes the
connection when 2 is missing from `supported_versions`.

<!-- section: msg-welcome -->
## `welcome`

Gateway to SUPLA process, the answer to a valid `hello`.

```json
{"v": 2, "type": "welcome", "session_id": "s1", "version": 2,
 "timeouts": {"command_confirm_s": 10, "heartbeat_interval_s": 5, "heartbeat_timeout_s": 15}}
```

`version` is the chosen version (always 2). `timeouts` gives the limits the
SUPLA process uses: `command_confirm_s` (from `gateway.yaml`, 10 s by
default), `heartbeat_interval_s` (5 s) and `heartbeat_timeout_s` (15 s).
Optional: `gateway_version` (SUPLA Cloud shows it as the firmware version)
and `update_check` (`true`: the gateway answers `check_update`, so SUPLA
Cloud may show its update buttons).

<!-- section: msg-heartbeat -->
## `heartbeat`

Both directions, every `heartbeat_interval_s` after the handshake.

```json
{"v": 2, "type": "heartbeat", "ts": "2026-12-10T00:00:00Z"}
```

`ts` is a UTC time stamp. The gateway closes a session that sent no
heartbeat for `heartbeat_timeout_s`; the SUPLA process drops a connection
that brought no line at all for `heartbeat_timeout_s` and connects again. The
time of the last heartbeat from the SUPLA process feeds the health check
(more than 60 s after start, no bridge session for more than 30 s makes the
container unhealthy).

<!-- section: msg-snapshot -->
## `snapshot`

Gateway to SUPLA process, right after `welcome` on every connection and
again when the bridge fell behind the core events.

```json
{"v": 2, "type": "snapshot", "devices": [
  {"device_id": "test-ac-1", "name": "Living room",
   "channel_range": {"first": 0, "size": 16}, "subdevice_id": 1,
   "capabilities": {"power": {"access": "writable", "type": "boolean"},
                    "fan_speed": {"access": "read_only", "type": "enum", "values": ["low", "high"]}},
   "extra_channels": [{"function": "fan_speed", "kind": "level", "offset": 2,
                       "active": true, "access": "read_only", "values": ["low", "high"]}],
   "state": {"power": true, "fan_speed": "low"},
   "connection_state": "online", "state_revision": 7}]}
```

`devices` lists every device the bridge sends (see "Devices not sent to the
SUPLA process"). The whole line must fit in 64 KiB; the core keeps a size
budget for it (same section).

<!-- section: msg-device_added -->
## `device_added`

Gateway to SUPLA process, when a device is added or enabled while the gateway
runs.

```json
{"v": 2, "type": "device_added", "device": {"device_id": "test-ac-2", "...": "a DeviceEntry"}}
```

`device` is a full `DeviceEntry` with `extra_channels`. The SUPLA process
creates the channels in the given range.

<!-- section: msg-device_removed -->
## `device_removed`

Gateway to SUPLA process, when a device is removed or disabled.

```json
{"v": 2, "type": "device_removed", "device_id": "test-ac-2", "reserved": true}
```

With `reserved: true` the channel range stays reserved: the SUPLA process
stops serving the channels and leaves them offline. With `reserved: false`
it removes them as far as `supla-device` allows (`UNVERIFIED`, handled in U6).

<!-- section: msg-state_update -->
## `state_update`

Gateway to SUPLA process, after every confirmed change of a device state or
of its connection state.

```json
{"v": 2, "type": "state_update", "device_id": "test-ac-1",
 "state": {"power": true, "mode": "cool", "target_temperature": 22, "features": {"humidity_current": 48}},
 "connection_state": "online", "state_revision": 8}
```

Only state confirmed by the device is sent (FR4.2); a requested but not yet
confirmed value never appears here. The state of an extra channel is in
`state.features.<name>` (or `state.fan_speed`, `state.swing`).

<!-- section: msg-command -->
## `command`

SUPLA process to gateway, a change requested in SUPLA Cloud.

```json
{"v": 2, "type": "command", "command_id": "c-1", "device_id": "test-ac-1",
 "changes": {"power": false, "mode": "heat", "target_temperature": 21.5}}
```

`command_id` has 1 to 128 characters and is unique per command. `changes` is
an `HvacState` with only the fields to change; a command from an extra
channel uses the key of that function (for example
`{"features": {"fresh": true}}`). Each command runs in its own task, so a slow
or failing command of one device does not delay messages of other devices.
A command for an unknown device gets `error` `unknown_device` and no
`command_result`.

<!-- section: msg-command_result -->
## `command_result`

Gateway to SUPLA process, the final result of one `command`.

```json
{"v": 2, "type": "command_result", "command_id": "c-1", "status": "confirmed",
 "state": {"power": false, "mode": "heat", "target_temperature": 21.5}}
```

`status` is a `CommandStatus`; `state` (optional) is the confirmed state.
The gateway always sends the result at the latest after `command_confirm_s`
(plus a 1 s margin inside the gateway); the SUPLA process treats a command
without a result after `command_confirm_s` plus 2 s as lost. A function
without confirmed write access gets `rejected_unconfirmed_function`. Commands
still running when the bridge connection breaks are finished by the core;
their results are not repeated, and the next `snapshot` shows the confirmed
state.

While `power` is `false`, a setting is held in the core and written after the
unit is turned on. The bridge reports such a command as `confirmed`, and
`state` in `command_result`, `state_update` and `snapshot` shows the held
values, so the SUPLA channels keep what the user set.

There is no message for "accepted" or "written": `command_result` is the
only answer, and its status is final. Two rules keep it honest:

- The core never writes a change it has already ended. A write that still
  waits in the device queue when every command of its batch has a final
  status (`timeout`, `device_offline`, gateway stopping) is dropped; a write
  already running is not interrupted.
- The SUPLA process sends one command per device at a time. When the result
  (or its own timeout) arrives it shows the confirmed state, except on a
  channel the user changed again meanwhile: that channel keeps the user's
  value, and the difference to the confirmed state goes out as the next
  command.

<!-- section: msg-supla_status -->
## `supla_status`

SUPLA process to gateway, after every change of its connection to SUPLA
Cloud.

```json
{"v": 2, "type": "supla_status", "cloud_connection": "connected", "registration": "registered"}
```

- `cloud_connection`: `connected`, `connecting`, `disconnected`.
- `registration`: `registered`, `pending`, `rejected_device_removed`,
  `rejected_registration_disabled`, `error`.
- `last_error` (optional): short text; it goes through the log redaction
  before it is stored or logged.

The gateway keeps the last status and shows it in `gateway status` together
with `bridge_connected`. For `rejected_registration_disabled` and
`rejected_device_removed` the core sets the instruction code
`registration_hint` (`enable_registration` or `device_removed`) and writes
one warning with the English instruction to the log for each change of
`registration`; the CLI shows the instruction in English or Polish
(`--lang`). A rejected registration does not change the health check. The
message never contains the GUID or AUTHKEY.

<!-- section: msg-schedule -->
## `schedule`

SUPLA process to gateway: the weekly schedule of a device's HVAC channel,
read only, for the preview in the panel (S3). It is sent after the
registration (`registered`), then only when it changed (checked every 5
seconds), and again after a new bridge session.

```json
{"v": 2, "type": "schedule", "device_id": "test-ac-1", "enabled": true,
 "programs": [{"id": 1, "mode": "heat", "heat": 21.0, "cool": null}],
 "days": ["000...111...000", "...7 strings of 96 characters"]}
```

- `enabled`: the channel works by the schedule (`false`: manual mode).
- `programs`: at most 4, `id` 1-4, `mode` as in the state (`off` for an
  off program), `heat` and `cool` in °C or `null`.
- `days`: 7 strings, Monday first, 96 characters `0`-`4` each: the program
  of every quarter of an hour (`0`: no program). Local time of the
  container (`TZ`).

The gateway keeps the last schedule of each device in memory only and never
writes anything back: the schedule is changed in the SUPLA app. A schedule
without 7 days of 96 quarters is rejected (`malformed_json`).

<!-- section: msg-check_update -->
## `check_update`

SUPLA process to gateway: somebody clicked "Check available updates" on the
page of the gateway in SUPLA Cloud.

```json
{"v": 2, "type": "check_update"}
```

The gateway asks ghcr.io for the newest version (not more often than once a
minute) and answers with one `update_info`. The SUPLA process waits 12 s and
then reports an error to SUPLA Cloud.

<!-- section: msg-update_info -->
## `update_info`

Gateway to SUPLA process, the answer to `check_update`.

```json
{"v": 2, "type": "update_info", "result": "available", "version": "0.2.0",
 "url": "https://example.invalid/changes"}
```

`result` is `available`, `up_to_date` or `error`; `version` and `url` (the
list of changes) come only with `available`. It is information only: a
request to install an update is refused in the SUPLA process
(`supla/src/update_check.cc`), because a container cannot replace itself.

<!-- section: msg-room_sensors -->
## `room_sensors`

Gateway to SUPLA process: the thermometers of other SUPLA devices to read
(SupLAN, protocol 30), at most one for each device. It goes out between
`welcome` and `snapshot`, and again when the setting changes.

```json
{"v": 2, "type": "room_sensors",
 "sensors": [{"device_id": "test-ac-1", "channel_id": 1234, "via": "server"}]}
```

`channel_id` is the id of the channel in SUPLA Cloud. `via`: `server` reads
it through the SUPLA server, `lan` directly in the home network. With an
empty list SupLAN stays off and nothing changes in the SUPLA registration.
The thermometers are fixed when the library starts, so a different list
later ends the process with exit code 3 and the gateway starts it again at
once.

<!-- section: msg-room_reading -->
## `room_reading`

SUPLA process to gateway: the state of a room thermometer, read only. It is
sent when the access or the reading changes (checked every 5 seconds) and
again after a new bridge session.

```json
{"v": 2, "type": "room_reading", "device_id": "test-ac-1", "access": "authorized",
 "temperature": 18.5, "age_s": 42}
```

| `access` | Meaning |
|---|---|
| `waiting` | no answer from SUPLA yet |
| `pending_approval` | the access has to be accepted in SUPLA Cloud |
| `rejected` | the access was rejected |
| `provisioning` | accepted, the keys are on the way |
| `authorized` | the gateway may read the channel |
| `invalid` | SUPLA does not know the channel |
| `own_channel` | a channel of this gateway |
| `no_room` | too many remote channels |
| `unsupported` | no SupLAN: the server refused protocol 30, or it did not start |

`temperature` (°C) and `age_s` (seconds since the reading arrived) are `null`
without a usable reading. The gateway shows the reading and what it would do
(`gateway/room.py`); no command to the unit comes from it.

<!-- section: msg-error -->
## `error`

Gateway to SUPLA process, an answer to a line it could not use.

```json
{"v": 2, "type": "error", "code": "malformed_json", "message": "the line is not valid JSON"}
```

| `code` | When |
|---|---|
| `message_too_large` | line longer than 64 KiB |
| `malformed_json` | not JSON, not an object, or off the schema |
| `unknown_type` | unknown or unexpected `type`, or not `hello` before the handshake |
| `unsupported_version` | `hello` without version 2 (connection closed), or `v` other than 2 |
| `unknown_device` | `command` for a device that is not configured |

`message` is English text for the log and never contains secrets. The
connection stays open after an `error`. The gateway does not accept `error`
from the SUPLA process (it would get `unknown_type`).

<!-- section: extra-channels -->
## Extra channels

Functions outside the native HVAC channel get their own SUPLA channels
(ADR 0007). The core computes them, stores them in `channels.json` and puts
them into `DeviceEntry.extra_channels`; the bridge only copies the list.

`ExtraChannel` fields:

| Field | Meaning |
|---|---|
| `function` | `fan_speed`, `swing` or `features.<name>` |
| `kind` | `switch` (type `boolean`), `level` (`enum`, `composite`), `measurement` (`integer`); type `string` gets no channel |
| `offset` | SUPLA channel number is `channel_range.first + offset`; 2 is `fan_speed`, 3 is `swing`, `features.*` from 4 |
| `active` | `false` when the function is gone from the profile, became `hidden`, or came back with another type |
| `access` | `writable` or `read_only`; always `read_only` when `active` is `false` |
| `values` | only for `level`, in profile order |

Rules:

- Offsets 0 (HVAC channel) and 1 (thermometer) are fixed (ADR 0001); 2 and 3
  are always reserved, even when the profile has no `fan_speed` or `swing`.
- A new `features.*` function gets the lowest offset from 4 that was never
  used in this allocation and is below `range_size`; new functions of one
  calculation go in alphabetical order.
- An assigned channel never changes its offset or kind and is never removed.
  A function that disappears stays with `active: false` and comes back to
  `active: true` with the same kind. A function that comes back with another
  type keeps the old entry inactive and gets no new channel (warning
  `extra_channel_kind_conflict`).
- No free offset gives the warning `extra_channel_range_full`; a failed write
  of `channels.json` gives `extra_channel_store_failed`, and the device runs
  with the channels already stored.
- Whether U6 uses the native HVAC channel or an extra channel for `fan_speed`
  and `swing` is decided in U6; an unused offset stays reserved.

<!-- section: device-filter -->
## Devices not sent to the SUPLA process

The bridge leaves a device out of `snapshot` and `device_added`, and sends no
`state_update` or `device_removed` for it, when the core marks it:

- `diagnostic_only` (profile `diagnostic-only`): the device keeps its channel
  range and `subdevice_id`, but no SUPLA channels exist for it. After a change
  to a normal profile the channel numbers are the same.
- `bridge_excluded` (snapshot size budget): at start and when a device is
  added, the core computes the worst-case size of each entry (longest values
  from `Capabilities`, a `string` value without `values` counted as 32
  characters, numbers as 12 characters, e.g. a negative scaled value such as
  `-214748364.8`, all extra channels). An
  entry over 8 KiB, and the first device that does not fit into one 64 KiB
  `snapshot` line together with the devices before it (and every later one),
  get `config_error` with code `bridge_snapshot_too_large`. The decision holds
  until the next restart. Removing a device does not free its share of the
  budget until the next restart, so after several remove/add cycles a new
  device can get `bridge_snapshot_too_large` even though the real `snapshot`
  would fit; restarting the gateway recomputes the budget.

Both flags exist only in the core API (C7 `DeviceView`), not in the C3
schema.

<!-- section: kept-rules -->
## Rules kept from version 1

- Socket mode 0600, owner the container user.
- At most 64 KiB per line; a longer line gets `message_too_large` and the
  connection stays open.
- Broken JSON gets `malformed_json` without closing the connection.
- Heartbeat every 5 s, broken connection after 15 s without a heartbeat.
- `welcome` and then `snapshot` after every connection.
- Only confirmed state crosses the bridge.
- A repeated `command_id` gets `duplicate` without running the command again.
- Unknown message types get `unknown_type`; unknown fields are ignored.

<!-- section: secrets -->
## What never crosses the bridge

The GUID and AUTHKEY of the SUPLA device, the Tuya `local_key` and the Tuya
device id never appear in any message. Devices are named only by the fixed
`id` from `gateway.yaml`. A test checks that no property name of the schema
is on the list of forbidden names (`guid`, `authkey`, `local_key`,
`tuya_device_id`, `password`, `secret`, `token` and variants).

<!-- section: contract-cases -->
## Contract cases

`contracts/bridge-cases/*.jsonl` holds the shared contract cases. The first
line of a file has `sides` (`gateway`, `supla` or both), `description` and
`setup`. Each next line is one step:

- `dir`: `to_gateway` or `to_supla`;
- `send`: `{"message": {...}}`, `{"raw": "<text>"}` or `{"oversize": <bytes>}`;
- `expect`: the answers of the gateway (compared on the given fields), or for
  `to_supla` what the C++ client does (`connected`, `client_sends`, `parsed`);
- `origin: "supla"`: the C++ test builds the same message itself and
  compares it with `send.message`;
- `core_event`: an event of the core that the gateway must forward;
- `wait_s` and `disconnect`: waiting and closing the connection;
- `valid: false`: a message that is wrong on purpose.

Every `message` without `valid: false` must pass the v2 schema. The pytest
runner (`tests/contract/test_bridge_cases.py`) plays the `to_gateway` steps
against a real `BridgeServer` with a stand-in core; the C++ runner
(`supla/tests/contract_cases_test.cc`, target `u5_tests`) plays the
`to_supla` steps against `BridgeClient`. Both use the shortened time limits
from `contracts/bridge-cases/_timeouts.json`. Every message type of the
schema has at least one case, and `tools/check_doc_sections.py` checks that
every type has a section in this document.

<!-- section: references -->
## References

- Schema: `contracts/bridge-v2.schema.json`.
- ADR 0003 (process architecture), ADR 0004 (IPC protocol), ADR 0006 (state
  synchronisation), ADR 0007 (channel identity) in `docs/adr/`.
- Architecture: `docs/architecture.md`.
