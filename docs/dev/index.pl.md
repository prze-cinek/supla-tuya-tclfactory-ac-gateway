# Dokumentacja programisty

Ta część służy do późniejszych zmian w bramce, z AI-DLC albo bez niego.
Opisuje układ repozytorium, procesy i ich kontrakty oraz odsyła do
szczegółowych dokumentów. Wersja angielska to `docs/dev/index.md` i ma te
same sekcje.

- `docs/dev/development.pl.md`: przygotowanie środowiska, `make check`,
  szybkie pętle testów, pokrycie.
- `docs/dev/how-to.pl.md`: przepisy na typowe zmiany.
- `docs/dev/rules.pl.md`: zasady, których nigdy nie wolno łamać.

<!-- section: repo-map -->
## Mapa repozytorium

| Ścieżka | Co tam jest |
|---|---|
| `gateway/` | rdzeń w Pythonie (pakiet `gateway`, polecenie `gateway`) |
| `gateway/cli.py` | wszystkie podpolecenia `gateway` (`run`, `health`, `status`, diagnostyka, `supla-identity`) |
| `gateway/runtime.py` | `gateway run`: sprawdzenie katalogu danych, start rdzenia, most, gniazdo administracyjne, plik zdrowia, nadzór procesu SUPLA (`SuplaSupervisor`) |
| `gateway/core/` | `CoreRuntime`, API rdzenia (kontrakt C7) dla mostu, gniazda administracyjnego i panelu. Każdy obszar ma swój plik (`history`, `readings`, `specs`, `settings`, `devices`, `profiles`, `pause`, `diagnostics`, `backups`); nowa metoda trafia do pliku swojego obszaru, nie do `runtime.py` |
| `gateway/bridge.py` | serwer mostu do procesu SUPLA (kontrakt C3 v2) |
| `gateway/admin/` | gniazdo administracyjne dla CLI (kontrakt C5) |
| `gateway/registry/` | `gateway.yaml` i `devices.panel.yaml`, zakresy kanałów i kanały dodatkowe w `/data/channels.json` |
| `gateway/secrets/` | sekrety ze zmiennych, `_FILE`, sekretów Dockera i zaszyfrowanego magazynu |
| `gateway/transport/` | transport Tuya LAN (TinyTuya), wyszukiwanie, `FakeTuyaTransport` |
| `gateway/profiles/` | biblioteka profili: wczytanie, reguła zapisywalności, nazwy |
| `gateway/state/` | StateSync: stan potwierdzony, komendy, paczki, wątek nadzorcy na urządzenie, watchdog |
| `gateway/diagnostics/` | diagnostyka CLI, silnik capture, anonimizacja, `propose-profile`, `validate-profile` |
| `gateway/observability/` | logi z redagowaniem, plik zdrowia, tablica stanu |
| `gateway/supla_identity.py` | `gateway supla-identity reset` z dziennikiem i odtwarzaniem |
| `gateway/panel/` | panel lokalny: serwer aiohttp, API C4, SSE, logowanie, CSRF, limity, TLS |
| `gateway/panel/static/` | interfejs panelu: czysty JavaScript z JSDoc, CSS, `i18n/pl.json` i `i18n/en.json` (rdzeń) z częściami ekranów ładowanych leniwie w `i18n/<język>/`, ikony; bez kroku budowania |
| `supla/src/` | proces SUPLA w C++ `supla-gateway` na `supla-device` (klient mostu, kanał HVAC, mapa trybów, adaptery kanałów dodatkowych, rejestr kanałów, magazyn tożsamości, strażnik startu) |
| `supla/tests/` | testy GoogleTest (`u1_`, `u5_`, `u6_`, wolne `u6slow_`) |
| `supla/CMakeLists.txt` | budowa C++ i cele testów |
| `contracts/` | schematy JSON i OpenAPI: `bridge-v2.schema.json` (C3), `bridge-cases/` (wspólne przypadki kontraktowe), `device-profile.schema.json` (C2), `gateway-config.schema.json` (C6), `panel-openapi.yaml` (C4) |
| `profiles/` | profile urządzeń (`AC-like-Fresh`, `AC-like-Teta`, `diagnostic-only`, `test-sim-ac`), kopiowane do obrazu |
| `tests/` | testy Pythona: `core/`, `diagnostics/`, `transport/`, `contract/`, `panel/`, `panel_js/` (node), `panel_browser/` (Playwright), `e2e/` (kontener) |
| `tools/` | kontrole repozytorium używane przez `make` (sekcje dokumentów, identyfikatory w badaniach, nazwy marek, pliki obrazu, licencje, przypięcia, JS panelu) i narzędzia pomiarowe |
| `third_party/` | przypięte submoduły (`supla-device`, `nlohmann-json`, `cxxopts`, `mqtt-c`, `googletest`) z plikami `<nazwa>.version` |
| `docs/adr/` | decyzje architektury 0001–0007 |
| `docs/research/` | notatki badawcze, w tym `dps-evidence-table.md` |
| `docs/next-steps/` | plany i notatki na później, np. termometr z pokoju i SupLAN |
| `docs/user/` | instrukcje dla użytkownika |
| `aidlc/` | lokalny zapis przebiegu AI-DLC, ignorowany przez git i poza repozytorium; nigdy nie commituj |
| `helpers/` | prywatne pliki badawcze autora z prawdziwymi kluczami; nigdy nie czytaj, nigdy nie commituj |

