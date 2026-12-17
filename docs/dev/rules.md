# Project rules

These rules must never be broken, whoever changes the code and with
whichever tool. They come from the affirmed team and project rules in
`aidlc/spaces/default/memory/team.md` and `project.md` (in Polish there; a
local AI-DLC record, not in the repository) and
from `SECURITY.md`. The Polish version is `docs/dev/rules.pl.md` and has the
same sections.

<!-- section: secrets -->
## Secrets and private data

- NEVER commit or log `local_key`, real `device_id`, Tuya Cloud data or the
  SUPLA GUID/AUTHKEY, and never put them into the Docker image.
- NEVER read or commit anything from `helpers/` (the author's research files
  with real keys). ALWAYS keep `helpers/` excluded from git (`.gitignore`);
  `dump.py` may move into the repository only after it is cleaned of
  sensitive data.
- Never put real values into `.env.example`, `config/gateway.example.yaml`,
  profiles, research documents, contract cases or tests. Use made-up values:
  IPs from `192.0.2.0/24`, ids like `test-ac-1`, keys like `<local_key>`.
  `make research-check` and gitleaks (`make secrets`) look for leaks.
- `.env`, `config/gateway.yaml` and `data/` stay on the host. Backups of
  `data/` contain the SUPLA identity and the key store: never share them.

<!-- section: names -->
## Names

- NEVER use commercial brand names in code identifiers such as classes,
  modules, variables or profile ids; brands may appear only in descriptions.
  `tools/check_forbidden_identifiers.py` (`make repo`) checks the list in
  `tools/forbidden-identifiers.txt`.
- Names follow the language idiom: `snake_case` in Python, the
  `supla-device` conventions in C++. The project's linter and formatter
  configuration wins over personal style.

<!-- section: device -->
## Writing to devices

- NEVER enable automatic DP writes without evidence of level 1–3: a read
  from the device (`device_read`), the schema of that specific `device_id`
  (`device_schema`), or a change confirmed on the device
  (`device_confirmed_change`).
- The state the device confirmed always wins. A channel or the panel shows
  only confirmed values; a command ends only with a confirming read.
- The panel never uses `raw_write`. Raw writes exist only in the diagnostic
  CLI (`gateway test-write`), with explicit `--confirm` and a restore offer.
  The verify mode of capture (`gateway capture --mode verify --write`, panel
  "Verify the writing") writes only through the normal command path (C5
  `command`, C7 `submit_command`), after an explicit confirmation, so a
  function without write evidence is refused there.

<!-- section: isolation -->
## Fault isolation

- A failure of the panel never stops the core or the SUPLA process, and
  never makes the container unhealthy.
- A broken or hanging air conditioner never delays the others.
- An unreadable state file (`channels.json`, `data/supla/*`) is never
  overwritten automatically.
- Channel numbers and their kinds never change once assigned.

<!-- section: quality -->
## Testing and quality

- Tests are part of every change: implement each testable layer, then write
  and run its tests (test-after).
- Line coverage at least 80% for Python (`pytest-cov`, also on its own for
  `gateway/panel/*`) and for C++ (`gcovr`).
- Every test file covers the happy path and at least two error or edge
  cases; no test that passes regardless of the implementation.
- A lint, format or type error blocks the change. Never lower a threshold or
  weaken a check to make a step pass.
- Tests that need the physical air conditioner are done by the author; the
  rest uses `FakeTuyaTransport`.

<!-- section: workflow -->
## Way of working

- One branch `main`; direct push until the repository is published, then
  only pull requests with green CI.
- At the end of an AI-DLC unit or before a release update
  `PROJECT_STATUS.md`, prepare the A–G summary and commit; not for everyday
  changes.
- Ask before destructive git or Docker actions (reset, force push, deleting
  data or volumes).
- Always give the author full absolute paths of the files you talk about
  (for example `/home/<user>/<repo>/.env`), not just a file
  name.
- Talk to the author in Polish; documents are in English with a Polish twin
  (`*.pl.md`) that has the same sections. Everyday changes update the English
  text and keep the twin's sections in step; the Polish text is refreshed
  before a release or on request.
