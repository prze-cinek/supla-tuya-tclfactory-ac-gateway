# Local panel (user guide)

The local panel is a web page of the gateway for your home network. It runs
inside the same container and starts with it. This is the user guide; the
technical description is `docs/panel.md`. The Polish version is
`docs/user/panel.pl.md` and has the same sections.

<!-- section: password -->
## 1. Set a password first

Without a password the panel runs in "open" mode: anyone who reaches the port
can control your air conditioners. Adding and removing devices, diagnostics
and capture are then refused, and every screen shows a warning bar. To keep
that safe, an open panel listens only on the NAS itself (`127.0.0.1`) unless
you set `GATEWAY_PANEL_BIND`: set a password to use the panel from your
network.

The better way is a password file (a Docker secret), because a password in
`.env` is visible to anyone who may run `docker inspect` on the host:

1. Create the file outside the gateway's `data` folder, for example in
   `../gateway-secrets/panel_password`, with one line: the password (8 or
   more characters; longer is better).
2. Give it to user 10001:

   ```bash
   sudo chown 10001:10001 ../gateway-secrets/panel_password
   sudo chmod 0400 ../gateway-secrets/panel_password
   ```

3. In your `docker-compose.yml`, uncomment the `panel_password` lines (under
   `secrets:` of the service and at the end of the file) and the line
   `GATEWAY_PANEL_PASSWORD_FILE: /run/secrets/panel_password`.
4. `docker compose up -d`.

The simpler way: `GATEWAY_PANEL_PASSWORD=<password>` in `.env`, then
`docker compose up -d`. A password shorter than 8 characters works, but the
panel and `gateway status` warn about it (`password_short`).

A session lasts 2 hours. A new password logs everyone out.

<!-- section: open -->
## 2. Open the panel

In a browser in the same network open:

```text
http://<host>:9040
```

for example `http://192.0.2.20:9040`. When the host has several networks
(LAN, VPN, Docker), set `GATEWAY_PANEL_BIND=<LAN address of the host>` in
`.env`. To switch the panel off, set `GATEWAY_PANEL_ENABLED=false`; the rest
of the gateway keeps running. On Windows with WSL see section 8 of
`docs/user/install.md`.

<!-- section: screens -->
## 3. The screens

| Screen | What you do there |
|---|---|
| S1 Login | type the panel password |
| S2 Control | one tile per air conditioner: name and connection state, the round power button ("on"/"off" under it), room temperature, the mode as a coloured badge and −/+ for the target temperature; a unit that is on is tinted in the colour of its mode, a unit that is off is grey; while the SUPLA schedule runs, a line with its next change ("at 22:00 → Cooling 26.0 °C", the dot in the colour of the program) |
| TV mode | the control tiles, large, for a TV and its remote: power, −/+ and the modes the profile can write, without diagnostics; "TV mode" on S2 or the address `#/tv` (see section 6) |
| S3 Device | a warning "The air conditioner changed its data" when it reports other DPs or another protocol than before (see below); full control: a main card with the room temperature, the mode, the target temperature (−/+ and slider) and the power button; a card "Settings" with the mode, fan speed, swing, the louver positions (panel only, no SUPLA channel) and features with several values to choose from, the chosen one highlighted; a card "Functions" with switches and the read-only states of functions (beep, sleep mode); under it a card "Readings" with read-only numbers and texts (humidity, sensors) in columns (a value is marked "not confirmed" only when the profile has no level 1-3 evidence for it); the same function is in the same card for every air conditioner; a card "Temperature history" (see below); a card "SUPLA schedule" with a read-only preview of the weekly schedule (running or manual mode, the program now, the week) |
| S4 Status | panel security, SUPLA Cloud connection, the gateway version and whether a newer one is out (then also a dot in the menu), devices with notes, recent errors |
| S5 Diagnostics | at the top "New device" (S8); then two sections. "Whole gateway": the support bundle and "Gateway backup" (an encrypted backup of `data/`, see [operations](operations.md)). "Device": the devices as small tiles with their connection state (a device without a profile says so and links to its wizard); the tools for the chosen device: device health (S9) and the capture wizard as discover the functions, verify the reading, verify the writing or energy measurement; its raw data points live, read only |
| S6 Diagnostic wizard | the capture wizard, the same as `gateway capture` with its modes; at the end "Compare with the profile" (see `docs/user/device-discovery-and-capture.md`) |
| S7 Devices | list of devices, add a device (address, profile, protocol, `device_id`, `local_key`), remove a device added in the panel; "New model" opens S8; "Settings" opens a row below the device with its name, picture and SUPLA channels (see below) |
| S9 Device health | connection quality (answer times, errors, reconnections, availability bar), a timed check, a new `local_key` or address for a panel device, the device, the gateway and SUPLA side by side, and the device journal (see below) |
| S8 New device | the guided path for a model without a profile: search the network, add it as an unknown model, compare it with the known profiles, the function checklist, save a profile and switch to it, a report to share (see below) |

