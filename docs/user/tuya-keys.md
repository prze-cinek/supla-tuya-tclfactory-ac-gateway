# Device id and local key

Every air conditioner needs two values for the local Tuya protocol: its
`device_id` and its `local_key`. The gateway uses them only in your network;
they never leave your host. The Polish version is
`docs/user/tuya-keys.pl.md` and has the same sections.

<!-- section: what -->
## What the two values are

- `device_id`: the id of the device in the Tuya system (about 20 letters and
  digits).
- `local_key`: the key that encrypts the local connection (16 characters).
  Whoever has it can control the air conditioner in your network.

The air conditioner must be paired with the Tuya Smart or Smart Life app
first. The values are then read once from the Tuya developer platform.

<!-- section: get -->
## How to get them

The common way uses a free account on the Tuya developer platform and the
`tinytuya` wizard. The screens of the Tuya platform change from time to time;
the `tinytuya` project describes the current steps in its README
(<https://github.com/jasonacox/tinytuya>, section "Setup Wizard").

1. Pair the air conditioner with the Smart Life (or Tuya Smart) app and
   check that it works there.
2. Create an account at <https://platform.tuya.com>, create a cloud project
   for "Smart Home" in your region (Central Europe for Poland), and link your
   Smart Life app account to the project (Devices, "Link App Account", scan
   the QR code with the app).
3. Note the project's Access ID and Access Secret. They are secrets too.
4. Run the wizard in a private folder **outside** this repository, because it
   writes files with the keys (`devices.json`, `tinytuya.json`,
   `tuya-raw.json`):

   ```bash
   python3 -m venv ~/tuya-tools
   ~/tuya-tools/bin/pip install tinytuya
   mkdir -p ~/tuya-private && chmod 700 ~/tuya-private && cd ~/tuya-private
   ~/tuya-tools/bin/python -m tinytuya wizard
   ```

5. The wizard asks for the Access ID, the Access Secret and the region, then
   lists every device with its `id` and `key`. `id` is the `device_id`,
   `key` is the `local_key`.

Keep `~/tuya-private` private. Delete the wizard files when you no longer
need them. Do not put them into the repository, the `data` folder or a
backup you share.

<!-- section: env -->
## Put them into `.env`

`config/gateway.yaml` only names the variables; the values go into `.env` in
the gateway folder:

```yaml
    connection:
      address: 192.0.2.10
      protocol_version: "3.3"
      device_id_env: TEST_AC_1_DEVICE_ID
      local_key_env: TEST_AC_1_LOCAL_KEY
```

```bash
TEST_AC_1_DEVICE_ID=<device_id>
TEST_AC_1_LOCAL_KEY=<local_key>
```

- Variable names: capital letters, digits and `_`, one pair per air
  conditioner.
- Instead of a value, `<NAME>_FILE=<path>` can name a file that holds it, or
  a Docker secret `/run/secrets/<name in lower case>` can hold it (example in
  `docker-compose.yml`; the file must belong to 10001 with mode 0400).
- After a change in `.env` run `docker compose up -d`; Compose recreates the
  container with the new values.
- A device you add in the panel (screen "Air conditioners") keeps its keys in the
  encrypted store in `data/secrets/` instead (see `docs/user/panel.md`).

The rules:

- never commit `.env`, never paste a key into a chat, an issue or a log;
- the gateway never writes the key to its logs or diagnostic files;
- when you share a diagnostic file, share only the anonymised files the
  gateway writes (see `docs/user/device-discovery-and-capture.md`).

<!-- section: ip -->
## Fixed IP address (DHCP reservation)

The gateway connects to the address in `config/gateway.yaml`. If the router
gives the air conditioner a new address, the device goes `offline`. In your
router, reserve the current address for the air conditioner (DHCP
reservation, often under "LAN", "DHCP" or "Address reservation"). To find the
current address, use `gateway discover` (see
`docs/user/device-discovery-and-capture.md`) or the device list of your
router.

<!-- section: repair -->
## When the key changes

The `local_key` changes when the air conditioner is removed from the app and
paired again, or reset to factory settings. The gateway then shows the
device as `auth_error` (or `offline`). Run the wizard again, put the new key
into `.env` and run `docker compose up -d`. The `device_id` usually stays
the same, but check it too.
