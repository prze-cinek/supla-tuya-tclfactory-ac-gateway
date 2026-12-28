# How-to recipes

Step-by-step recipes for the usual changes. Every command runs from the
repository root. Before a commit, run
`make check` (see `docs/dev/development.md`). The Polish version is
`docs/dev/how-to.pl.md` and has the same sections.

<!-- section: profile -->
## Add or change a device profile

1. **Collect evidence.** Run capture sessions on the real device
   (`gateway capture` or panel screen S6, see
   `docs/user/device-discovery-and-capture.md`), then `make diagnostics-export`.
   The anonymised files land in `build/diagnostics/` (ignored by git).
2. **Propose.**

   ```bash
   uv run --locked gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id AC-like-Mine
   ```

   `--schema <file>` adds a Tuya Cloud schema of the device. Keep that file
   outside git (raw cloud data never goes into versioned files). For a
   profile that already exists, `--base profiles/<id>.yaml` instead prints
   what the sessions (also `capture --mode verify` and `--mode energy`)
   say about it and writes a merged copy to
   `data/diagnostics/proposal-<id>.yaml` (`profile_compare.py`).
3. **Edit** `profiles/<id>.yaml` against `contracts/device-profile.schema.json`
   (types `boolean`, `integer`, `enum`, `string`, `composite`; a `boolean`
   with `mask: "0001"` is one bit of a DP that holds a hex string of flags,
   and `profile.quiet_command` names the bit that silences the unit for the
   panel setting "quiet commands"). Put the
   evidence of every function in the header comment, as in
   `profiles/AC-like-Fresh.yaml`. No brand names in the id or keys, no device
   ids, keys, IP or MAC addresses.
4. **Evidence levels.** `confidence` level 3 `device_confirmed_change`
   (change confirmed on the device), level 2 `device_schema` (in the device
   schema and in a read), level 1 `device_read` (read only, meaning
   `UNVERIFIED` until a capture shows it). Anything else (`hypothesis`,
   `unverified`, ...) is never writable. A `hypothesis` (a meaning from
   another project) is `hidden: true`; only a read-only sensor may stay
   visible with `local_only: true`: a panel tile marked "not confirmed",
   never a SUPLA channel and never counted by the profile match.
5. **`writable: true` only with level 1–3 evidence** and a capture or test
   that showed the function change. The profile library refuses writes for
   other levels.
6. **Check and test.**

   ```bash
   uv run --locked gateway validate-profile profiles/AC-like-Mine.yaml
   make research-check
   uv run --locked pytest tests/test_profiles.py tests/core/test_profiles.py tests/core/test_composite_profiles.py tests/core/test_extra_channels.py -m "not browser" -q
   make repo
   ```

7. **Update** `docs/research/dps-evidence-table.md`: one row per DP with type,
   range, read value, meaning and evidence level, plus a `FACT` or
   `UNVERIFIED` note for the session (date, source: remote or Smart Life).
   Run `make research-check` again. For `AC-like-Fresh` also update the
   pinned capabilities in `tests/test_profiles.py` and the table "Checked on
   a real device" in `README.md` and `README.pl.md`; a test compares it with
   `confidence` and `physical_confirmation` of every function.
8. **Ship.** Profiles are copied into the image: `make image`, then update
   the container (`docs/user/operations.md`). A new visible function gets a
   new SUPLA channel at the next start (next recipe).

<!-- section: channel -->
## Add a new function or channel

1. **Profile.** Add `features.<name>` (snake_case, no brand) to the profile.
   Its `type` decides the channel kind (`gateway/registry/channels.py`,
   `KIND_BY_TYPE`): `boolean` → `switch` (relay), `enum` and `composite` →
   `level` (dimmer slider; the value `off` means the slider turned off),
   `integer` → `measurement`, `string` → no channel.
2. **Offsets are permanent.** In each device range: 0 HVAC, 1 thermometer,
   2 `fan_speed`, 3 `swing`, `features.*` from 4 (lowest offset never used,
   new functions in alphabetical order). A number never changes its kind and
   is never removed; a function that disappears stays as an inactive channel
   (ADR 0007). Renaming a function therefore creates a new channel. With the
   default range of 16 there is room for 12 features.
3. **C++ adapter.** `supla/src/channel_adapters.cc` has the kind table
   `kAdapters` (kind, optional function filter, SUPLA channel type and
   function, factory). `switch` and `level` work for any function;
   `measurement` exists only for `features.humidity_current`. A new
   measurement (or a new kind) needs a row there and an adapter class that
   implements `ExtraChannelPort` (`Bind`, `Apply`, `Read`, `SetOnline`,
   `SetCaption`) in `supla/src/channel_adapters.h`. A new kind also needs
   `ExtraChannelKind` and `KIND_BY_TYPE` in Python and the `kind` enum in
   `contracts/bridge-v2.schema.json` (a contract change, see below).
