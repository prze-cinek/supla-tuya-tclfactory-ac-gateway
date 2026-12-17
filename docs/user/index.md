# User guides

These guides take you from an empty folder to air conditioners in the SUPLA
app. They are written for people who are not developers; every command is
meant to be copied as it is. The Polish version is `docs/user/index.pl.md`
and has the same sections.

<!-- section: order -->
## Suggested order

In a hurry? [Quick start](quickstart.md) takes you through everything below
in one guide, with the panel's "New device" wizard.

1. [Installation](install.md): build or copy the image, prepare the folders,
   the configuration and the first start.
2. [Device id and local key](tuya-keys.md): get the two values every air
   conditioner needs and put them into `.env`.
3. [Finding and describing a device](device-discovery-and-capture.md): find
   the air conditioner in the network and, for a new model, collect evidence
   with the capture wizard.
4. [SUPLA](supla.md): connect the gateway to your SUPLA Cloud account and
   switch the device to its working profile.
5. [Local panel](panel.md): password, address and what each screen does.
6. [Day-to-day operation](operations.md): status, logs, updates, backups.
7. [Troubleshooting](troubleshooting.md): symptom, cause and fix.

<!-- section: words -->
## Words used in these guides

| Word | Meaning |
|---|---|
| host | the machine that runs Docker (your NAS or a Linux computer) |
| gateway folder | the folder on the host with `docker-compose.yml`, `.env`, `config/` and `data/` |
| DP | a data point of the air conditioner, a numbered value such as DP 1 = power |
| profile | a file that says what each DP means and which ones may be written |
| capture | a guided session that records which DP changes when you change one setting |
| `<host>` | the address of your host, for example `192.0.2.20` in the examples |

All addresses, ids and keys in these guides are made up (`192.0.2.x`,
`test-ac-1`, `<local_key>`). Use your own values only in your own `.env` and
`config/gateway.yaml`, never in files you share.

<!-- section: more -->
## More information

- Technical description of the panel: `docs/panel.md`.
- How the gateway is built: `docs/architecture.md`.
- Older, more detailed NAS notes (in Polish): `docs/next-steps/nas-deployment.md`.
- Developer documentation: `docs/dev/index.md`.
