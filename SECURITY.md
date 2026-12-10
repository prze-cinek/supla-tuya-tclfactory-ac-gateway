# Security Policy

This is a hobby project for a private home installation, provided without any
warranty. It controls air conditioners on the local network and connects to
SUPLA Cloud, so security problems are taken seriously anyway.

## Reporting a problem

- Until the repository is public there is no public tracker. Contact the
  author directly.
- After publication, use GitHub's private vulnerability reporting
  ("Security" tab, "Report a vulnerability"). Do not open a public issue for
  a vulnerability.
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
- Planned in the walking skeleton (not implemented yet in Phases 0 and 1):
  secrets reach the gateway only as environment variables named in
  `gateway.yaml` (`device_id_env`, `local_key_env`), their values are added
  to a log redaction list and replaced with `[REDACTED]`, and the SUPLA
  process gets a fixed allow-list of environment variables, so device secrets
  never cross into it.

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

## Known vulnerabilities without a fix

`tools/audit_vulnerabilities.py` reads this section. Add one row per advisory
id that has no fixed version yet; the check warns when an unfixed advisory
has no row. When a fix appears, the advisory blocks again until the dependency
is upgraded, and its row is removed.

| ID | Package and version | Date found | Impact on this project | Next review |
|---|---|---|---|---|

No entries.
