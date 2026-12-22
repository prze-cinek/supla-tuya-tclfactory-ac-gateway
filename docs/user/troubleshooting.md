# Troubleshooting

Find your symptom, check the cause, apply the fix. Run the commands in the
gateway folder on the host. The Polish version is
`docs/user/troubleshooting.pl.md` and has the same sections.

<!-- section: first -->
## First look

```bash
docker compose ps
docker compose logs --tail 100
docker exec supla-tuya-gateway gateway status --lang pl
```

The log line with `ERROR` or `WARNING` and the `problems` list of
`gateway status` usually name the cause.

<!-- section: container -->
## Container and start

| Symptom | Cause | Fix |
|---|---|---|
| The container stops with exit code 78; the log says `data directory /data is not writable` and `chown -R 10001:10001` | The `data` folder belongs to root (Docker created it, or it was copied) | `docker compose down`, then `sudo chown -R 10001:10001 data && sudo chmod 0700 data`, then `docker compose up -d` |
| Exit code 78 with a message about `gateway.yaml` | The configuration has an error that stops the gateway; the message names the field and the expected format | Fix `config/gateway.yaml` (indentation, quotes, field names; compare with `docs/user/install.md`), then `docker compose up -d` |
| The container is not running; `ls -l config/gateway.yaml` shows a folder (`d` at the start) | `docker compose up` ran before the file existed, so Docker created a folder | `docker compose down`, `sudo rmdir config/gateway.yaml`, `cp config/gateway.example.yaml config/gateway.yaml`, edit it, `docker compose up -d` |
| The container does not start again after a host restart | Compose has no restart policy | `docker compose up -d` |
| The container is `unhealthy`; `gateway status` shows `supla_process: blocked` | A file in `data/supla/` is damaged, `identity` is missing after the gateway was registered, or an identity reset was interrupted; the log line names the file | Follow the hint in `gateway status`; usually restore that file or the whole backup (`docs/user/operations.md`), then `docker compose restart` |

<!-- section: devices -->
## Air conditioner

| Symptom | Cause | Fix |
|---|---|---|
| Device `auth_error` | Wrong `local_key` (the unit was paired again), wrong `device_id`, or wrong `protocol_version` | Get the key again (`docs/user/tuya-keys.md`), check the two variables in `.env` and the version from `gateway discover`, then `docker compose up -d` |
| Device `offline` or `connecting` for a long time | The unit's IP address changed, the unit has no power or Wi-Fi, or another client holds the local connection | Check the address with `gateway discover`, set a DHCP reservation, fix `connection.address`, `docker compose restart` |
| `auth_error` or `offline` while the Smart Life app is open on the same network | The app may hold the unit's local connection (`HYPOTHESIS`) | Close the app on phones in the home network, then `gateway reset-device --device <id>` |
| Device `config_error` | Missing variable in `.env`, unknown profile name, or an invalid entry; the message names the variable or field | Fix `.env` or `config/gateway.yaml`, then `docker compose up -d` |
| A change in SUPLA or the panel goes back after a few seconds | The unit did not confirm it (unit off, value not allowed, function not writable in the profile) | Turn the unit on; check `gateway status`; only functions with evidence in the profile can be written |

<!-- section: capture -->
## Diagnostics and capture

