# Quick start: your air conditioner in SUPLA

This guide takes you step by step from nothing to your air conditioner in
the SUPLA app. It is for a SUPLA user who is not a programmer. You can copy
and paste every command as it is; the places to change are marked
`<in angle brackets>`. The Polish version is `docs/user/quickstart.pl.md`.

Plan about 1-2 hours. The longest part is the one-time Tuya developer
account (part B).

> **This is a hobby, experimental project.** The gateway is not a product of
> SUPLA or of the air conditioner maker. Control from SUPLA works only for
> functions that were checked on a real unit; a new model is first only
> read, and control comes after the checks.

<!-- section: steps -->
## Steps

- A. Does your air conditioner fit (5 minutes)
- B. Tuya developer account and the keys of the air conditioner
- C. The computer that runs the gateway
- D. Download the files and set them up
- E. First start
- F. Add the air conditioner in the panel
- G. Connect to SUPLA
- H. When something does not work
- I. Security: what never to share

---

<!-- section: fit -->
## A. Does your air conditioner fit

The gateway talks to the air conditioner **locally, in your home network**,
over the Tuya protocol. So it works only with air conditioners that have a
Tuya-based Wi-Fi module.

**Very important: the air conditioner must be added in the Smart Life or
Tuya Smart app**, not only in the maker's own branded app. Many makers have
their own apps built on Tuya (another name and logo, Tuya inside). The keys
the gateway needs can be read only for devices of **Smart Life** or **Tuya
Smart** accounts; an account of a maker's app cannot be linked to the Tuya
developer platform.

Check, in this order:

1. Install the **Smart Life** app on your phone (or **Tuya Smart**; both
   work the same, pick one and keep using it).
2. If the air conditioner is now in the maker's app, **remove it from that
   app** (an option like "Remove device"). The Wi-Fi module can belong to
   one account at a time.
3. In Smart Life add the air conditioner: "+" at the top right, "Add
   device", the air conditioner category, then follow the steps (usually a
   few presses on the remote or the unit until the Wi-Fi light blinks). The
   phone must be on a 2.4 GHz Wi-Fi network.
4. Check that Smart Life can switch the air conditioner on and off and
   change the temperature.

If Smart Life **cannot** add the air conditioner, it most likely has no
Tuya module, and the gateway will not work with it.

Keep in mind:

- the region of the Smart Life account: for Poland and most of Europe it is
  Europe (data center "Central Europe"). The developer project must use the
  same region;
- do not remove and pair the air conditioner again after part B: each
  pairing changes the local key, and you would need to read it again.

---

<!-- section: tuya -->
## B. Tuya developer account and the keys of the air conditioner

The gateway needs two values for each air conditioner:

| Value | Looks like | Used for |
|---|---|---|
| **Device ID** (`device_id`) | about 20-22 letters and digits | the id of the device in Tuya |
| **Local key** (`local_key`) | 16 characters | the key of the connection in your network |

You read them **once**, from a free Tuya developer account. After that the
gateway does not use the Tuya cloud at all.

> The Tuya site changes its look and button names now and then. If
> something looks different, look for an option with a similar name; the
> README of the tinytuya project (<https://github.com/jasonacox/tinytuya>,
> section "Setup Wizard") is kept up to date too.

### B1. Create the account

1. Go to <https://platform.tuya.com> and click **Sign Up**.
2. Enter an e-mail and a password and confirm the code from the e-mail. An
   individual (private) account is enough.
3. Log in.

### B2. Create a cloud project