Bars at the top tell you about a missing password, a lost connection to the
gateway or a warning. The panel has help pages (password, keys, YAML, SUPLA
registration) that work without internet, a Polish/English switch, °C/°F and
light and dark themes (in the header; on a phone under "More"). The gateway
version (for example `v0.1.20`) is next to its name in the header, under it on
a narrow screen; a password-protected panel shows it after the login.

Good to know:

- The temperature buttons send 600 ms after your last tap, so several taps
  become one command.
- A setting changed while the air conditioner is off is not sent to it. The
  gateway keeps it (also over a restart), the panel shows it with "applied
  after turning on", and it is written about 2 seconds after the unit reports
  it is on, whether you turn it on in the panel, in SUPLA or with the remote.
  "Cancel changes" on the device screen forgets everything that waits. Only
  stopping a fresh air fan that runs while the unit is off works at once.
- Each device accepts at most 10 commands in 10 seconds and one power change
  every 3 seconds; the panel then shows the confirmed value again.
- Keys typed in S7 are stored encrypted in `data/secrets/`. Set
  `GATEWAY_SECRET_STORE_PASSWORD` (or `_FILE`) in `.env` for stronger
  protection; without it the key file sits next to the store.
- The panel never writes a function the profile does not allow.
- **Temperature history** (S3): the room temperature with its min-max range,
  the target (dashed), the time the unit ran (bands in the colour of the
  mode) and, below, the humidity. Ranges 24 h / 7 days / 30 days / 90 days;
  zoom with the mouse wheel, two fingers or +/−, drag to move, Shift and drag
  (or the marking tool) to zoom into a stretch, double click to go back.
  Zoomed in, the chart shows finer data (down to one reading per minute).
  Above the chart: minimum, mean, maximum, running time and how long it last
  took to reach the target. "Download CSV" saves the readings of the visible
  window (local time of the gateway), for a spreadsheet.
- The gateway records one reading per air conditioner per minute while it is
  connected, in `data/history.sqlite3`, for 90 days (about 6-7 MB per unit).
  `GATEWAY_HISTORY_DAYS` (0 switches it off, at most 365) and
  `GATEWAY_HISTORY_MAX_MB` (default 100) in `.env` change it. Removing a
  device removes its history.
- **Name and picture** (S7 "Settings", needs a panel password). *Name*: up
  to 64 characters, shown in the panel at once. For a device added in the
  panel the name is written to `devices.panel.yaml`; `gateway.yaml` is
  read-only in the container, so for its devices the gateway keeps the new
  name in `data/device-settings.json` and "Restore the name from the file"
  brings the name from `gateway.yaml` back. The channel names in SUPLA Cloud
  do not change: rename the channels there. *Picture*: JPG or PNG (up to
  2 MB; larger photos are made smaller in the browser), SVG (up to 1 MB;
  refused with scripts, embedded documents or links to other files) or a
  DXF drawing (up to 5 MB), which the gateway turns into a one-colour SVG
  outline: lines, polylines, circles, arcs, ellipses, splines, blocks and
  plain text; hatches and line types are left out. A DWG file must be saved
  as DXF (text, not binary) first, e.g. in LibreCAD or the free ODA File
  Converter. A second, optional picture is shown while the unit is turned
  off; with only one picture, it is always shown. The picture is shown in S3 as a card left of the main card
  (above it on narrower screens) and in S5 next to "Tools for"; it is kept in `data/device-images/` and removed with the
  device.