<!-- section: processes -->
## Procesy i kontrakty

```mermaid
flowchart LR
    tini["tini (PID 1)"] --> core["gateway run (rdzeń w Pythonie)"]
    core -->|proces potomny| supla["supla-gateway (C++)"]
    core <-->|"bridge.sock, C3 v2"| supla
    cli["CLI gateway"] <-->|"admin.sock, C5"| core
    panel["panel w rdzeniu, C4"] --> core
    core <-->|Tuya LAN| ac["klimatyzatory"]
    supla <-->|TLS| cloud["SUPLA Cloud"]
```

Wersja tekstowa: `tini` uruchamia `gateway run`. Rdzeń uruchamia
`supla-gateway` jako proces potomny i restartuje go zależnie od kodu
wyjścia. Rdzeń i proces SUPLA rozmawiają tylko przez
`/run/gateway/bridge.sock` (C3 v2, JSON Lines). CLI rozmawia z rdzeniem przez
`/run/gateway/admin.sock` (C5). Panel działa w procesie rdzenia i używa API
rdzenia (C7). Tylko rdzeń rozmawia z klimatyzatorami; tylko proces SUPLA
rozmawia z SUPLA Cloud.

| Kontrakt | Gdzie |
|---|---|
| C1 transport | `gateway/transport/base.py` |
| C2 profil urządzenia | `contracts/device-profile.schema.json`, ADR 0005 |
| C3 most v2 | `contracts/bridge-v2.schema.json`, `contracts/bridge-cases/`, `docs/ipc-protocol.pl.md`, ADR 0004 |
| C4 API panelu | `contracts/panel-openapi.yaml`, `docs/panel.pl.md` |
| C5 gniazdo administracyjne | `gateway/admin/server.py` (opis modułu) |
| C6 `gateway.yaml` | `contracts/gateway-config.schema.json` |
| C7 API rdzenia | `gateway/core/` |

Szczegóły: `docs/architecture.pl.md`, `docs/ipc-protocol.pl.md`,
`docs/panel.pl.md`, `docs/adr/index.md`.

<!-- section: data -->
## Stan w `/data`

| Ścieżka | Właściciel |
|---|---|
| `channels.json` (+ `.v1.bak`, `.v2.bak`) | zakresy kanałów, `subdevice_id`, kanały dodatkowe; nigdy nie nadpisywany, gdy jest nieczytelny |
| `supla/identity`, `supla/config.json`, `supla/channels-registered.json`, `supla/rejected`, `supla/blocked-reason`, `supla/identity-backup-*/` | proces SUPLA i `IdentityResetter` |
| `secrets/store.enc`, `secrets/store.key` | zaszyfrowane sekrety urządzeń z panelu |
| `config/devices.panel.yaml` | urządzenia dodane w panelu |
| `panel/jwt.key` | klucz sesji panelu |
| `diagnostics/` | zanonimizowane zrzuty i sesje capture |
| `logs/` | plik logu z rotacją |

Każdy plik jest zapisywany atomowo z prawami 0600; katalogi mają 0700;
właściciel to UID 10001. `/config/gateway.yaml` jest montowany tylko do
odczytu. Gniazda i `health.json` są w tmpfs `/run/gateway`.