1. In the menu choose **Cloud**, then **Development** (or "Project
   Management"), and click **Create Cloud Project**.
2. Fill in:
   - **Project Name**: any, e.g. `home-ac`;
   - **Industry**: `Smart Home`;
   - **Development Method**: `Smart Home`;
   - **Data Center**: **Central Europe Data Center** for a European
     account (it must be the region of your Smart Life account).
3. Click **Create**. On the next screen (API services) keep the default
   services (among them "IoT Core" and "Authorization Token Management") and
   click **Authorize**.

The "IoT Core" service runs on a free trial that can be extended. The
gateway needs it only while you read the keys.

### B3. Link the project with the Smart Life app

1. Open the project and go to the **Devices** tab.
2. Choose **Link App Account** (or "Link Tuya App Account"), then **Add App
   Account**. A QR code appears.
3. On the phone in Smart Life: tab **Me**, the scanner icon at the top
   right, scan the QR code and confirm.
4. Keep the default link mode (e.g. "Automatic") and confirm.
5. Your air conditioner should appear in the device list of the project.
   If the list is empty: check that the region in B2 is the region of your
   Smart Life account, and that you scanned with **Smart Life** (not the
   maker's app).

### B4. Read the Device ID and the Local key

The **Device ID** is in the device list of the project (column "Device
ID"). Copy it into a text file.

Read the **Local key** in the browser:

1. In the **Cloud** menu choose **API Explorer**.
2. On the left find the group **Device Management** and an entry like
   **Query Device Details** ("Get device information").
3. Paste your Device ID into the `device_id` field and click **Submit
   Request**.
4. In the answer find the field **`local_key`** and copy its value
   (16 characters).

A second way (for people with Python): the tinytuya wizard in a private
folder, described in `docs/user/tuya-keys.md`.

> Keep the file with the keys private. Whoever knows the `local_key` can
> control the air conditioner in your network.

### B5. The IP address of the air conditioner, kept fixed

The gateway connects to the air conditioner by its IP address in your home
network.

1. Find the address: in the router (list "Devices" or "DHCP clients"), in
   Smart Life (the device, the pencil or "…" icon, "Device information",
   field "IP") or later in the gateway panel ("Search the network", part
   F).
2. **Set a DHCP reservation in the router** for this address (menu "DHCP",
   "LAN" or "Address reservation"), so the air conditioner always gets the
   same address. Without it the gateway may lose it after a router restart.

---

<!-- section: host -->
## C. The computer that runs the gateway

The gateway runs in a Docker container, all the time, on a computer in your
home network. You need:

- a **NAS with Docker** (e.g. UGREEN, Synology, QNAP with an Intel, AMD
  or 64-bit ARM processor) or a **computer / mini PC with Linux** (e.g. Ubuntu);
- an **x86_64 (Intel or AMD)** or **64-bit ARM** processor, for example a
  Raspberry Pi 4 or 5 with a **64-bit** system (`uname -m` prints `x86_64`
  or `aarch64`). ARM works from the first version after 0.1.26;
- the computer in the **same network** as the air conditioner (the same
  home network, not a guest network);
- about 300 MB for the image and some tens of MB for the data.

Windows is fine for a try (through WSL 2, see `docs/user/install.md`,
section 8); for daily use a NAS or Linux is better.

### C1. Docker

Check that Docker is installed. On a NAS turn on the Docker app
("Container Manager" / "Docker") in the app center. For Ubuntu see
<https://docs.docker.com/engine/install/ubuntu/>.

### C2. Terminal (SSH)

You type every command in a terminal of that computer:

- on a NAS turn on SSH in the settings (e.g. "Terminal & SNMP" or "SSH"),
  then connect from your computer: on Windows open PowerShell and type
  `ssh <user>@<NAS address>`;
- on Linux open the "Terminal" app.

Check Docker:

```bash
docker compose version
```

It should print a version (e.g. `Docker Compose version v2.x`). If you see
"permission denied", put `sudo` before the `docker` commands (e.g.
`sudo docker compose version`).

---

<!-- section: files -->
## D. Download the files and set them up

### D1. The gateway folder

Create a folder for the gateway and go into it. On a NAS pick a share, e.g.
`/volume1/docker`:

```bash
mkdir -p /volume1/docker/supla-gateway/config
cd /volume1/docker/supla-gateway
```

On a plain Linux computer it may be e.g. `~/supla-gateway`
(`mkdir -p ~/supla-gateway/config && cd ~/supla-gateway`). **Run every
following command in this folder.**

### D2. Download the files from GitHub

Look up the newest version at
<https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/releases>
or in `CHANGELOG.md` (the examples use `0.1.26`). Then:

```bash
V=0.1.26
BASE=https://raw.githubusercontent.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/v$V
curl -fsSLo docker-compose.yml "$BASE/docker-compose.yml"
curl -fsSLo .env "$BASE/.env.example"
chmod 600 .env
```

### D3. The file `config/gateway.yaml`

Create the gateway configuration. You add the air conditioners later in the
panel, so the device list is empty for now. Copy the whole command (from
`cat` to `EOF`):

```bash
cat > config/gateway.yaml <<'EOF'
gateway:
  id: home-gateway
  name: Air conditioner gateway
  supla_server: ${SUPLA_SERVER}
  channels:
    range_size: 16
  shutdown_grace_s: 10
  timeouts:
    command_confirm_s: 10
devices: []
EOF
```

Check that it is a **file** (not a folder):

```bash
ls -l config/gateway.yaml
```

The line should start with `-rw`.

### D4. Settings in `.env`

Open `.env` in an editor:

```bash
nano .env
```

(Arrows move the cursor; save: `Ctrl+O`, Enter; quit: `Ctrl+X`.)

Change these lines (leave the others as they are):

```bash
# the gateway image from GitHub (the same version as in D2)
GATEWAY_IMAGE=ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:0.1.26
# the panel password: at least 8 characters, make up your own
GATEWAY_PANEL_PASSWORD=<panel password>
# the password of the key store: at least 8 characters, not the panel one
GATEWAY_SECRET_STORE_PASSWORD=<store password>
# time zone
TZ=Europe/Warsaw
# the SUPLA account comes in part G; leave it empty now
SUPLA_EMAIL=
SUPLA_SERVER=
```

- The panel password makes the panel reachable from other computers and
  allows adding devices.
- The store password encrypts the keys of the air conditioners that the
  panel saves. **Keep both passwords** in a password manager; without the
  store password you would need to type the keys again.
- Keep the line `GATEWAY_TRANSPORT=tinytuya` as it is.

### D5. The `data` folder (before the first start)

The gateway runs as user number 10001 and must be able to write to `data`.
Run this **before** the first start:

```bash
mkdir -p data
sudo chown -R 10001:10001 data
sudo chmod 0700 data
```

(`sudo` asks for the password of your user on this computer.)

---

<!-- section: start -->
## E. First start

```bash
docker compose pull
docker compose up -d
```

The first command downloads the image (about 250 MB). After 10-60 seconds
check:

```bash
docker compose ps
```

The state column should say `healthy`. State and log:

```bash
docker exec supla-tuya-gateway gateway status
docker compose logs --tail 50
```

At this point no SUPLA registration (the log says
`supla cloud not configured`) is fine.

Now open the panel in a browser on a computer or phone in the same network:

```text
http://<address of the gateway computer>:9040
```

Log in with the panel password from D4. The header has the PL/EN switch,
°C/°F and the theme (on a phone under "More").

---

<!-- section: panel -->
## F. Add the air conditioner in the panel

The panel takes a new air conditioner through the **"New device"** wizard.
The wizard writes nothing to the air conditioner: it only reads.

1. In the panel open **Devices** and click **New model** (or
   **Diagnostics**, card **New device**).
2. **Step 1 "Find and add"**: click **Search the network (6 s)**. A list of
   addresses with the protocol version appears. At the address of your air
   conditioner (from B5) click **Add**. If the list is empty, click **Add by
   hand** and type the address yourself.
3. In the add window:
   - **Id**: a short technical name of lower-case letters, digits and
     hyphens, e.g. `living-room`. Do not change it later (the SUPLA channel
     numbers depend on it);
   - **Name**: the name shown in the panel and in SUPLA, e.g. `Living room
     AC`;
   - **IP address** and **Protocol version**: filled in from the search (or
     type the address and keep "automatic");
   - **Profile**: keep **diagnostic-only** (the device is first only read,
     without SUPLA channels);
   - **Next**, then paste the **Device ID** and the **Local key** from B4;
   - **Next**, click **Test the connection**. It should say "Connected,
     version 3.x. Read N DPs". Then **Save**.
4. The panel opens the device in the wizard. **Step 2 "Connection"** has a
   green "Connected".
5. **Step 3 "Recognition"** compares the data of the air conditioner with
   the known profiles:
   - if a profile fits completely (e.g. "8 of 8 functions fit (100%)"), your
     model is most likely the same as a checked one. Do **not switch yet**:
     first connect the gateway to SUPLA (part G);
   - if nothing fits well, go on with step 4.
6. **Step 4 "Functions"** (when no profile fits): click **Discover the
   functions**. The wizard asks you to change each setting in turn (with
   the remote or Smart Life) and records what changed. It takes about 20-40
   minutes. At the end go back to **New device**.
7. **Step 5 "Profile"**: type a profile name (letters, digits and hyphens,
   no brand names, e.g. `ac-like-living`) and click **Save the profile and
   switch** only after part G.
8. **Step 6 "Share"**: **Download the report** saves a file without keys,
   ids and addresses. If your model is new, attach it to an issue on GitHub
   (<https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/issues>);
   you help add a profile for others.

---

<!-- section: supla -->
## G. Connect to SUPLA

### G1. SUPLA account and server

1. Log in at <https://cloud.supla.org>.
2. Note the server of your account, in the form `svrNN.supla.org` (SUPLA
   Cloud shows it, e.g. in the page address or in the account details).
3. **Turn on the registration of new devices** (the switch on the "My
   devices" page). It turns itself off after some time, so turn it on just
   before the next step.

### G2. SUPLA data in `.env`

```bash
nano .env
```

```bash
SUPLA_EMAIL=<e-mail of the SUPLA account>
SUPLA_SERVER=<svrNN.supla.org>
```

Save and start the gateway with the new settings:

```bash
docker compose up -d
docker exec supla-tuya-gateway gateway status
```

After some seconds the status shows the SUPLA registration as registered,
and the SUPLA app shows a new device **"SUPLA Tuya AC gateway"**. That is
the gateway; the air conditioners will be its sub-devices.

### G3. Switch the air conditioner to a profile

1. Turn on the registration of new devices in SUPLA Cloud again (G1, point
   3).
2. In the panel open **New device** for your air conditioner (list "Being
   recognised").
3. Click **Use the profile …** at the fitting profile (step 3) or **Save the
   profile and switch** (step 5), and confirm **Switch**.
4. The SUPLA app shows the channels of the air conditioner under the
   gateway: thermostat, thermometer, fan and others, depending on the
   profile. If they do not appear within a minute, restart the gateway:
   `docker compose restart`.

What the channels mean, the schedule and the modes: `docs/user/supla.md`.

**Check the control.** Functions not confirmed by a write for your model
are read only. On the wizard page in the panel click **Check the
writing**: the wizard sends each command in turn and asks whether the air
conditioner did it.

---

<!-- section: problems -->
## H. When something does not work

| Symptom | What to do |
|---|---|
| `docker compose ps` does not show `healthy`, the container restarts | `docker compose logs --tail 50`. Code 78 and the word `chown`: repeat D5 and `docker compose up -d`. A `gateway.yaml` error: compare the file with D3 (indentation is spaces) |
| The panel does not open | Check the address and port `9040`, that the computer is in the same network and that `.env` has `GATEWAY_PANEL_PASSWORD` (without a password the panel works only on the gateway computer itself) |
| "Search the network" finds nothing | The air conditioner must be powered and in the same network (not a guest network). The firewall of the computer must let UDP 6666, 6667 and 7000 through. Add the device by hand with the address from the router |
| Connection test: "Wrong local key" | The key changed after a new pairing or has a typo. Read it again (B4). For a device that already works: Diagnostics → **Device health and journal** → **Change key or address** (the SUPLA channels stay) |
| Connection test: "No answer at …" | Wrong IP address, or the air conditioner got another address. Check the address in the router and set the DHCP reservation (B5) |
| "The protocol version could not be found" | Go back to step 1 of the add window and choose the version yourself: `3.3`, then `3.4`, then `3.5` |
| The device works on and off while Smart Life is open | Close Smart Life on the phones at home; the app may hold the local connection |
| The air conditioner is not in the device list of the Tuya project (B3) | The project has another region than the Smart Life account, or the air conditioner is in the maker's app (part A) |
| A command from SUPLA "jumps back" or the air conditioner sometimes does not react | Diagnostics → **Device health and journal**: the journal shows each command with its result and confirmation time, the availability bar shows breaks in the connection. Attach the **Support bundle** to a problem report |
| The gateway does not appear in SUPLA | Turn on the registration of new devices in SUPLA Cloud and run `docker compose restart`; check `SUPLA_EMAIL` and `SUPLA_SERVER` |

More cases: `docs/user/troubleshooting.md`.

---

<!-- section: security -->
## I. Security: what never to share

- **Never** send anyone (chat, forum, GitHub issue, screenshot): the `.env`
  file, the `local_key`, the Device ID, the panel and store passwords, the
  Access ID and Access Secret of the Tuya project.
- You may share the report from the panel (step 6) and the diagnostic files
  the gateway writes: they are anonymised.
- The panel with a password is meant for the home network. Do not open port
  `9040` to the internet.
- Backup: the gateway folder with `.env`, `config/` and `data/` (see
  `docs/user/operations.md`). Keep the backup private: it holds the keys.

<!-- section: next -->
## What next

- [Local panel](panel.md): every screen, temperature history, schedule.
- [Daily operation](operations.md): updating to a new version (change the
  number in `GATEWAY_IMAGE`, then `docker compose pull && docker compose
  up -d`), logs, backups.
- [Full installation](install.md) and [Tuya keys](tuya-keys.md): more
  details and other ways.
