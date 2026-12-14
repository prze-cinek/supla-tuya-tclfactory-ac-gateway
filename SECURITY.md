# Security Policy

This is a hobby project for a private home installation, provided without any
warranty. It controls air conditioners on the local network and connects to
SUPLA Cloud, so security problems are taken seriously anyway.

## Reporting a problem

- Use GitHub's private vulnerability reporting: the "Security" tab, "Report
  a vulnerability"
  (https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/security/advisories/new).
  Do not open a public issue for a vulnerability.
- While the repository is private, contact the author (`prze-cinek` on
  GitHub) directly.
- Never paste real secrets (Tuya `local_key`, real `device_id`, Tuya Cloud
  credentials, SUPLA GUID or AUTHKEY, SUPLA account e-mail) into a report.
  Replace them with placeholders.

## Rules for secrets

The project never stores these values in versioned files, in the Docker
image or in logs:

- Tuya `local_key` and real `device_id`;
- Tuya Cloud data (API keys, account data, raw cloud dumps);
- SUPLA GUID and AUTHKEY (generated once, kept only on the data volume with
  mode 0600);
- the SUPLA account e-mail (passed as an environment variable at runtime).

How this is enforced:

- `helpers/` (the author's local research files with real keys) is in
  `.gitignore`; `tools/check_helpers_untracked.py` fails when git tracks or
  ever tracked a file from it.
- gitleaks scans the full git history and the staged changes
  (`make secrets`), with an extra rule for 16-character values assigned to
  `local_key`, `localKey` or `key` in JSON and YAML (`.gitleaks.toml`).
- `.dockerignore` keeps `helpers/`, `.env`, `data/`, `.git` and key files out
  of the build context; from the walking skeleton on, the image file list is
  checked against `tools/image-allowlist.txt`.
- How secrets reach the gateway (since unit U4, Phase 5):
  - a device in `gateway.yaml` names its secrets by variable names
    (`device_id_env`, `local_key_env`). Each name is looked up, first
    non-empty value wins, in the variable `<NAME>`, in the file named by
    `<NAME>_FILE`, and in the Docker secret file `/run/secrets/<name in
    lower case>`. One trailing newline is removed from a file value. A
    missing secret is a configuration error of that device only, and the
    message names the variable and the sources checked, never a value;
  - a device added from the panel has only `secret_ref` in
    `/data/config/devices.panel.yaml`. Its `device_id` and `local_key` are in
    the encrypted store `/data/secrets/store.enc` (mode 0600, directory
    0700): AES-256-GCM with a new random nonce on every write and the header
    as associated data. The key comes from `GATEWAY_SECRET_STORE_PASSWORD` or
    `GATEWAY_SECRET_STORE_PASSWORD_FILE` (at least 8 characters) through
    scrypt (n=2^15, r=8, p=1). Without a password the store uses key mode
    `keyfile`: a random 32-byte key in `/data/secrets/store.key` (mode
    0600), with a warning in the log, because anyone holding the data
    volume or its backup can then decrypt the store;
  - a store that cannot be opened (wrong password, missing key file, changed
    header, damaged ciphertext, password too short) is `locked`: it is never
    written, the devices that use it get a configuration error, and devices
    with variable secrets keep working;
  - `make backup-data` copies `store.enc` and `store.key` with the rest of
    `/data`, so a backup must stay private (mode 0600).
- Redaction: every resolved secret value, the store password, the store key
  (hex and base64), the SUPLA account e-mail and the gateway's GUID and
  AUTHKEY are put on one redaction list before they are used. Every log line
  (container output and `/data/logs/gateway.log`, mode 0600, rotated at
  10 MB × 5), every unhandled exception (`sys.excepthook`,
  `threading.excepthook`, the asyncio loop handler), the recent-errors
  buffer, the status document and every admin socket answer go through it.
  Values are replaced with `[REDACTED]`, longest first; values shorter than 4
  characters are replaced only as whole words.
- The SUPLA process gets a fixed allow-list of environment variables
  (`CHILD_ENVIRONMENT` in `gateway/runtime.py`), so device secrets never
  cross into it.
- The admin socket `/run/gateway/admin.sock` (contract C5, for the CLI
  through `docker exec`) has mode 0600 in the `tmpfs` directory
  `/run/gateway` (0700). The gateway checks `SO_PEERCRED` and drops clients
  whose UID is neither 10001 nor root, and clients from another PID
  namespace. Its answers never carry secrets. `raw_write` (a raw DP write
  without evidence levels 1-3) runs only with `confirmed: true` and is
  logged; `reset_device` is logged too.

If a real key is ever committed, rotating it is the only fix: re-pair the
device in the vendor app to get a new `local_key`, then rewrite the history.

## Supply chain

- Python dependencies are locked with hashes in `uv.lock`; CI and the image
  use `uv sync --locked`.
- `supla-device` is a git submodule pinned to a release tag; the tag and SHA
  are recorded in `third_party/supla-device.version` and checked offline and
  online (`tools/check_submodule.py`).
- Base images are pinned by digest, apt packages by version, GitHub Actions by
  full commit SHA.
- `pip-audit` and OSV-Scanner run in `make audit`. A vulnerability with a fixed
  version available blocks the change. A vulnerability without a fix only
  warns and must be listed below.
- OSV-Scanner skips one path: `third_party/nlohmann-json/docs`
  (`--x-exclude 'r:third_party/nlohmann-json/docs'` in the `audit` target of
  the `Makefile`). That folder holds the `requirements.txt` of nlohmann-json's
  own documentation site (mkdocs and its plugins). Nothing in it is built,
  linked or copied into the image: the gateway uses only the header-only
  library from `third_party/nlohmann-json/include` and its CMake files. The
  rest of the submodule, and every other submodule, is still scanned. The
  exclusion is limited to this one folder; it waits for the author's approval
  (see `PROJECT_STATUS.md`). Remove it if the build ever starts using anything
  from that folder.

## Test-only control socket

`FakeControlServer` (`gateway/transport/fake.py`) is a test hook for the
simulated air conditioner, used by the container end-to-end test. It is not
part of the bridge contract (C3) and no other unit may depend on it.

- When it runs: only with `GATEWAY_TRANSPORT=fake`, which also allows only
  test profiles (`test_only: true`); with `tinytuya` it is never started.
- Where: Unix socket `/run/gateway/fake-control.sock`, mode 0600, in the
  `tmpfs` directory `/run/gateway` (mode 0700, user `gateway` 10001). Only
  processes of that user in the container, or `docker exec`, can reach it.
- Format: JSON Lines, one request and one answer per line. Requests carry
  `device_id` and `action`: `set_failure_mode` (with `failure_mode`: `none`,
  `no_response`, `auth_error`, `drop_writes`), `inject_external_change` (with
  `dps`, a DP map of the simulated device), or `writes` (lists recorded
  writes). Answers are `{"ok": true, ...}` or `{"ok": false, "error": ...}`.
- What it can do: change the state of simulated devices only. It never
  reaches a real device, Tuya Cloud or SUPLA Cloud, and it carries no secrets.

## Known vulnerabilities without a fix

`tools/audit_vulnerabilities.py` reads this section. Add one row per advisory
id that has no fixed version yet; the check warns when an unfixed advisory
has no row. When a fix appears, the advisory blocks again until the dependency
is upgraded, and its row is removed.

| ID | Package and version | Date found | Impact on this project | Next review |
|---|---|---|---|---|

No entries.