4. **Caption.** `ChannelCaption` in `supla/src/channel_adapters.cc` gives the
   default name `<device name> - <label>`. Add a Polish label to `kLabels`;
   otherwise the label is the function name without `features.` and with
   spaces for `_`.
5. **Panel.** The device screen shows every `features.*` function by itself.
   Add `feature.<name>` (and value labels, if any) to both
   the core dictionaries `gateway/panel/static/i18n/pl.json` and `en.json`.
6. **Tests.** Python: `tests/core/test_extra_channels.py`,
   `tests/core/test_channels_format3.py`; C++: `supla/tests/channel_adapters_test.cc`
   (run `u6_tests`); then `make cov-python cov-cpp` and `make e2e`.

<!-- section: panel-ui -->
## Change the panel UI

1. **No build step.** Edit `gateway/panel/static/` directly: `index.html`,
   `css/app.css`, `js/` (screens in `js/screens/`, components in
   `js/components/`, services in `js/services/`). Plain JavaScript with JSDoc
   types; `tsc --checkJs --strict` checks them.
2. **CSP.** The panel sends `default-src 'self'`: no inline `<script>`, no
   `style=` attributes, no `on*=` handlers, no `eval` or `new Function`.
3. **DOM.** Put data on the page only with `textContent` and `setAttribute`
   (the `h()` helper in `js/components/dom.js`); never `innerHTML`,
   `outerHTML`, `insertAdjacentHTML` or `document.write`.
   `tools/check_panel_js.py` (in `make lint`) enforces both rules.
4. **i18n.** Every new text key goes into Polish and English. The core
   dictionary `i18n/pl.json` / `i18n/en.json` is loaded at the start and holds
   what the eager modules (`app.js`, the shell, the Control, Status,
   login and help screens) use; the texts of a
   lazy screen go into its part `i18n/<lang>/<part>.json` (for example
   `i18n/pl/capture.json`), listed in `SCREEN_TEXTS` in `js/app.js` and loaded
   with the screen module, so the first load stays within its budget.
   `tests/panel_js/i18n.test.mjs` fails on a missing or empty key, a key in two
   files, or a literal key a module uses that its dictionaries do not have.
5. **Accessibility.** Labels for every control, visible focus, no
   information by colour only; `tests/panel_browser/test_accessibility.py`
   runs axe-core (zero `critical`/`serious`).
6. **Commands.** The panel controls devices only through the core API like
   SUPLA does, with confirmation; it never uses `raw_write`. Keep the rate
   limits in `gateway/panel/ratelimit.py`.
7. **Test.**

   ```bash
   make panel-js
   make panel-browser
   uv run --locked pytest tests/panel tests/test_runtime_panel.py -m "not browser" -q
   ```

   For a manual look, build the image and run it in a separate folder with
   `config/gateway.example.yaml` (simulated device `test-sim`, profile
   `test-sim-ac`) and `GATEWAY_TRANSPORT=fake`.

<!-- section: panel-language -->
## Add a panel language

1. **Row.** Add the language to `LANGUAGES` in
   `gateway/panel/static/js/services/languages.js`: code, its own name,
   locale and `complete: false`.
2. **Texts.** Copy `gateway/panel/static/i18n/en.json` to `<code>.json` and
   the files of `i18n/en/` to `i18n/<code>/`, then translate the values. Keep
   the keys and the `{placeholders}`. A key or a whole part file may be left
   out: the panel shows the English text. Never leave an English copy or an
   empty text for later; leave the key out.
3. **Complete.** With every key translated set `complete: true`; then the
   panel no longer loads the English texts, and the tests demand every key.
   A later new key then has to be added in this language too, or the row goes
   back to `false`.
4. **Check.** `make panel-js`, then look at each screen at 1280 and 390 px:
   long words are the usual problem. The header shows buttons for up to three
   languages and a list for more.

Not covered: the texts of the terminal commands and of capture sessions
(`gateway/diagnostics/messages.py`, English and Polish; other languages get
English) and right-to-left scripts, which the layout does not support.

<!-- section: contracts -->
## Change a contract

Keep every change backward compatible: add optional fields or new message
types, never rename, remove or change the meaning of an existing one.

