# SUPLA gateway for Tuya air conditioners

A small Docker gateway that connects air conditioners speaking the Tuya
local (LAN) protocol to [SUPLA](https://www.supla.org/). It talks to the air
conditioners only in your home network, shows each one in the SUPLA app as a
thermostat with extra channels, and has its own local web panel. The Polish
version of this file is [README.pl.md](README.pl.md).

![AC gateway panel: four air conditioners with room temperature, mode and target temperature](docs/img/control.en.png)

<!-- section: what -->
## What it is

- One Docker container on your own machine (for example a UGREEN DXP2800 NAS
  or a small Linux computer).
- Inside it, a Python core talks to every air conditioner over the Tuya LAN
  protocol, and a C++ process built on the official `supla-device` library
  talks to SUPLA Cloud. A local web panel runs in the same container.
- No Tuya cloud is used in normal operation. You need the device id and the
  local key of each air conditioner once, to configure it.
- What a data point (DP) of the air conditioner means comes from a device
  profile in `profiles/`. A function is writable only with evidence from a
  real device of that family: a local read, the device schema or a
  confirmed change. Which functions were actually written on a real unit is
  in the table [Checked on a real device](#checked-on-a-real-device).

<!-- section: works -->
## What works

With the profile `AC-like-Fresh` (air conditioners of "family B", protocol
3.3), every air conditioner appears in SUPLA as a subdevice with these
channels:

| SUPLA channel | What you can do |
|---|---|
| Thermostat (HVAC) | on/off, mode cool, heat or auto, target temperature 16–31 °C in 0.5 °C steps, weekly schedule |
| Thermometer | room temperature |
| Fan speed (slider) | auto, silent, low, medium-low, medium, medium-high, high, turbo |
| Swing (slider) | off, horizontal, vertical |
| Fresh-air fan (slider) | off, low, medium, high, auto |
| Humidity | room humidity as the unit reports it (read only; the tested unit always reported 0) |

The local panel (`http://<host>:9040`) shows a tile per air conditioner,
lets you control it, add or remove devices, look at raw data and run the
capture wizard that helps describe a new model.

<!-- section: pictures -->
## The panel in pictures

Rooms, temperatures and history in the pictures are made up; the panel runs here
on simulated devices. It has a dark and a light theme, Polish and English.

**One air conditioner:** mode, fan, swing, fresh air and the switches the unit has.

![Screen of one air conditioner with settings and functions](docs/img/device.en.png)

**History and schedule:** temperature and working time of the last 24 hours up to
90 days, and the weekly schedule set in the SUPLA app.

![Temperature history chart and weekly SUPLA schedule](docs/img/history.en.png)

**Energy use** (Teta): power and kWh per hour or day. The unit measures it
itself; the sums agreed with an energy meter in one check.

![Chart of power and energy use of the last day](docs/img/energy.en.png)

**On a phone:**

<p>
  <img src="docs/img/phone-control.en.png" alt="Air conditioner tiles on a phone" width="300">
  <img src="docs/img/phone-device.en.png" alt="One air conditioner on a phone" width="300">
</p>

<!-- section: verification -->
## Checked on a real device

Evidence levels of the profile `AC-like-Fresh`, as in
`profiles/AC-like-Fresh.yaml` (a test keeps this table and the profile in
step). `device_confirmed_change` with `write`: the gateway wrote the value
and the air conditioner changed. `device_read` with `read`: the meaning was
seen in local reads while the remote control and Smart Life changed it, but
a write of the gateway was not checked on the unit. `device_schema`: from
the device's own schema, read only.

| Function | Evidence level | Checked on the device |
|---|---|---|
| `power` | `device_confirmed_change` | `write` |
| `target_temperature` | `device_confirmed_change` | `write` |
| `current_temperature` | `device_schema` | `read` |
| `mode` | `device_confirmed_change` | `write` |
| `fan_speed` | `device_confirmed_change` | `write` |
| `swing` | `device_confirmed_change` | `write` |
| `features.fresh_fan` | `device_confirmed_change` | `write` |
| `features.humidity_current` | `device_schema` | `read` |
| `features.sleep` | `device_read` | `read` |
| `features.eco` | `device_read` | `read` |
| `features.light` | `device_read` | `read` |
| `features.beep` | `device_read` | `read` |
| `features.uv` | `device_read` | `read` |
| `features.gentle_wind` | `device_read` | `read` |
| `features.louver_vertical` | `device_confirmed_change` | `write` |
| `features.louver_horizontal` | `device_confirmed_change` | `write` |
| `features.fault_code` | `hypothesis` | `none` |
| `features.filter_dirty` | `hypothesis` | `none` |
| `features.fresh_filter_dirty` | `hypothesis` | `none` |
| `features.air_quality` | `hypothesis` | `none` |
| `features.pm25` | `hypothesis` | `none` |
| `features.eco_temperature` | `hypothesis` | `none` |

Every writable function of `AC-like-Fresh` except the bits of DP 123
was written by the gateway and checked on the unit (2026-12-19, louver positions 2026-12-23). Eco, light, UV
and gentle wind (bits of DP 123, seen in capture sessions) wait for that
check; gentle wind works in cooling only. The same check was done for
`AC-like-Teta`: power, target temperature, mode, fan speed, swing, louver
positions, eco and quiet. On another unit of the same family, still test each function once and
look at the panel's last change source and the air conditioner itself.

<!-- section: models -->
## Which air conditioners

It should work with air conditioners that can be added to the Tuya (Smart
Life) app and speak the Tuya local protocol, for example these Rotenso
models: Roni, Elis, Teta, Luve, Fresh, Konsi and Kasai Pro Heat+.

Each model may need its own device profile, because the same function can
sit on a different data point. Two models have a working profile, with
their main writes checked on the unit:

- **Fresh** (`AC-like-Fresh`, protocol 3.3): the channels in the table
  above. Eco, light, UV, gentle wind, beep and sleep mode are in the panel
  only (each switch can get a SUPLA channel in S7); "quiet commands" in S7
  send every command without the beep (checked on the unit).
- **Teta** (`AC-like-Teta`, protocol 3.5): the thermostat (on/off, mode,
  target temperature 16–31 °C in 1 °C steps, weekly schedule), the
  thermometer, fan speed and swing sliders, an eco switch and a quiet
  slider. Anti-mould and gentle wind are panel switches (each can get a
  SUPLA channel in S7). Light, beep, Health and self-cleaning are shown in
  the panel only, and so are the readings: energy use, and marked "not confirmed" the
  dirty filter and outdoor temperature. "Quiet commands" work here too
  (checked on the unit).

Any other model starts with the `diagnostic-only` profile; the capture wizard in the panel helps you
describe it (see `docs/user/device-discovery-and-capture.md`).

The brand and model names only say what this project aims to work with. No
rights to them are claimed, and the project is not linked to their owners.
It only builds on what Tuya's local protocol already allows today, and you
use it at your own risk (see the disclaimer below).

<!-- section: limits -->
## Known limitations

- **Dry and fan-only modes.** The `supla-device` library does not support
  them yet. You can set them with the remote control or the panel; while the
  unit runs in one of them, SUPLA shows the thermostat as `OFF`. To switch it
  off from SUPLA, first pick another mode (for example cool), then `OFF`.
- **Eco, light, UV and gentle wind on Fresh** are panel switches (bits of
  DP 123); their writes through the gateway are not checked on a unit yet.
  Gentle wind works in cooling only.
- **Louver positions** (Fresh and Teta) are in the panel only. On Teta the swing
  and the positions share one setting: turning the swing on or off clears
  the chosen positions.
- **Fan slider at 0 %.** Fan speed has no `off` value; moving the slider to
  0 % picks the nearest step, `auto`.
- **How many air conditioners.** One SUPLA device has at most 128 channels.
  With the default `gateway.channels.range_size: 16` that is 8 air
  conditioners; a Fresh unit needs 6 channels, so `range_size: 6` fits 21.
  The range size applies to devices added later, so choose it before the
  first start.
- **I Feel** is not supported: it lives only in the remote control.
- **Delay.** A change usually reaches the air conditioner about 0.9 s after
  your last tap. When the device was just being read, it can take about
  1.15–1.4 s.
- **Energy use** (Teta) leaves out the time while the gateway is stopped.
- Only two models (Fresh and Teta) have a working profile so far. Others
  start with the `diagnostic-only` profile and need a capture session first.
- The image is built for amd64 (x86_64) and arm64 (64-bit ARM, for example a
  Raspberry Pi 4 or 5 with a 64-bit system). arm64 is tested on a GitHub
  server only, not yet on such a board. 32-bit systems are not supported.

<!-- section: disclaimer -->
## Disclaimer

This is an unofficial hobby project. It is not made, endorsed or supported by
SUPLA, Tuya or any air conditioner manufacturer. Brand names appear only to
describe compatibility. It writes settings to your air conditioner over the
local network. Use it at your own risk; the software comes without any
warranty (see `LICENSE`). Never share your local keys, `.env` or backups of
the data folder.

<!-- section: license -->
## License

| Part | License |
|---|---|
| Code of this repository: Python, panel, C++ sources in `supla/` | MIT (`LICENSE`) |
| The `supla-device` library (`third_party/supla-device`) | GPL-2.0-or-later |
| The compiled program `supla-gateway`, also in the image | GPL-3.0-or-later as a whole |

`supla-gateway` is linked with `supla-device`, so the GPL covers the whole
program. It is version 3 because the program also uses OpenSSL 3 (Apache-2.0),
which does not go with version 2. The Python part is a separate program that
talks to it over a local socket, and stays under MIT.

The source of every released image is this repository at the tag `vX.Y.Z`, with
the submodules at the commits pinned there. From 0.1.36 on, the
[release](https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/releases)
also has it as one file, `supla-tuya-gateway-X.Y.Z-source.tar.gz` (the "Source
code" files made by GitHub lack the submodules). Other components:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); license texts: `LICENSES/`.

<!-- section: guides -->
## Guides

User guides (step by step):

- **[Quick start: your air conditioner in SUPLA step by step](docs/user/quickstart.md)**
- [Overview of the user guides](docs/user/index.md)
- [Installation](docs/user/install.md)
- [Device id and local key](docs/user/tuya-keys.md)
- [Finding and describing a device](docs/user/device-discovery-and-capture.md)
- [SUPLA](docs/user/supla.md)
- [Local panel](docs/user/panel.md)
- [Day-to-day operation](docs/user/operations.md)
- [Troubleshooting](docs/user/troubleshooting.md)

For developers:

- [Developer documentation](docs/dev/index.md)
- [Architecture](docs/architecture.md), [bridge protocol](docs/ipc-protocol.md),
  [panel (technical)](docs/panel.md), [decisions (ADR)](docs/adr/index.md)
- Security rules: [SECURITY.md](SECURITY.md); project status:
  [PROJECT_STATUS.md](PROJECT_STATUS.md) (Polish)
