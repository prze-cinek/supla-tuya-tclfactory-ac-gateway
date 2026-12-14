# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The version is
`version` in `pyproject.toml`; `make image` writes it, the full commit and the
commit time into the image labels `org.opencontainers.image.version`,
`.revision` and `.created`. Each entry says whether the data format or the
SUPLA channels change and how to roll back.

## [0.1.0] - unreleased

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
