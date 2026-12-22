# Installation

This guide installs the gateway on a host with Docker: a UGREEN DXP2800 NAS
(x86_64) or a Linux computer. The Polish version is
`docs/user/install.pl.md` and has the same sections.

Follow the steps in order. Two steps must happen **before** the first
`docker compose up`: creating `config/gateway.yaml` (step 4) and preparing
the `data` folder (step 6). If you skip them, Docker creates these paths
itself, owned by root, and the gateway does not start.

<!-- section: requirements -->
## 1. Requirements

On the host that runs the gateway:

- an x86_64 (amd64) or 64-bit ARM (arm64) machine; `uname -m` prints
  `x86_64` or `aarch64`. The arm64 image exists from version 0.1.27;
- Docker Engine with the Compose plugin (`docker compose version` works);
- the host in the same network as the air conditioners (the container uses
  `network_mode: host`);
- SSH access to the host (on UGOS Pro you can enable SSH in the settings).

On the computer where you build the image (can be the same machine, or
Windows with WSL 2):

- `git`, `make`, Docker with `buildx`, and [uv](https://docs.astral.sh/uv/);
- a copy of this repository with its submodules:

```bash
git clone --recurse-submodules <repository address> TCLFactoryACToSupla
cd TCLFactoryACToSupla
```

If you cloned without submodules, run `git submodule update --init --recursive`.

For each air conditioner you also need its IP address, its `device_id` and
its `local_key` (see `docs/user/tuya-keys.md`).

<!-- section: image -->
## 2. Get the image

### 2a. Build on the same machine

In the repository folder:

```bash
make image
```

This builds the image, checks its file list and scans it for secrets. It
tags the image `gateway:dev` and `gateway:<commit sha>`. With
`GATEWAY_IMAGE_TAG=dev` in `.env` (the default) Compose runs `gateway:dev`.

### 2b. Build on your computer and copy it to the NAS

On the computer with the repository:

```bash
make image
make image-export
```

`make image-export` writes `dist/gateway-<sha>.tar.gz` (the `<sha>` is the
short commit id that `make image` printed). Copy that file to the NAS (SMB
share or `scp`), then on the NAS:

```bash
docker load -i gateway-<sha>.tar.gz
```

On the NAS, set `GATEWAY_IMAGE_TAG=<sha>` in `.env` (step 5), so you always
know which version runs. Keep at least the current and the previous
`gateway-<sha>.tar.gz` for a rollback.

### 2c. Download a published version (simplest)

The four newest versions are on GitHub Container Registry (linux/amd64 and
linux/arm64; Docker picks the right one). On the NAS, set in `.env` (step 5)
the version you want, a number from `CHANGELOG.md` instead of `X.Y.Z`:

```bash
GATEWAY_IMAGE=ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:X.Y.Z
```

and `docker compose pull` downloads it before the start. Older versions are
removed after a release; a container that already runs keeps working. To
have an older one, build it from its tag in git (step 2a). Prefer a fixed version over `latest`, so
an update happens only when you change `.env`.

<!-- section: layout -->
## 3. Folder layout

Create one gateway folder on the host, for example
`/volume1/docker/supla-gateway` on the NAS. In the end it holds:

```text
supla-gateway/
├── docker-compose.yml        copied from the repository
├── .env                      your secrets and settings (never share)
├── config/
│   └── gateway.yaml          your gateway and device list
└── data/                     the gateway's own data (owner 10001)
```

```bash
mkdir -p /volume1/docker/supla-gateway/config
cd /volume1/docker/supla-gateway
```

Copy `docker-compose.yml`, `.env.example` and `config/gateway.example.yaml`
from the repository into this folder (keep `gateway.example.yaml` in
`config/`). Run every following command in this folder.

<!-- section: config -->
## 4. Create `config/gateway.yaml`

```bash
cp config/gateway.example.yaml config/gateway.yaml
```

Then edit `config/gateway.yaml`. A full example for one air conditioner:

```yaml
gateway:
  id: home-gateway
  name: Home gateway
  supla_server: ${SUPLA_SERVER}
  channels:
    range_size: 16
  shutdown_grace_s: 10
  timeouts:
    command_confirm_s: 10
devices:
  - id: test-ac-1
    name: Living room AC
    profile: diagnostic-only
    enabled: true
    connection:
      address: 192.0.2.10
      protocol_version: "3.3"
      device_id_env: TEST_AC_1_DEVICE_ID
      local_key_env: TEST_AC_1_LOCAL_KEY
```

What to change and what to keep:

- Indentation is two spaces per level; `devices:` is a list, each device
  starts with `- id:`. Do not use tabs.
- `gateway.name` is the name you type later for `gateway supla-identity
  reset --confirm`.
- `id` of a device: lower-case letters, digits and `-` only. Do not change it
  later: the SUPLA channel numbers are tied to it.
- `name` of a device: free text; SUPLA channel names start with it.
- `profile`: start with `diagnostic-only` for a model that has no profile yet
  (no SUPLA channels, only diagnostics). Air conditioners of family B use
  `AC-like-Fresh` (see `docs/user/supla.md`).
- `address`: the IPv4 address of the air conditioner. Give it a fixed address
  in your router (DHCP reservation).
- `protocol_version`: keep the quotes (`"3.3"`), otherwise YAML reads a
  number. Allowed: `auto`, `"3.1"`, `"3.3"`, `"3.4"`, `"3.5"`.
- `device_id_env` and `local_key_env` are **names** of variables in `.env`,
  never the values themselves.
- `supla_server: ${SUPLA_SERVER}` takes the server from `.env`; leave it so.
- `channels.range_size`: SUPLA channels reserved per air conditioner. One
  SUPLA device has at most 128 channels, so 16 gives room for 8 air
  conditioners. A Fresh unit uses 6; with `range_size: 6` up to 21 fit,
  but then no extra function can get a channel later (each takes a place
  of the range for good; S7 shows how many are free). It applies only to
  devices added later, so set it before the first start.

More devices: repeat the block from `- id:` with other names and variables.

<!-- section: env -->
## 5. Create `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Edit `.env` and set at least:

```bash
# real Tuya LAN transport (the default in .env.example)
GATEWAY_TRANSPORT=tinytuya
# the variables your gateway.yaml names
TEST_AC_1_DEVICE_ID=<device_id>
TEST_AC_1_LOCAL_KEY=<local_key>
# leave empty until docs/user/supla.md
SUPLA_EMAIL=
SUPLA_SERVER=
# the image to run: dev after 2a, the <sha> after 2b
GATEWAY_IMAGE_TAG=dev
TZ=Europe/Warsaw
```

Required to use the panel from your network: a panel password of 8 or more
characters (see `docs/user/panel.md`, section 1). Without it the panel
listens only on the NAS itself. `.env` holds secrets: never commit it, never send it,
never paste it into a chat or an issue.

<!-- section: data -->
## 6. Prepare the `data` folder (before the first start)

The container runs as user and group 10001. The `data` folder must belong to
that user. Do this **before** the first `docker compose up`:

```bash
mkdir -p data
sudo chown -R 10001:10001 data
sudo chmod 0700 data
```

If you start without this step, Docker creates `data` as root, the gateway
cannot write to it and the container stops with exit code 78 (the log says
`on the host run: chown -R 10001:10001 <data directory>`). Run the three
commands above, then start again.

Also check that `config/gateway.yaml` is a **file** before the first start
(`ls -l config/gateway.yaml`). When it is missing, Docker creates a folder
with that name and the gateway cannot read its configuration.

<!-- section: start -->
## 7. Start and check

```bash
docker compose up -d
docker compose ps
```

After 5–10 seconds (at most about 60 s) `docker compose ps` shows the
container `supla-tuya-gateway` as `healthy`. Then:

```bash
docker exec supla-tuya-gateway gateway status --lang pl
docker compose logs --tail 50
```

`gateway status` shows the SUPLA process, the SUPLA registration and each
device (`online`, `connecting`, `offline`, `auth_error`, `config_error`).
Without `SUPLA_EMAIL` and `SUPLA_SERVER` the SUPLA registration is not
configured; that is fine for now.

The container starts again by itself after a crash or a host restart
(`restart: unless-stopped`); after `docker compose stop` it stays stopped.
Which version runs:

```bash
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.version"}} {{index .Config.Labels "org.opencontainers.image.revision"}}' gateway:dev
```

Next: `docs/user/device-discovery-and-capture.md` for a new model, or
`docs/user/supla.md` when your air conditioner already has a profile.

<!-- section: wsl -->
## 8. Note for Windows with WSL 2

The gateway runs in Docker Engine inside WSL 2 the same way as on Linux, and
the panel opens on the Windows computer at `http://localhost:9040`. Another
device in the network (for example a tablet) cannot reach WSL in the default
NAT mode. Two ways (general Windows settings, not tested in this project):

- **Mirrored networking.** In `%UserProfile%\.wslconfig` put:

  ```ini
  [wsl2]
  networkingMode=mirrored
  ```

  then run `wsl --shutdown` and start WSL again. Allow port 9040 in the
  Windows firewall.
- **Port proxy.** In PowerShell as administrator (the WSL address comes from
  `wsl hostname -I` and can change after a restart of WSL):

  ```powershell
  netsh interface portproxy add v4tov4 listenaddress=<Windows LAN address> listenport=9040 connectaddress=<WSL address> connectport=9040
  New-NetFirewallRule -DisplayName "gateway panel" -Direction Inbound -Protocol TCP -LocalPort 9040 -Action Allow
  ```

For a permanent installation a NAS or a Linux machine is the better host.