- **Changed data of an air conditioner** (S3). From its first ten reads
  the gateway learns, per device, the protocol and every DP id it sends
  (`data/device-dps.json`); later new DPs join that set by themselves. When
  a DP of the set is absent from every read for about an hour of running
  (60 reads; reads of a unit that is off do not count, because after a power
  cut it can leave out the data of its outdoor unit until it is turned on),
  or the protocol differs in three reads in a row, often after a firmware
  update, S3 shows a warning with the missing DPs, the functions that lost
  their DP and the new DPs; the log has
  `device DP set changed`. "Check in the wizard" opens the capture wizard in
  "verify" mode; "Accept the change" (needs a panel password) makes the new
  set the reference. A device that goes back to its old set clears the
  warning by itself.
- **Raw DPS table** (S5): "Meaning in the profile" also names DPs that are no
  functions, for example DP 113 and 114 of family A: the limits of the target
  temperature × 100 (3100 = 31 °C, 1600 = 16 °C). "Unknown" means that nobody
  has found out yet what the DP does.
- **Energy chart** (S3, family A): "Temperature | Energy" in the history card
  switches the chart. Above: the mean power in watts, at least 10 minutes per
  step (the unit counts in steps of 0.01 kWh, so 2 minutes would only show
  multiples of 300 W). Below: the use per hour, or per day in a range longer
  than 60 hours. "Power now" is the mean of the last 2 minutes and
  disappears when the unit has sent nothing for 5 minutes. The CSV then holds
  the energy measurements. The chart starts with the version that has it.
- **Energy use** (S3 "Readings", family A). Today, yesterday and the last 30
  days in kWh. The unit reports its use every 2 minutes in steps of 0.01 kWh
  and the gateway adds it up, so counting begins with the version that has it,
  and what the unit uses while the gateway is stopped or offline is missing.
  Keep `poll_interval_s` below 120. A comparison with an energy meter
  (2026-12-23, one unit) agreed.
- **"Dirty filter" stays after cleaning.** The gateway only reads this
  message and cannot clear it. On a family A unit, cutting its power for a
  moment cleared it (seen once, on one unit).
- **Channels in SUPLA** (S7 "Settings", needs a panel password). One
  checkbox per extra function of the profile (`features.*`, e.g. eco,
  quiet, display light, beep): checked gives it its own SUPLA channel,
  unchecked keeps it in the panel only. The profile's `local_only` is the
  default ("(profile: panel only)" shows when the choice differs); the
  choice is per device, kept in `data/device-settings.json`, and works at
  once without a gateway restart. A new channel makes the SUPLA process
  restart to register it: enable the registration of new devices in SUPLA
  Cloud first (see [SUPLA](supla.md)). A channel turned off stays in SUPLA
  as inactive and comes back on the same number when turned on again.
  Above the list, "Free channel places: 11 of 12"
  counts the places of the device's channel range (`channels.range_size`
  less the four fixed channels). A place given once is kept for good, also
  for a channel turned off or a function gone from the profile. With no
  place left, a function that never had a channel cannot be checked ("(no
  free place)"); the others still turn on and off. A
  function that the profile wants on a channel but that finds no place is
  in "Recent errors" of S1 (`extra_channel_range_full`).
- **Quiet commands** (S7 "Settings", needs a panel password; only for a
  profile with `quiet_command`: `AC-like-Fresh` and `AC-like-Teta`). "Send
  commands without the beep" makes every write of the gateway (panel and
  SUPLA) also turn the beep off, in the same packet (Fresh: a bit of DP 123,
  Teta: DP 16). Off by default; the
  choice is kept in `data/device-settings.json` and the device reconnects
  once. Checked on a Fresh and a Teta unit. API: `POST /api/v1/devices/{id}/quiet-commands`
  with `{"enabled": true}` or `false`.
