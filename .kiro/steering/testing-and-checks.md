---
inclusion: always
---

# Testing and checks

Run from the repository root. Details:
`docs/dev/development.md`. `make help` lists every target.

## Which command for which change

| Change | Run at least |
|---|---|
| Python in `gateway/` | `uv run --locked pytest <test paths> -m "not browser" -q`, then `make cov-python`, `make typecheck`, `uv run --locked ruff check .`, `uv run --locked ruff format --check .` |
| C++ in `supla/` | `make cpp-dev-image`, then the target in the container (below), `make cov-cpp`, `make lint` (clang-format, clang-tidy) |
| Panel JS, HTML, CSS, i18n | `make panel-js`, `make panel-browser`, `uv run --locked python tools/check_panel_js.py` |
| Panel server (`gateway/panel/*.py`) | `uv run --locked pytest tests/panel tests/test_runtime_panel.py -m "not browser" -q`, `make cov-python` |
| Profile in `profiles/` | `uv run --locked gateway validate-profile profiles/<id>.yaml`, `make research-check`, `uv run --locked pytest tests/test_profiles.py tests/core/test_profiles.py tests/core/test_composite_profiles.py -m "not browser" -q` |
| Contract (`contracts/`) | `uv run --locked pytest tests/contract -q`, C++ `u5_tests`/`u6_tests`, `make repo` |
| Docs (`docs/`, README) | `uv run --locked python tools/check_doc_sections.py`, `make repo`, `make research-check`; README verification table: `uv run --locked pytest tests/test_profiles.py -q` |
| Dependencies | `make deps audit` |
| Dockerfile, image | `make image`, `make e2e` |
| Anything before a commit | `make check` |

C++ tests of one target (example `u6`):

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/src -w /src gateway-cpp-dev:local sh -c 'cmake -S supla -B build/supla -G Ninja -DCMAKE_BUILD_TYPE=Debug -DGATEWAY_COVERAGE=ON >/dev/null && cmake --build build/supla --target u6_tests && ctest --test-dir build/supla -R "^u6_" --output-on-failure'
```

`make test` runs all Python and C++ tests without coverage floors.

## `make check`

Ten steps: repo, lint + panel-js, types, deps, secrets, audit, tests
(cov-python, cov-cpp, panel-browser), image, e2e, resources (report only).
About 20 minutes with a warm Docker cache (lint ~8 min, e2e ~6 min). Steps
1–9 stop at the first failure.

`GATEWAY_CHECK_NOT_VERIFIED="panel-js panel-browser"` skips the panel tool
containers but makes `make check` exit 1 (`NOT VERIFIED`); it is never a
green run. Do not use it to finish work.

## Coverage floors

- Python ≥ 80% line coverage of `gateway`, and ≥ 80% of `gateway/panel/*`
  on its own.
- C++ ≥ 80% line coverage of `supla/src` (gcovr).
- Panel: zero `critical`/`serious` axe-core findings.

Never lower a threshold, skip or weaken a test, or add coverage exclusions
to make a step pass. No test that passes regardless of the implementation.

## Notes

- `tests/e2e/` and `make e2e` start real containers; `make test-slow` and
  `make e2e-cloud` are outside `make check` (`e2e-cloud` needs the author's
  SUPLA account).
- Physical device tests are done by the author; otherwise use
  `FakeTuyaTransport`.
