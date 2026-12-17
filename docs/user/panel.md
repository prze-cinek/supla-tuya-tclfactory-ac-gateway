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
| S2 Control | one tile per air conditioner: name and connection state, the round power button ("on"/"off" under it), room temperature, the mode as a coloured badge and −/+ for the target temperature; a unit that is on is tinted in the colour of its mode, a unit that is off is grey |
| S3 Device | full control: a main card with the room temperature, the mode, the target temperature (−/+ and slider) and the power button; a card "Settings" with the mode, fan speed, swing and other choices the profile allows, the chosen one highlighted; a card "Functions and readings" with switches and the values that are not confirmed (marked); a card "SUPLA schedule" with a read-only preview of the weekly schedule (running or manual mode, the program now, the week) |
| S4 Status | panel security, SUPLA Cloud connection, devices with notes, recent errors |
| S5 Diagnostics | raw data points of one device, live, read only; the "Diagnostic tools" cards open the wizard as discover the functions, verify the reading, verify the writing or energy measurement |
| S6 Diagnostic wizard | the capture wizard, the same as `gateway capture` with its modes; at the end "Compare with the profile" (see `docs/user/device-discovery-and-capture.md`) |
| S7 Devices | list of devices, add a device (address, profile, protocol, `device_id`, `local_key`), remove a device added in the panel |

Bars at the top tell you about a missing password, a lost connection to the
gateway or a warning. The panel has help pages (password, keys, YAML, SUPLA
registration) that work without internet, a Polish/English switch, °C/°F and
light and dark themes (in the header; on a phone under "More").

Good to know:

- The temperature buttons send 600 ms after your last tap, so several taps
  become one command.
- Each device accepts at most 10 commands in 10 seconds and one power change
  every 3 seconds; the panel then shows the confirmed value again.
- Keys typed in S7 are stored encrypted in `data/secrets/`. Set
  `GATEWAY_SECRET_STORE_PASSWORD` (or `_FILE`) in `.env` for stronger
  protection; without it the key file sits next to the store.
- The panel never writes a function the profile does not allow.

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