| Contract | Files to change | Tests |
|---|---|---|
| C3 bridge v2 | `contracts/bridge-v2.schema.json`, a case in `contracts/bridge-cases/*.jsonl`, `docs/ipc-protocol.md` and `.pl.md` (section `msg-<type>` for a new type), `gateway/bridge.py`, `supla/src/bridge_client.*` | `tests/contract/`, `tests/core/test_bridge_v2.py`, `supla/tests/contract_cases_test.cc`, `make repo` |
| C4 panel API | `contracts/panel-openapi.yaml` (version `"1"`), `gateway/panel/routes.py`, `gateway/panel/api.py`, `docs/panel.md` and `.pl.md` | `tests/panel/test_api.py`, `make panel-browser` |
| C5 admin socket | `gateway/admin/server.py` (requests in the module docstring, `v` 1), `gateway/diagnostics/client.py`, `gateway/cli.py` | `tests/core/test_admin_socket.py`, `tests/diagnostics/` |
| C7 core API | `gateway/core/` (additive, like the panel extensions E1–E9) | `tests/core/test_core_api.py`, `tests/core/test_core_panel_extensions.py` |

Both sides of C3 run the same contract cases, so a case added for Python is
also checked in C++. `tools/check_doc_sections.py` requires a contract case
and a doc section for every C3 message type. Version 2 is the only bridge
version; a breaking change would need ADR 0004 to be revisited.

<!-- section: dependency -->
## Add a dependency

1. **Python.** `uv add <package>` (runtime) or `uv add --dev <package>`
   (tests and tools). Commit `pyproject.toml` and `uv.lock`.
2. **Notices.** Add a row to `THIRD_PARTY_NOTICES.md` with the exact locked
   version, the SPDX license and the source; `tools/check_notices.py` (in
   `make deps`) fails without it. For a new license, add its text to
   `LICENSES/` and check `docs/research/licensing.md` (the SUPLA binary is
   GPL-3.0-or-later when distributed).
3. **Image.** Runtime packages live under `/app/`, which the allow-list
   already covers. A file anywhere else needs a line in
   `tools/image-allowlist.txt`; `tools/check_image_files.py` (in
   `make image`) rejects any file not listed and always rejects keys, `.env`,
   test data and dev tools. `apt` packages in the `Dockerfile` must be pinned
   to a version (`tools/check_dockerfile_pins.py`).
4. **Panel tools** (dev only): `tools/panel-ci/package.json` and
   `package-lock.json` via `npm` in `NODE_IMAGE`; a notices row per package.
   Vendored static files are listed with SHA-256 in `VENDORED.json`.
5. **Check:** `make deps audit image`.

<!-- section: submodule -->
## Bump the supla-device submodule

1. Read the upstream changes (HVAC modes, channel API, Linux port).
2. Move the submodule:

   ```bash
   git -C third_party/supla-device fetch --tags
   git -C third_party/supla-device checkout <new tag>
   ```

3. Update `third_party/supla-device.version` (`tag=` and `sha=`) and the
   `supla-device` row of `THIRD_PARTY_NOTICES.md`.
4. `git add third_party/supla-device third_party/supla-device.version THIRD_PARTY_NOTICES.md`.
5. Check: `make check-online`, `make deps`, `make test`, then `make check`
   and `make test-slow`. If the library gains dry and fan modes, change only
   `supla/src/mode_map.cc` (limitation 1B in `docs/architecture.md`).

<!-- section: release -->
## Release an image

1. `make check` is green on a clean tree, CI on `main` is green.
2. `version` in `pyproject.toml` and a `## [X.Y.Z]` section in
   `CHANGELOG.md` describe the release (data format, SUPLA channels,
   rollback).
3. Tag the commit on `main` and push the tag:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

4. `.github/workflows/release.yml` first runs the checks and browser tests
   of `ci.yml`, then checks that the tag matches the version,
   is on `main` and has a changelog section. amd64 and arm64 are each built
   without cache on a runner of that architecture, tested with `make e2e`
   and pushed as `:0.1.0-amd64` and `:0.1.0-arm64`. When both passed,
   `ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:0.1.0` and `:latest` join them.
   Then `tools/prune_images.py` removes all but the four newest releases, and
   `tools/release_source.py` packs the source with the submodules; the job
   `source` adds it, with the changelog section, to the release on GitHub.
   The job summary shows the digest.
   `.github/workflows/download-stats.yml` is separate from releases: once a day
   `tools/download_stats.py` adds the downloads of the finished days to the
   branch `stats` (`downloads.csv`, a chart and a README; open the branch on
   GitHub to see them). GitHub itself shows only the last 30 days. It can be
   started by hand on the Actions page; GitHub may turn it off after 60 days
   without activity in the repository.
5. The first time only: on GitHub, package settings, set the package
   visibility to public (a new package is private).

Without publishing, `make image-export` still writes
`dist/gateway-<sha>.tar.gz` for a manual copy to the NAS. It has only
the architecture of the machine that built it.
