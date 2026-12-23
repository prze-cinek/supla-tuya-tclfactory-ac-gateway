# Developer documentation

This part is for changing the gateway later, with or without AI-DLC. It maps
the repository, the processes and their contracts, and links the detailed
documents. The Polish version is `docs/dev/index.pl.md` and has the same
sections.

- `docs/dev/development.md`: setup, `make check`, fast test loops, coverage.
- `docs/dev/how-to.md`: recipes for the usual changes.
- `docs/dev/rules.md`: the rules that must never be broken.

<!-- section: repo-map -->
## Map of the repository

| Path | What lives there |
|---|---|
| `gateway/` | Python core (package `gateway`, command `gateway`) |
| `gateway/cli.py` | all `gateway` subcommands (`run`, `health`, `status`, diagnostics, `supla-identity`) |
| `gateway/runtime.py` | `gateway run`: data-dir check, core start, bridge, admin socket, health file, SUPLA process supervision (`SuplaSupervisor`) |
| `gateway/core/` | `CoreRuntime`, the core API (contract C7) used by the bridge, the admin socket and the panel. One file per area (`history`, `readings`, `specs`, `settings`, `devices`, `profiles`, `pause`, `diagnostics`, `backups`); a new method goes to the file of its area, not to `runtime.py` |
| `gateway/bridge.py` | bridge server to the SUPLA process (contract C3 v2) |
| `gateway/admin/` | admin socket for the CLI (contract C5) |
| `gateway/registry/` | `gateway.yaml` and `devices.panel.yaml`, channel ranges and extra channels in `/data/channels.json` |
| `gateway/secrets/` | secrets from variables, `_FILE`, Docker secrets, encrypted store |
| `gateway/transport/` | Tuya LAN transport (TinyTuya), discovery, `FakeTuyaTransport` |
| `gateway/profiles/` | profile library: loading, the writable rule, names |
| `gateway/state/` | StateSync: confirmed state, commands, batches, supervisor thread per device, watchdog |
| `gateway/diagnostics/` | CLI diagnostics, capture engine, anonymisation, `propose-profile`, `validate-profile` |
| `gateway/observability/` | logs with redaction, health file, status board |
| `gateway/supla_identity.py` | `gateway supla-identity reset` with journal and recovery |
| `gateway/panel/` | local panel: aiohttp server, API C4, SSE, auth, CSRF, rate limits, TLS |
| `gateway/panel/static/` | panel UI: plain JavaScript with JSDoc, CSS, `i18n/pl.json` and `i18n/en.json` (core) with the lazy screens' parts in `i18n/<lang>/`, icons; no build step |
| `supla/src/` | C++ SUPLA process `supla-gateway` on `supla-device` (bridge client, HVAC channel, mode map, extra channel adapters, channel registry, identity store, startup guard) |
| `supla/tests/` | GoogleTest tests (`u1_`, `u5_`, `u6_`, slow `u6slow_`) |
| `supla/CMakeLists.txt` | C++ build and test targets |
| `contracts/` | JSON schemas and OpenAPI: `bridge-v2.schema.json` (C3), `bridge-cases/` (shared contract cases), `device-profile.schema.json` (C2), `gateway-config.schema.json` (C6), `panel-openapi.yaml` (C4) |
| `profiles/` | device profiles (`AC-like-Fresh`, `AC-like-Teta`, `diagnostic-only`, `test-sim-ac`), copied into the image |
| `tests/` | Python tests: `core/`, `diagnostics/`, `transport/`, `contract/`, `panel/`, `panel_js/` (node), `panel_browser/` (Playwright), `e2e/` (container) |
| `tools/` | repository checks used by `make` (doc sections, research ids, brand names, image files, notices, pins, panel JS) and measurement tools |
| `third_party/` | pinned submodules (`supla-device`, `nlohmann-json`, `cxxopts`, `mqtt-c`, `googletest`) with `<name>.version` files |
| `docs/adr/` | architecture decisions 0001–0007 |
| `docs/research/` | research notes, including `dps-evidence-table.md` |
| `docs/next-steps/` | plans and notes for later (in Polish), e.g. a room thermometer and SupLAN |
| `docs/user/` | user guides |
| `aidlc/` | local AI-DLC workflow record, ignored by git and not in the repository; never commit |
| `helpers/` | the author's private research files with real keys; never read, never commit |

<!-- section: processes -->
## Processes and contracts

```mermaid
flowchart LR
    tini["tini (PID 1)"] --> core["gateway run (Python core)"]
    core -->|child| supla["supla-gateway (C++)"]
    core <-->|"bridge.sock, C3 v2"| supla
    cli["gateway CLI"] <-->|"admin.sock, C5"| core
    panel["panel in the core, C4"] --> core
    core <-->|Tuya LAN| ac["air conditioners"]
    supla <-->|TLS| cloud["SUPLA Cloud"]
```

Text version: `tini` starts `gateway run`. The core starts `supla-gateway`
as a child and restarts it by exit code. Core and SUPLA process talk only
through `/run/gateway/bridge.sock` (C3 v2, JSON Lines). The CLI talks to the
core through `/run/gateway/admin.sock` (C5). The panel runs in the core
process and uses the core API (C7). Only the core talks to the air
conditioners; only the SUPLA process talks to SUPLA Cloud.

| Contract | Where |
|---|---|
| C1 transport | `gateway/transport/base.py` |
| C2 device profile | `contracts/device-profile.schema.json`, ADR 0005 |
| C3 bridge v2 | `contracts/bridge-v2.schema.json`, `contracts/bridge-cases/`, `docs/ipc-protocol.md`, ADR 0004 |
| C4 panel API | `contracts/panel-openapi.yaml`, `docs/panel.md` |
| C5 admin socket | `gateway/admin/server.py` (module docstring) |
| C6 `gateway.yaml` | `contracts/gateway-config.schema.json` |
| C7 core API | `gateway/core/` |

Details: `docs/architecture.md`, `docs/ipc-protocol.md`, `docs/panel.md`,
`docs/adr/index.md`.

<!-- section: data -->
## State on `/data`

| Path | Owner |
|---|---|
| `channels.json` (+ `.v1.bak`, `.v2.bak`) | channel ranges, `subdevice_id`, extra channels; never overwritten when unreadable |
| `supla/identity`, `supla/config.json`, `supla/channels-registered.json`, `supla/rejected`, `supla/blocked-reason`, `supla/identity-backup-*/` | SUPLA process and `IdentityResetter` |
| `secrets/store.enc`, `secrets/store.key` | encrypted secrets of panel devices |
| `config/devices.panel.yaml` | devices added in the panel |
| `panel/jwt.key` | panel session key |
| `diagnostics/` | anonymised snapshots and captures |
| `logs/` | rotated log file |

Every file is written atomically with mode 0600; directories have 0700;
owner is UID 10001. `/config/gateway.yaml` is mounted read-only. Runtime
sockets and `health.json` live in the tmpfs `/run/gateway`.
