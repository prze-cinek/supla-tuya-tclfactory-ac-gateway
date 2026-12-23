# Day-to-day operation

Status, logs, updates, rollback and backups. Run every command in the
gateway folder on the host. The Polish version is
`docs/user/operations.pl.md` and has the same sections.

<!-- section: status -->
## Status

```bash
docker compose ps
docker exec supla-tuya-gateway gateway status --lang pl
```

- `docker compose ps`: the container should be `healthy`. It becomes
  `unhealthy` when the SUPLA process is down or blocked; a rejected SUPLA
  registration or a broken panel does not change it.
- `gateway status`: the SUPLA process (`running`, `restarting`, `paused`,
  `blocked`, `down`), the SUPLA registration (`registered`, `rejected_*`,
  ...), each device (`online`, `connecting`, `offline`, `auth_error`,
  `config_error`) and a `problems` list with hints. `--json` gives the same
  as JSON.
- `docker exec supla-tuya-gateway gateway list-devices --lang pl`: the
  configured devices.
- A device that hangs can get a fresh connection without restarting the
  container: `docker exec supla-tuya-gateway gateway reset-device --device test-ac-1`.

<!-- section: logs -->
## Logs

```bash
docker compose logs --tail 100
docker compose logs -f
docker logs --tail 100 supla-tuya-gateway
```

The gateway also writes `data/logs/gateway.log` with rotation. Keys, GUID,
AUTHKEY and passwords never appear in the logs. Docker keeps at most three
log files of 10 MB for the container. More detail:
`GATEWAY_LOG_LEVEL=DEBUG` in `.env`, then `docker compose up -d`; set it
back to `INFO` afterwards.

<!-- section: backup -->
## Backup and restore

### Encrypted backup from the running gateway

The gateway makes the backup itself, while it runs, encrypted with a
password you choose (12-128 characters; scrypt and AES-GCM). The password is
never stored: keep it apart from the file, without it the backup cannot be
opened. A backup holds `supla/` (GUID, AUTHKEY, registered channels),
`channels.json`, `secrets/` (with `store.key`, unless you set a store
password: then the restored store needs the same
`GATEWAY_SECRET_STORE_PASSWORD`), `config/devices.panel.yaml`,
`device-settings.json`, `device-images/`, `device-dps.json`, `energy.json` and `profiles/`.
Optional: the temperature history and `diagnostics/`. Never in it: logs,
earlier backups, settings waiting for a unit to be turned on, the panel session key (everyone logs in again after a
restore).

- Panel: S5 "Diagnostics", section "Whole gateway", "Gateway backup". The last three
  backups stay in `data/backups/` with a download link; download one and
  keep it off this machine.
- Command line:

```bash
docker exec -it supla-tuya-gateway gateway backup create --history
docker exec supla-tuya-gateway gateway backup list
```

  `--diagnostics` adds the diagnostics sessions, `--output <file>` writes
  elsewhere, `--password-file <file>` reads the password from the file's
  first line instead of asking.

Check a backup (it opens and every file matches its checksum):

```bash
docker exec -it supla-tuya-gateway gateway backup verify --file /data/backups/<file>
```

Restore: copy the file into the data folder (e.g. `data/backups/`), then:

```bash
docker exec -it supla-tuya-gateway gateway backup restore --file /data/backups/<file> --confirm
docker compose restart
```

`restore` checks the whole backup and stages it in `data/restore-pending/`;
nothing changes until the restart. At its start the gateway puts every entry
of the backup in place before it opens any file, moves the entries it
replaces to `data/restore-previous-<time>/` (remove that folder once all is
well) and logs `data restored from the backup of ...`. Entries the backup
does not have stay as they are. On a new machine: start the container once
(it makes an empty `data/`), stage the backup, restart.

### Archive of the data folder from the host

A backup of `data/` holds the SUPLA identity (GUID and AUTHKEY), the
encrypted key store with the key that opens it (`secrets/store.key`, unless
you set a store password) and the panel session key. Keep it private and
never send it to anyone. It also holds the temperature history
(`history.sqlite3`); stop the container before the backup, as below, so the
file is copied whole.

On the computer with the repository, when the data folder is there:

