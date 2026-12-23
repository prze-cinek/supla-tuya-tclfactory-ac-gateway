---
inclusion: always
---

# Project rules (SUPLA gateway for Tuya air conditioners)

These rules apply in every Kiro session in this repository. They are
compatible with AI-DLC and do not replace it: when an AI-DLC workflow runs,
follow it as well. Full text: `docs/dev/rules.md`.

## Language and communication

- Answer the author in Polish.
- Documentation is in English with a Polish twin `*.pl.md` that has the same
  `<!-- section: id -->` markers and `##` headings in the same order. For an
  everyday change update only the English text; in the twin keep markers and
  headings in step (`tools/check_doc_sections.py`). Refresh the Polish text
  only when the author asks or before a release.
- Always give the author full absolute paths of files you mention, for
  example `/home/<user>/<repo>/.env`, never just a name.

## Secrets and private files

- Never open or read anything under `helpers/`. Never read the contents of
  `.env` or `config/gateway.yaml` (real keys and addresses).
- Never commit, log or put into the image: `local_key`, real `device_id`,
  Tuya Cloud data, SUPLA GUID/AUTHKEY, the SUPLA account e-mail.
- In docs, tests, profiles and examples use made-up values only: IPs from
  `192.0.2.0/24`, ids like `test-ac-1`, keys like `<local_key>`. Never write
  a real-looking 16-character key string.
- Keep `helpers/` excluded from git.

## Code rules

- No commercial brand names in code identifiers (classes, modules,
  variables, profile ids); brands only in descriptions.
- Never make a DP writable without evidence of level 1–3 (`device_read`,
  `device_schema`, `device_confirmed_change`).
- The state confirmed by the device wins; channels and the panel show only
  confirmed values.
- A unit that is off gets no settings: every writable function goes through
  `StateSync`, which holds it until the unit is on. Never write around it for
  a new function (the fresh air fan started a unit that was off, error E0).
- The panel never uses `raw_write`. A panel failure never stops the core or
  the SUPLA process. The verify mode of capture (`--write`, panel "Verify
  the writing") writes only through the normal command path (C5 `command`,
  C7 `submit_command`), after an explicit confirmation.
- Write tests after each testable layer (test-after); every test file has the
  happy path and at least two error or edge cases.
- Follow the repository's Ruff, mypy `--strict`, clang-format and clang-tidy
  configuration.

## Before acting

- Ask before destructive git or Docker actions: `git reset --hard`, force
  push, deleting branches, `docker compose down -v`, deleting `data/` or
  images.
- Do not commit unless the author asks. Before a commit run `make check`, or
  at least the targeted commands from `testing-and-checks.md`.
- Update `PROJECT_STATUS.md` and prepare the A–G summary only at the end of
  an AI-DLC unit, before a release, or when the author asks; never for an
  everyday change.
- One branch `main`; direct push until the repository is published, then
  pull requests with green CI.

## Files you must not edit

- Nothing under `aidlc/` and none of the AI-DLC files under `.kiro/`
  (`.kiro/steering/aidlc-*.md`, `.kiro/agents/`, `.kiro/skills/`,
  `.kiro/hooks/`, `.kiro/tools/`, `.kiro/sensors/`, `.kiro/knowledge/`).
- Do not run `aidlc` commands unless the author asks.
- Never commit or force-add (`git add -f`) anything under `aidlc/`: it is
  ignored and stays local (it holds the author's name and paths).