- **Room thermometer** (S7 "Settings", needs a panel password; off by
  default). The gateway reads a thermometer of another SUPLA device and the
  card "Room thermometer" in S3 shows the reading, the unit's own sensor and
  the target. Heating: on below one threshold, off at the other; cooling is
  the mirror image. Without "Control the air conditioner" you only see what
  the gateway would do. With it the **thermostat** works:
  - it turns the unit on with a target at least 4 °C past the second
    threshold (more when the unit's own sensor comes close to it) and turns
    it off when the room gets there; running and resting last at least 10
    minutes each;
  - changing the power, mode or temperature another way (panel, SUPLA app,
    weekly schedule, countdown, remote) **pauses** it until you press "Resume
    control" on the card or save the form; the other functions do not;
  - without a good reading for 15 minutes (or with the same one for an hour)
    it starts nothing, and a running unit gets the second threshold as its
    target, so it ends the work by itself;
  - unchecking it or removing the thermometer turns a running unit off;
  - SUPLA shows what the unit really does: off while the thermostat waits;
  - when the gateway itself stops, a running unit keeps its last target. Turn
    the unit off before a longer stop of the gateway.

  To set it up, give the
  channel's ID from SUPLA Cloud, the way ("Through the SUPLA server" works
  with every thermometer, "From the home network" needs a device with
  SupLAN) and the thresholds (5-35 °C, at least 0.5 °C apart). Then accept
  the access in SUPLA Cloud. Saving another channel or way connects the
  gateway to SUPLA again (a few seconds offline). Every change of the
  decision goes to the device journal (S9). SupLAN needs protocol 30 and is
  used only while a device has a thermometer; its keys are in
  `data/supla/`. API: `POST /api/v1/devices/{id}/room-sensor` with
  `{"sensor": {"channel_id": 1234, "via": "server", "mode": "heat",
  "start_at": 19, "stop_at": 22, "control": false}}` or `{"sensor": null}`.
- **Pause the connection** (S7 "Settings", needs a panel password). A Tuya
  unit takes one local connection at a time; "Pause for" 15 min, 30 min,
  1 h or 2 h frees it for another program (a test gateway, a capture on
  another computer). The device keeps its configuration and SUPLA channels,
  which are unavailable meanwhile (state "disabled"); "Paused until 14:35"
  shows the end and "Connect now" ends it early. The gateway connects again
  by itself at the end; a gateway restart also ends a pause (it is not
  saved). API: `POST /api/v1/devices/{id}/pause` with `{"minutes": 1-720}`
  or `{"minutes": null}`. `tools/dev-takeover.sh` does it from a computer
  (see `docs/dev/development.md`).
- **New device** (S8, needs a panel password; from S7 "New model" or the
  S5 card "New device"). Six numbered steps, the current one is marked:
  1. *Find and add*: "Search the network" listens 6 s for Tuya devices and
     lists address, protocol and whether the gateway knows it; "Add" opens
     the add form with the address, the protocol and the profile
     `diagnostic-only` filled in (no SUPLA channels yet). "Add by hand"
     works without the search.
  2. *Connection*: connected with the protocol and the number of DPs, or the
     state (key error: wrong `local_key`/`device_id`; no connection: check
     the address and the protocol version).
  3. *Recognition*: the three known profiles that fit the current DPs best
     ("8 of 8 functions fit"), what differs and the DPs outside the profile.
     "Use the profile …" switches the device to it. It is a hint, not
     evidence: check the reading and the writing afterwards.
  4. *Functions*: each function as confirmed, seen, in the profile, likely
     or unknown, with its DP; "Discover the functions" opens the capture
     wizard.
  5. *Profile*: after a discovery session, give the profile a name (no brand
     names) and "Save the profile and switch". The profile goes to
     `data/profiles/<name>.yaml` and works at once, without a new image;
     "Download the proposal" gives the YAML to review first. A function is
     writable only with level 1-3 evidence.
  6. *Share*: "Download the report" saves a JSON file with the protocol
     version, the DPs, the matches, the checklist and the profile proposal,
     without ids, keys or addresses, to attach to a new-model issue.

  Switching is possible only for a device added in the panel that still
  runs `diagnostic-only`; it creates its SUPLA channels in its own channel
  range. A device from `gateway.yaml` changes its profile in the file
  (restart). The search and the wizard never write to the air conditioner.
