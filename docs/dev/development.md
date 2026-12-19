# Development

How to set up the tools, run the full gate and the fast loops, and what the
coverage floors are. Every command runs from the repository root. The
Polish version is `docs/dev/development.pl.md` and has the same sections.

<!-- section: setup -->
## Setup

- Linux or WSL 2 with Docker Engine and `buildx`; `git`, `make`, and
  [uv](https://docs.astral.sh/uv/). Python 3.12 comes through uv
  (`requires-python >=3.12,<3.13`).
- Submodules: `git submodule update --init --recursive`.
- Python environment: `uv sync --locked` (also part of `make deps`). Always
  run tools with `uv run --locked ...`, so `uv.lock` is never changed by
  accident.
- C++ tools (CMake, compiler, clang-format, clang-tidy, gcovr) run in the
  `cpp-dev` stage of the `Dockerfile`, built as `gateway-cpp-dev:local`:
  `make cpp-dev-image`. Host and CI use the same pinned versions.
- Panel tools run in pinned containers named in the `Makefile`: Node.js
  (`NODE_IMAGE`) for `tsc` and `node --test`, Playwright (`PLAYWRIGHT_IMAGE`)
  for the browser. Node never enters the image.
- gitleaks and OSV-Scanner also run as pinned containers; the first run needs
  network access.

<!-- section: make-check -->
## The full gate: `make check`

`make help` lists every target. `make check` is the same gate CI runs.
Steps 1–9 stop at the first failure; step 10 only reports. A full run takes
about 13 minutes with a warm Docker cache (lint about 1 min, clang-tidy runs
the files in parallel, `CLANG_TIDY_JOBS`; tests about 2 min; end-to-end
about 6 min; resources about 3 min).

| Step | Target | What it does |
|---|---|---|
| 1 repository | `make repo` | `helpers/` never tracked, no brand names in identifiers, no device or account ids in `docs/research/`, `profiles/` and contract cases, same EN/PL sections in `docs/*.md` |
| 2 lint and format | `make lint panel-js` | Ruff check and format check, clang-format, clang-tidy, panel JS rules (`tools/check_panel_js.py`), CI and Dockerfile pins; `tsc --checkJs --strict` and `node --test` for the panel |
| 3 types | `make typecheck` | `mypy --strict` on `gateway`, `tools`, `tests` |
| 4 dependencies | `make deps` | `uv sync --locked`, submodule pins, `THIRD_PARTY_NOTICES.md` matches `uv.lock`, submodules and vendored files |
| 5 secrets | `make secrets` | gitleaks on the full git history and on staged changes |
| 6 vulnerabilities | `make audit` | pip-audit and OSV-Scanner under the policy in `SECURITY.md` |
| 7 tests | `make cov-python cov-cpp panel-browser` | Python tests with coverage floors, C++ tests with gcovr floor, Playwright browser tests (axe-core, CSP, XSS) |
| 8 image | `make image` | build `gateway:dev` and `gateway:<sha>`, check its file list against `tools/image-allowlist.txt`, gitleaks on the image filesystem |
| 9 end-to-end | `make e2e` | `tests/e2e/test_container.py` against the real container with the fake transport |
| 10 resources | `make resources-quick` | 8 simulated devices, panel A/B with 2 SSE clients; report only |

Not in `make check`: `make test-slow` (slow C++ tests with the real clock),
`make resources` (5-minute measurement), `make check-online` (submodule tag
upstream), `make e2e-cloud` (manual test against SUPLA Cloud with your
`.env`, see `docs/next-steps/supla-cloud-first-run.md`).

<!-- section: quick-gate -->
## The quick gate: `make check-changed`

While you work, `make check-changed` runs the same steps as `make check`,
but only those the changed files need, and never step 10. The changed files
are the ones not pushed yet (against the upstream branch), the uncommitted
ones and the untracked ones; `tools/changed_scope.py` maps each path to the
steps it can break:

| Changed | Steps that run (besides repo, Ruff and pin checks, deps, secrets) |
|---|---|
| only `docs/`, `*.md`, `.kiro/` | none |
| panel files `gateway/panel/static/` | panel JS, types, Python tests, browser tests, image |
| `tests/panel_js/`, `tests/panel_browser/` | panel JS, browser tests |
| Python in `gateway/`, `profiles/` | types, Python tests, browser tests, image, end-to-end |
| other tests in `tests/` | types, Python tests |
| C++ in `supla/`, `.clang-*` | clang-format, clang-tidy, C++ tests, image, end-to-end |
| `pyproject.toml`, `uv.lock` | types, Python tests, vulnerability scan, image, end-to-end |
| `contracts/` | everything except the vulnerability scan |
| anything else (`Makefile`, `tools/`, a new file) | everything, as `make check` without step 10 |

```bash
make check-scope                    # which steps, and why, without running them
make check-changed                  # run them
make check-changed CHECK_BASE=HEAD  # only the uncommitted changes
make check-changed CHECK_SCOPES="panel python"  # choose the scopes by hand
```

A green `make check-changed` is not a green `make check`: run the full gate
before a commit to `main` and before a release.

<!-- section: fast-loops -->
## Fast loops

Python, only the tests you touch (browser tests excluded):

```bash
uv run --locked pytest tests/core/test_state_sync.py -m "not browser" -q
uv run --locked pytest tests/panel tests/diagnostics -m "not browser" -q
```

All Python and C++ tests without coverage floors:

```bash
make test
```

Panel JavaScript (types and `node --test`) and browser tests:

```bash
make panel-js
make panel-browser
```

C++ tests of one target in the `cpp-dev` container (`make cpp-dev-image`
first; targets `u1_tests`, `u5_tests`, `u6_tests`, prefixes `u1_`, `u5_`,
`u6_`):

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/src -w /src gateway-cpp-dev:local sh -c 'cmake -S supla -B build/supla -G Ninja -DCMAKE_BUILD_TYPE=Debug -DGATEWAY_COVERAGE=ON >/dev/null && cmake --build build/supla --target u6_tests && ctest --test-dir build/supla -R "^u6_" --output-on-failure'
```

Narrow `-R` to one suite, for example `-R "^u6_ChannelAdapters"`. C++ with
the coverage floor: `make cov-cpp`. Python with the floors: `make cov-python`.

<!-- section: style -->
## Lint, format and types

| Language | Check | Fix |
|---|---|---|
| Python | `uv run --locked ruff check .` and `uv run --locked ruff format --check .` | `uv run --locked ruff check --fix .` and `uv run --locked ruff format .` |
| Python types | `uv run --locked mypy --strict` | — |
| C++ format | `make lint` (clang-format `--dry-run --Werror`, Google base style, `.clang-format`) | `docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/src -w /src gateway-cpp-dev:local clang-format -i <files>` |
| C++ static analysis | clang-tidy in `make lint` (`.clang-tidy`) | fix the code |
| Panel JS | `uv run --locked python tools/check_panel_js.py`, `make panel-js` | fix the code |

Names follow the language idiom: `snake_case` in Python, the `supla-device`
conventions in C++. A lint, format or type error blocks the change.

<!-- section: coverage -->
## Coverage floors

- Python: at least 80% line coverage of the whole `gateway` package, and on
  its own at least 80% of `gateway/panel/*` (`make cov-python`).
- C++: at least 80% line coverage of `supla/src` (`make cov-cpp`, gcovr).
- JavaScript: no line floor; every module with logic has `node --test` tests.
- Accessibility: zero `critical` or `serious` axe-core findings (WCAG 2.1 A/AA)
  in `make panel-browser`.

Never lower a floor, skip a test or weaken a check to make a step pass.

<!-- section: not-verified -->
## `GATEWAY_CHECK_NOT_VERIFIED`

```bash
GATEWAY_CHECK_NOT_VERIFIED="panel-js panel-browser" make check
```

This skips the two targets that need the panel tool containers, prints
`NOT VERIFIED: ...` and ends `make check` with exit code 1. Only `panel-js`
and `panel-browser` may be named. Such a run is never a green `make check`
and CI never sets the variable. Use it only when the containers cannot run
on your machine, and run the two targets later before you commit.

<!-- section: real-device -->
## A real air conditioner while the NAS runs

Most work needs no real unit: `make check`, the browser tests and a local
container with `GATEWAY_TRANSPORT=fake` and its own `data/` give the whole
panel. Keep the NAS on a release tag (`GATEWAY_IMAGE_TAG`), never on `dev`.

A Tuya unit takes one local connection at a time, so for a capture or a
test gateway on a real unit the NAS must let go of it first.
`tools/dev-takeover.sh` does that and gives the unit back at the end, also
after Ctrl+C or an error:

```bash
tools/dev-takeover.sh api --nas http://192.0.2.20:8080 --device test-ac-1 -- docker compose up
```

`api` pauses only that device on the NAS (0.1.15 or later; S7 "Pause the
connection"), renews the pause while the command runs and ends it after.
If this computer goes away, the NAS connects again by itself after
`--minutes` (30 by default). The panel password comes from
`NAS_PANEL_PASSWORD` or is asked for. Any older gateway:
`tools/dev-takeover.sh ssh --host user@nas` stops and starts the whole
container. Without a command the script waits for Enter.

Your local gateway must not use the NAS's `data/supla/identity`: a copy
makes SUPLA see one device twice. With its own `data/` it is a second
device in SUPLA Cloud; leave `SUPLA_SERVER` empty locally when SUPLA is not
what you test.

<!-- section: flaky -->
## Flaky tests

- `tests/core/test_integration.py::test_eight_devices_from_two_files_without_blocking_the_loop`
  measures loop latency with 8 devices and was timing sensitive on a busy
  host; it was stabilised (commit `45c2aa2`). If it fails once under load,
  rerun it alone before you look for a bug.
- End-to-end tests start real containers; a stale container from an aborted
  run can make them fail. Check `docker ps -a` and remove leftovers named by
  the test.
- The resource step (10) depends on host load and only reports.

<!-- section: commits -->
## Commits and project status

- One integration branch `main`. Until the repository is published, changes
  reach `main` by direct push and CI runs after the push. After publication,
  only through GitHub pull requests with green CI.
- Commit message: `<area or unit>: <what changed>`, for example
  `supla: default channel names through initial caption`; recent messages are
  in Polish.
- Run `make check` (or at least the targeted commands for what you changed,
  see `docs/dev/how-to.md`) before every commit.
- At the end of an AI-DLC unit or before a release (not for everyday
  changes) update `PROJECT_STATUS.md` (completed items,
  commands and results, limitations, `UNVERIFIED`,
  `REQUIRES_PHYSICAL_DEVICE`, next step) and prepare the A–G summary from the
  template at the end of that file, then commit.
- Never commit `.env`, `config/gateway.yaml`, `data/`, `helpers/` or files
  with real keys, ids or addresses.