```bash
docker compose stop
make backup-data
docker compose start
```

`make backup-data` writes `build/backups/data-backup-<time>-<tag>.tar.gz`
(mode 0600; git ignores it). Options: `GATEWAY_DATA_HOST_DIR=<data folder>`,
`BACKUP_DIR=<target folder>`, `GATEWAY_IMAGE_TAG=<tag of an existing image>`
or `GATEWAY_IMAGE=<full image name>`.

Restore (the container must be stopped):

```bash
docker compose stop
make restore-data BACKUP=<backup file>
docker compose start
```

On the NAS without `make`, the same with a helper container (`<sha>` is your
image tag):

```bash
docker compose stop
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data:ro -v "$PWD":/backup gateway:<sha> \
  -c "tar -C /data --numeric-owner -cpzf /backup/data-backup-$(date +%Y%m%d-%H%M%S)-<sha>.tar.gz . && chmod 0600 /backup/data-backup-*.tar.gz"
docker compose start
```

Restore on the NAS:

```bash
docker compose stop
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data -v "$PWD":/backup:ro gateway:<sha> \
  -c "find /data -mindepth 1 -delete && tar -C /data --numeric-owner -xpzf /backup/<backup file>"
docker compose start
```

<!-- section: update -->
## Update to a new image

Only one gateway container may run at a time (one SUPLA device).

**Is there a new version?** Once a day the gateway asks ghcr.io, where the
images are published, for the newest version. The panel shows it on "Status"
(and with a dot in the menu); in SUPLA Cloud click "Check available updates"
on the page of the gateway. The question carries no data of the gateway.
`GATEWAY_UPDATE_CHECK=false` in `.env` switches it off, and SUPLA Cloud then
shows no update buttons.

The gateway does not install anything by itself. "Perform firmware update"
in SUPLA Cloud therefore changes nothing, although SUPLA Cloud says that the
device is updating. Update with the steps below.

1. Get the new image: `make image` on the same machine, or `make image-export`
   and `docker load -i gateway-<new sha>.tar.gz` on the NAS (see
   `docs/user/install.md`).
2. `docker compose stop`.
3. Make a backup (section "Backup and restore") and keep it with the old
   image file.
4. In `.env` set `GATEWAY_IMAGE_TAG=<new sha>` (or keep `dev` after a local
   `make image`). `GATEWAY_IMAGE=<full image name>`, when set, wins over the
   tag.
5. `docker compose up -d`, then check with `docker compose ps` and
   `gateway status`. The image labels show the version and the commit (see
   `docs/user/install.md`, section 7).
   An open panel page loads itself again with the new version; in "Devices"
   and in a wizard it does so when you leave the screen.

What changed in each version: `CHANGELOG.md`. Steps for older images are in
`docs/next-steps/nas-deployment.md` (in Polish).

<!-- section: rollback -->
## Rollback

1. `docker compose stop`.
2. Restore the backup you made **before** the update (a newer image may have
   changed files in `data/`).
3. In `.env` set the previous `GATEWAY_IMAGE_TAG=<old sha>` (or
   `GATEWAY_IMAGE=gateway:<old sha>`).
4. `docker compose up -d` and check as above.

Keep at least the current and the previous image on the host
(`docker image ls gateway`).

<!-- section: resources -->
## Resource expectations

Measured on WSL with 8 simulated air conditioners and the panel with 2 open
browser tabs (the NAS numbers are not measured yet, `UNVERIFIED`):

| What | Measured |
|---|---|
| memory of the container | up to about 70 MB |
| CPU | about 2 % of one core |
| image size | about 250 MB |
| logs | Docker: up to 3 × 10 MB; `data/logs/`: rotated files |
| history | `data/history.sqlite3`: about 6-7 MB per air conditioner for 90 days, at most `GATEWAY_HISTORY_MAX_MB` (100 MB) |

Check on your host: `docker stats --no-stream supla-tuya-gateway`.
Compose sets no memory limit on purpose: an out-of-memory kill would stop
the SUPLA process too.

Files in `data/diagnostics/` are never removed by the gateway. Remove old
ones when you no longer need them:

```bash
docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/data":/data gateway:<sha> -c "rm -f /data/diagnostics/*.json"
```