- **Device health and journal** (S9, needs a panel password; the S5 card
  "Device health and journal" for the chosen device):
  - *Connection*: state, protocol, typical and longest answer time, requests,
    connections and errors since the start, the availability of the last
    1 h to 7 days as a bar (green connected, red no connection or key error,
    yellow connecting). "Check the connection" reads the device and says how
    long it took; a disconnected device is connected again.
    "Change key or address" (a device added in the panel) takes the new
    `local_key` after pairing again in Smart Life, a new IP address or a new
    Tuya id. The channels in SUPLA stay. A disconnected device is tested
    with the new values first and nothing is saved when the test fails.
  - *Device, gateway and SUPLA*: for each function the value the air
    conditioner confirmed, what the gateway wants to set and what was sent
    to SUPLA, and whether the planned SUPLA channels are registered.
  - *Journal*: commands from SUPLA and the panel with the result and the
    time until the device confirmed them, state changes with their source
    (SUPLA, panel, outside the gateway: remote or Smart Life), raw DP
    changes and connection changes. Kept 7 days in `data/history.sqlite3`
    (off with `GATEWAY_HISTORY_DAYS=0`), filter by kind, CSV download.
- **Support bundle** (S5 card): a ZIP with the gateway status, the recent
  errors and, per device, the connection quality, the comparison and the
  journal of 24 hours. Device ids, keys, MAC and IP addresses are removed;
  read it before you share it. The container log is not in it.

<!-- section: https -->
## 4. HTTPS (optional)

1. Put a certificate `panel.crt` and an unencrypted key `panel.key` into
   `config/tls/` in the gateway folder, then
   `sudo chown 10001:10001 config/tls/panel.key && sudo chmod 0400 config/tls/panel.key`.
2. Uncomment `- ./config/tls:/config/tls:ro` in `docker-compose.yml`.
3. In `.env`: `GATEWAY_PANEL_TLS_CERT_FILE=/config/tls/panel.crt` and
   `GATEWAY_PANEL_TLS_KEY_FILE=/config/tls/panel.key`, then
   `docker compose up -d`.

The panel then answers only `https://<host>:9040`. When the files cannot be
used (missing, wrong pair, key with a passphrase), the panel falls back to
plain HTTP and says so: a bar on the panel, `tls_fallback_http` in
`gateway status` and in the log.

<!-- section: proxy -->
## 5. Behind a reverse proxy

If nginx or Caddy gives the panel a name (for example `https://panel.lan`),
add that address to `.env`:

```bash
GATEWAY_PANEL_PUBLIC_ORIGIN=https://panel.lan
```

Set a panel password first: a proxy that forwards to `127.0.0.1:9040`
would otherwise expose the open panel to your network. Without the origin
setting, every change through the proxy is refused (403). The proxy must
pass the headers `Host`, `Origin` and `X-Requested-With` and must not buffer
`/events`. An nginx example is in `docs/panel.md`.

<!-- section: tablet -->
## 6. A tablet on the wall

- Use a fixed host address (DHCP reservation) and bookmark it, or add it to
  the home screen.
- Set a password; the tablet stays logged in for 2 hours per session, then
  asks again.
- After 35 seconds without data the panel shows "No connection to the
  gateway" and reconnects by itself.
- Turn off the tablet's automatic translation of pages; switch the language
  in the panel instead.

**TV mode.** Open the panel address with `#/tv` at the end (for example
`http://192.0.2.20:9040/#/tv`), or press "TV mode" on S2. The screen shows
one large card per air conditioner and is used with the remote alone: the
arrows move the frame to the next button, OK presses it, + and − (or
channel up and down) change the temperature of the air conditioner the
frame is on, Back (Escape or Backspace on a keyboard) returns to S2. There
is no diagnostics there; for that, leave TV mode. With a password, log in
once on the TV; the session lasts 2 hours like on a tablet.

<!-- section: risks -->
## 7. Remaining risks in plain words

- Without a password, anyone in your network (and a malicious web page that
  tricks your browser) can control the air conditioners. Set a password.
- Without HTTPS, the password travels unencrypted in your network.
- There is no lockout after many wrong passwords, only a 1-second delay. Use
  a long password.
- The session cookie belongs to the host address, so other web applications
  on the same host can see it. A separate name through a reverse proxy
  avoids that.
- A password in `.env` is visible in `docker inspect`. Prefer the password
  file.