| Symptom | Cause | Fix |
|---|---|---|
| A capture step ends as `not_visible_locally` | The unit was off; you changed the setting before the prompt appeared; the asked value was already set (the unit was not in the base state); or the setting is not visible over the local protocol | Set the base state the wizard lists at the start, keep the unit on, wait for the prompt, make one change, repeat the function (`--steps <name>`) |
| Almost every DP is on the "background" list | An older image without merging of partial readings: on protocol 3.3 a reading sometimes has only some DPs | Update to a current image (`docs/user/operations.md`) and run the capture again |
| `gateway capture` asks nothing or ends at once | `docker exec` without `-it` | `docker exec -it supla-tuya-gateway gateway capture --device <id>` |
| Verify: `verify needs a profile` / panel "This device has no usable profile" | The device uses `diagnostic-only` or a profile that was rejected | Use `--mode discover` first, build a profile, add it to the image, then verify |
| Verify the writing: a step shows `gateway command: rejected` | The function has no write evidence in the profile (`unconfirmed_function`) or the value is out of range; nothing was sent | Expected for read-only functions; confirm the function with a read check first |
| Energy: "No DP followed the load" | The compressor did not run (room already cold) or the unit reports no energy | Repeat in a warmer room or in Heat at 30 °C; the model may have no energy counter |
| Capture or diagnostics in the panel refused with `password_required` | The panel has no password (open mode) | Set a panel password (`docs/user/panel.md`) |

<!-- section: supla -->
## SUPLA

| Symptom | Cause | Fix |
|---|---|---|
| `gateway status` shows registration `error` with `not_configured` | `SUPLA_EMAIL` or `SUPLA_SERVER` is empty | Set both in `.env`, `docker compose up -d` |
| Registration `rejected_*`; the gateway does not connect, even after a restart | Registration of new devices was disabled in SUPLA Cloud, or the device was removed there; the gateway keeps a rejection marker | Enable registration in SUPLA Cloud, then `gateway supla-identity reset --confirm "<gateway.name>"` (`docs/user/supla.md`, section 8) |
| No channels in SUPLA for an air conditioner | The device still uses `diagnostic-only` | Set the working profile and restart (`docs/user/supla.md`, section 3) |
| Channels have no names | Images before the default channel names, or SUPLA Cloud kept the earlier empty name | Update the image; rename the channels in the SUPLA app; names given there are kept |
| The thermostat shows `OFF` while the unit runs | Dry or fan-only mode (not supported by the SUPLA library) | Expected; choose another mode, then `OFF` (`docs/user/supla.md`, section 7) |
| The schedule starts an hour or two off | The container counts in UTC | `TZ=Europe/Warsaw` (your zone) in `.env`, `docker compose up -d` |

<!-- section: panel -->
## Panel

| Symptom | Cause | Fix |
|---|---|---|
| The panel opens on the WSL computer but not from a tablet | WSL 2 in NAT mode is not reachable from the network | Mirrored networking or `netsh interface portproxy` (`docs/user/install.md`, section 8) |
| The panel does not open from any device | Panel off, port taken, or a `GATEWAY_PANEL_BIND` address the host does not have; `gateway status` shows `panel: start_failed kind=<reason>` | Check `GATEWAY_PANEL_ENABLED`, `ss -ltnp \| grep 9040`, fix `GATEWAY_PANEL_BIND`, `docker compose up -d` |
| Bar "no password" on every screen | Open mode without a password | Set a password (`docs/user/panel.md`, section 1) |
| Warning `password_short` | The password has fewer than 8 characters | Use a longer password |
| The panel answers 503 everywhere | Mode `misconfigured`: the password file cannot be read or is empty | Fix the file (owner 10001, mode 0400, not empty), `docker compose restart` |
| Warning `tls_fallback_http kind=<reason>` | The TLS files cannot be used: `missing_variable`, `unreadable_file`, `mismatched_pair`, `encrypted_key` or `invalid_file` | Fix the files or variables (`docs/user/panel.md`, section 4), `docker compose up -d` |
| A panel without a password opens but shows no devices (403) under a name like `nas.example.com` | Without a password only local addresses are served | Set a password, open it by the IP address, or add the address to `GATEWAY_PANEL_PUBLIC_ORIGIN` |
| Changes through a reverse proxy fail with 403 | `GATEWAY_PANEL_PUBLIC_ORIGIN` is missing or wrong (`public_origin_invalid`) | Set the exact address the browser uses, `docker compose up -d` |
| Bar "No connection to the gateway" | The browser lost the live stream (Wi-Fi, proxy buffering, restart) | Wait; it reconnects by itself. Behind a proxy, do not buffer `/events` |
