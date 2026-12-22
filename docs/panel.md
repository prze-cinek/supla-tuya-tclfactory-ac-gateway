# Local panel

The local panel is a web page of the gateway for the local network: device
tiles, control (power, mode, target temperature), adding and removing
devices, diagnostics and the capture wizard. It runs in the gateway process
(`gateway run`) of the same container, needs no extra service and no build
step, and never reaches the internet through this project. The Polish
version is `docs/panel.pl.md` and has the same sections in the same order.
Every variable named here is also in `.env.example`.

<!-- section: start -->
## Start and address

The panel starts with the gateway and listens on
`GATEWAY_PANEL_BIND:GATEWAY_PANEL_PORT`, by default `0.0.0.0:9040`. Because
the container uses `network_mode: host`, the address is an address of the NAS
itself: open `http://<NAS address>:9040` in a browser in the same network.
Without a password and without `GATEWAY_PANEL_BIND` the panel listens on
`127.0.0.1` only (the log says `panel without password listens on 127.0.0.1
only`), so an unprotected panel is never reachable from the network by
accident. Set a password, or set the bind on purpose, to open it.

| Variable | Default | Meaning |
|---|---|---|
| `GATEWAY_PANEL_ENABLED` | `true` | `false` switches the panel off; the rest of the gateway keeps running |
| `GATEWAY_PANEL_BIND` | `0.0.0.0` (`127.0.0.1` without a password) | Listen address. Recommended: the NAS LAN address, e.g. `192.168.1.10` |
| `GATEWAY_PANEL_PORT` | `9040` | Listen port |

An empty value in `.env` means "not set". The default `0.0.0.0` listens on
every interface of the NAS (LAN, VPN, Docker bridges); set the LAN address
when the NAS has more than one network. Before the first start, check that
the port is free: `ss -ltnp | grep 9040` on the NAS.

The panel never stops the gateway: when it cannot start (port taken, an
address the NAS does not have, a start longer than 10 s), the log shows
`panel start_failed kind=<reason>`, `gateway status` shows
`panel: start_failed kind=<reason>` under `problems`, and the container stays
`healthy`. The health check does not depend on the panel. The start line in
the log is `panel started mode=<open|protected|misconfigured> tls=<on|off> ...`.

<!-- section: password -->
## Password

Without a password the panel runs in mode `open`: anyone who reaches the port
can control the devices; every screen shows a bar about it, and adding
devices, removing devices, diagnostics and capture are refused
(`password_required`). With a password (mode `protected`) every API call
needs a session.

In mode `open` the panel also refuses a public DNS name in the address
(403 `forbidden_origin`), because a foreign page could use such a name to
reach the panel through your browser (DNS rebinding). IP addresses, names
without a dot, `localhost`, `.local`, `.lan`, `.home`, `.internal`,
`.home.arpa` and the hosts of `GATEWAY_PANEL_PUBLIC_ORIGIN` work.

| Variable | Meaning |
|---|---|
| `GATEWAY_PANEL_PASSWORD` | The password in `.env` (never in `docker-compose.yml`) |
| `GATEWAY_PANEL_PASSWORD_FILE` | The path of a file that holds the password, e.g. `/run/secrets/panel_password` (recommended) |

Recommended: `GATEWAY_PANEL_PASSWORD_FILE` with a Docker secret (the
`panel_password` example in `docker-compose.yml`; the file on the host owned
by 10001 with mode 0400). A password in `.env` reaches the container
environment, which `docker inspect` shows to every user who may run Docker
commands on the NAS, and stays in the environment of PID 1 (`tini`). The
gateway removes the password from its own environment at start, so the
SUPLA process and other child processes never get it, and it marks the
process as not dumpable.

- A password shorter than 8 characters works, with the warning
  `password_short` in the log, in `gateway status` and on the panel.
- A password file that cannot be read or is empty gives the mode
  `misconfigured`: the API answers 503 until the file is fixed and the
  container restarted.
- A session lasts 2 hours and is kept in the cookie `gw_session`
  (`HttpOnly`, `SameSite=Strict`). Sessions survive a restart with the same
  password (the key is `/data/panel/jwt.key`, also in `make backup-data`).
  A new password ends every session; so does deleting `jwt.key`.
- A wrong password is answered after 1 second, and at most 2 checks run at
  the same time (more get `429 busy`). There is no lockout after many
  attempts; the log shows a warning with the address and the count.

<!-- section: https -->
## HTTPS and the fallback to HTTP

HTTPS is optional and uses PEM files mounted into the container:

1. Put `panel.crt` and an unencrypted `panel.key` into `./config/tls` next to
   `docker-compose.yml`; the key file owned by 10001 with mode 0400
   (`chown 10001:10001 panel.key && chmod 0400 panel.key`).
2. Uncomment the line `- ./config/tls:/config/tls:ro` in
   `docker-compose.yml`.
3. Set in `.env`: `GATEWAY_PANEL_TLS_CERT_FILE=/config/tls/panel.crt` and
   `GATEWAY_PANEL_TLS_KEY_FILE=/config/tls/panel.key`, then
   `docker compose up -d`.

The panel then answers only HTTPS on the same port; there is no HTTP next to
it. When the files cannot be used, the panel falls back to HTTP and says so
(`panel: tls_fallback_http kind=<reason>` in the log, in `gateway status` and
as a bar on the panel):

| `kind` | Cause |
|---|---|
| `missing_variable` | only one of the two variables is set |
| `unreadable_file` | a file does not exist or cannot be read |
| `mismatched_pair` | key and certificate do not match |
| `encrypted_key` | the key has a passphrase (not supported) |
| `invalid_file` | another TLS error |

