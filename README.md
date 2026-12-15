# SUPLA gateway for Tuya air conditioners

A small Docker gateway that connects air conditioners speaking the Tuya
local (LAN) protocol to [SUPLA](https://www.supla.org/). It talks to the air
conditioners only in your home network, shows each one in the SUPLA app as a
thermostat with extra channels, and has its own local web panel. The Polish
version of this file is [README.pl.md](README.pl.md).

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
  profile in `profiles/`. A function is controllable only when its meaning
  was confirmed on a real device.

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
| Humidity | room humidity as the unit reports it (read only) |

The local panel (`http://<host>:9040`) shows a tile per air conditioner,
lets you control it, add or remove devices, look at raw data and run the
capture wizard that helps describe a new model.

<!-- section: models -->
## Which air conditioners

It should work with air conditioners that can be added to the Tuya (Smart
Life) app and speak the Tuya local protocol, for example these Rotenso
models: Roni, Elis, Teta, Luve, Fresh, Konsi and Kasai Pro Heat+.

Each model may need its own device profile, because the same function can
sit on a different data point. Today only **Fresh** has a working profile
(`AC-like-Fresh`); Teta has a read-only draft. Any other model starts with
the `diagnostic-only` profile; the capture wizard in the panel helps you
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
- **Eco** is `UNVERIFIED`: its data point is not understood yet, so the
  gateway does not offer it.
- **I Feel** is not supported: it lives only in the remote control.
- **Delay.** A change usually reaches the air conditioner about 0.9 s after
  your last tap. When the device was just being read, it can take about
  1.15–1.4 s.
- Only one air conditioner family has a working profile so far. Others start
  with the `diagnostic-only` profile and need a capture session first.
- The image is built for amd64 (x86_64) only.

<!-- section: disclaimer -->
## Disclaimer

This is an unofficial hobby project. It is not made, endorsed or supported by
SUPLA, Tuya or any air conditioner manufacturer. Brand names appear only to
describe compatibility. It writes settings to your air conditioner over the
local network. Use it at your own risk; the software comes without any
warranty (see `LICENSE`). Never share your local keys, `.env` or backups of
the data folder.

<!-- section: guides -->
## Guides

User guides (step by step):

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