A key file readable by group or others still works, with a warning in the
log. `*.key` and `*.pem` are in `.gitignore` and `.dockerignore`, and the
image check rejects any `*.key` file, so keys exist only on the host.

<!-- section: reverse-proxy -->
## Reverse proxy

A reverse proxy of the author (nginx, Caddy) can give the panel a host name
and TLS. The panel accepts a change (`POST`, `DELETE`) only with the header
`X-Requested-With: gateway-panel` and an `Origin` equal to its own address,
so the address the browser uses must be listed:

- `GATEWAY_PANEL_PUBLIC_ORIGIN=https://panel.lan` (several origins comma
  separated). One wrong entry rejects the whole variable
  (`panel: public_origin_invalid` in `gateway status`), and changes through
  the proxy get 403 until it is fixed.
- With an `https://` public origin the session cookie gets `Secure`.
- The proxy must pass `Host`, `Origin` and `X-Requested-With`, must not buffer
  `/events` (the panel sends `X-Accel-Buffering: no` for nginx) and needs a
  read timeout longer than 15 s.

Minimal nginx example:

```nginx
location / {
    proxy_pass http://192.168.1.10:9040;
    proxy_set_header Host $host;
    proxy_http_version 1.1;
    proxy_read_timeout 60s;
}
```

<!-- section: live-updates -->
## Live updates

The page gets device states from the stream `GET /events` (Server-Sent
Events). The first frame is the snapshot of all devices, then one frame per
change. After 15 seconds without a frame the panel sends the comment
`: ping` together with an event `ping` (data `{}`): the browser never shows a
comment to the page, so the page watches the `ping` event and after 35 s of
silence reconnects and shows the bar "No connection to the gateway". At most 16 streams are open at a time;
a stream closes when its session expires or on logout.

<!-- section: limits -->
## Command limits

To protect the air conditioners, the panel accepts at most 10 commands per
device in 10 seconds and at most one power change per device every
3 seconds; more get `429` with `Retry-After`, and the page goes back to the
confirmed value. The temperature buttons send 600 ms after the last tap.
With a free device queue the write starts about 0.9 s after the last tap; when
the device was just read (for example the confirming read of the previous
command), the gateway waits up to `rate_limit.min_interval_ms` (500 ms) more,
so the write can start about 1.15 to 1.4 s after the tap. The panel never
writes a data point without confirmation on a device (`422
unconfirmed_function`).

<!-- section: monitoring -->
## Checking the panel on the NAS

| Question | Command |
|---|---|
| Did the panel start, in which mode | `docker compose logs gateway \| grep 'panel started'` |
| Problems of the panel | `docker exec supla-tuya-gateway gateway status` (`problems`, entries `panel: ...`) |
| Does the port listen | `ss -ltnp \| grep 9040` on the NAS |
| Container state | `docker inspect --format '{{.State.Health.Status}}' supla-tuya-gateway` |
| Memory and CPU | `docker stats --no-stream supla-tuya-gateway` |

When the panel causes trouble, set `GATEWAY_PANEL_ENABLED=false` in `.env`
and run `docker compose up -d`; `/data/panel/` stays and nothing else
changes.

<!-- section: risks -->
## Residual risks

- **DNS rebinding.** Without a password the panel refuses public DNS names it
  does not know (see Password). What remains: a name in a local domain that
  someone inside the network controls. With a password any name is served,
  but such a page has no session: the session cookie belongs to the address
  the author uses, not to the attacker's name.
- **No login lockout.** Login has a fixed 1 s delay after a wrong password and
  at most 2 checks at a time, but no lockout. Use a long password.
- **Cookie on the NAS host.** The cookie belongs to the NAS address, not to
  the port, so other web applications on the same NAS host can see it in the
  browser (cookies do not separate ports). Prefer a separate host name through
  a reverse proxy when the NAS runs other web applications.
- **Password in the container configuration.** `GATEWAY_PANEL_PASSWORD` in
  `.env` is visible through `docker inspect`; use the password file.
- **No HTTPS by default.** Without TLS files the password and the session go
  over the local network in clear text.
- **Mode `open`.** Without a password anyone on the network can control the
  devices.
- **Network search and saved profiles.** With a password, a logged-in user
  can start the UDP search (S8; it only listens, one at a time) and save a
  profile to `data/profiles/`. A saved profile passes the same validation as
  the image profiles, never replaces one (an existing id is refused) and
  follows the write rule (levels 1-3 only).
- **Device pictures.** With a password, a logged-in user can upload a
  picture of a device (S7). The gateway checks a JPG or PNG by its first
  bytes and refuses an SVG with a DOCTYPE, scripts, event attributes,
  embedded documents, animations or links outside the file; a DXF drawing
  is turned into SVG by the gateway's own converter, with limits on the
  size (5 MB), entities, points and nesting. Every picture is served with
  `Content-Security-Policy: sandbox; default-src 'none'` and `nosniff`, and
  the panel shows it only in an `img`, where an SVG runs nothing. The upload
  is read in pieces up to 5 MB within 15 s.
- **New key from the panel, journal and support bundle.** With a password, a
  logged-in user can replace the `local_key`, Tuya id or address of a panel
  device (S9); the key goes only to the encrypted store and is never sent
  back. The journal keeps DP values and commands for 7 days in
  `data/history.sqlite3` (only the panel's device id). The support bundle is
  anonymised (no Tuya ids, keys, MAC or IP addresses) and redacted, but it
  holds device names and states: the user decides whom to send it.
