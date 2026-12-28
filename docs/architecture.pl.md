# Architektura bramki SUPLA dla klimatyzatorów

Ten dokument opisuje budowę bramki: procesy, komponenty, dane na wolumenie
oraz przepływ komendy i zmiany stanu. Opisuje stan po jednostce U6. Wersja
angielska to `docs/architecture.md`; ma te same sekcje w tej samej
kolejności. Decyzje i ich alternatywy są w `docs/adr/` (indeks:
`docs/adr/index.md`).

<!-- section: purpose -->
## Cel

Bramka łączy klimatyzatory mówiące protokołem Tuya LAN z SUPLA Cloud. Działa
jako jeden kontener Docker na hoście użytkownika (NAS albo mały komputer z
Linuksem), z klimatyzatorami rozmawia tylko w sieci lokalnej, a każdy
klimatyzator pokazuje w SUPLI jako podurządzenie z kanałem HVAC,
termometrem i kanałami dodatkowymi. Znaczenie punktów danych urządzenia
(DPS) pochodzi z profili urządzeń w `profiles/`; wartości niepotwierdzone na
urządzeniu zostają `UNVERIFIED` i tylko do odczytu.

<!-- section: processes -->
## Procesy

```mermaid
flowchart LR
    tini["tini (PID 1)"] --> core["gateway run (proces rdzenia, Python)"]
    core -->|proces potomny, stdout do logu| supla["supla-gateway (proces SUPLA, C++)"]
    core <-->|"bridge.sock (C3 v2)"| supla
    cli["CLI gateway (docker exec)"] <-->|"admin.sock (C5)"| core
    core <-->|Tuya LAN| ac["klimatyzatory"]
    supla <-->|TLS| cloud["SUPLA Cloud"]
```

Wersja tekstowa: `tini` jest procesem PID 1 i uruchamia `gateway run`,
proces rdzenia w Pythonie. Proces rdzenia uruchamia proces SUPLA
`supla-gateway` (C++ na `supla-device`) jako proces potomny, przekazuje jego
wyjście do własnego logu i uruchamia go ponownie z rosnącym odstępem, gdy się
zakończy. Oba procesy rozmawiają tylko przez Unix socket
`/run/gateway/bridge.sock` (kontrakt C3 w wersji 2,
`docs/ipc-protocol.pl.md`). CLI w tym samym kontenerze rozmawia z rdzeniem
przez `/run/gateway/admin.sock` (kontrakt C5). Z klimatyzatorami rozmawia
tylko rdzeń, z SUPLA Cloud tylko proces SUPLA.

Dlaczego dwa procesy w jednym kontenerze: ADR 0003. Dlaczego C++ dla SUPLI:
ADR 0002.

- Kontener działa jako UID i GID 10001, z `network_mode: host`.
- `SIGTERM` zatrzymuje rdzeń: socket administracyjny, rdzeń (komendy w toku
  dostają wyniki), potem proces SUPLA (`SIGTERM`, `SIGKILL` po czasie
  łaski), potem most.
- Healthcheck `gateway health` czyta `/run/gateway/health.json`, który rdzeń
  zapisuje co 5 s. Zgłasza błąd, gdy proces SUPLA jest w stanie `down` albo
  `blocked`, gdy jest w stanie `restarting` albo `paused` dłużej niż 30 s,
  albo gdy ponad 60 s po starcie przez ponad 30 s nie było sesji mostu.
  Odrzucona rejestracja w SUPLI go nie zmienia. Polecenie
  (`gateway/entry.py`, `gateway/healthcheck.py`) nie ładuje reszty bramki, bo
  Docker uruchamia je co 5 s.
- Kod wyjścia procesu SUPLA decyduje, co robi rdzeń: 0 po `SIGTERM`, 1
  restart z rosnącym odstępem (`down`), 3 restart od razu, bo zmienił się
  zestaw kanałów (`restarting`), 4 bez restartu (`blocked`, powód w
  `/data/supla/blocked-reason`). Szczegóły są w sekcji „Proces SUPLA (U6)”.

<!-- section: components -->
## Komponenty

| Komponent | Kod | Zadanie |
|---|---|---|
| DeviceRegistry | `gateway/registry/` | `gateway.yaml` i `devices.panel.yaml`, stałe zakresy kanałów, `SubDeviceId` i kanały dodatkowe w `channels.json` |
| SecretStore | `gateway/secrets/` | sekrety urządzeń ze zmiennych, plików, Docker secrets albo zaszyfrowanego magazynu |
| TuyaTransport | `gateway/transport/` | jedno połączenie na klimatyzator (TinyTuya); `FakeTuyaTransport` do testów i symulatora |
| DeviceProfiles | `gateway/profiles/`, `profiles/` | mapowanie DPS na model HVAC, dostęp dla każdej funkcji (`writable` tylko przy dowodzie poziomu 1–3) |
| StateSync | `gateway/state/` | stan potwierdzony, komendy i paczki, jeden wątek nadzorcy na urządzenie, strażnik zawieszeń, zdarzenia |
| CoreRuntime | `gateway/core/` | API rdzenia (C7), z którego korzystają most, socket administracyjny i później panel |
| GatewayBridge | `gateway/bridge.py` | serwer C3 v2: walidacja, handshake, `snapshot`, zdarzenia, komendy |
| SuplaGateway | `supla/src/` | proces SUPLA: `BridgeClient`, `StartupGuard`, `GatewayConfig`, `ChannelRegistry`, kanały HVAC (`GatewayHvac`, `ModeMap`, `CommandDeduper`), termometry, kanały dodatkowe (`switch`, `level`, `measurement`), magazyn tożsamości, połączenie z SUPLA Cloud |
| SuplaSupervisor, IdentityResetter | `gateway/runtime.py`, `gateway/supla_identity.py` | start, restart, `pause()`/`resume()` procesu SUPLA według kodu wyjścia; `gateway supla-identity reset` z dziennikiem i odtwarzaniem |
| Diagnostics | `gateway/diagnostics/` | CLI `gateway inspect`, `capture`, `propose-profile`, `validate-profile`, `status` |
| Observability | `gateway/observability/` | logi z redagowaniem, dziennik błędów, plik zdrowia, tablica statusu (status SUPLI) |
| Socket administracyjny | `gateway/admin/` | serwer C5 dla CLI |
| UpdateChecker | `gateway/updates.py` | raz dziennie najnowsza opublikowana wersja z ghcr.io (informacja dla panelu i SUPLA Cloud) |

Lokalny panel webowy (LocalPanel) dochodzi w jednostce U7.

```mermaid
flowchart TD
    Bridge[GatewayBridge] --> Core[CoreRuntime C7]
    Admin[Socket administracyjny C5] --> Core
    Core --> StateSync
    Core --> DeviceRegistry
    Core --> DeviceProfiles
    Core --> Observability
    DeviceRegistry --> SecretStore
    StateSync --> TuyaTransport
    StateSync --> DeviceProfiles
    SuplaGateway -->|C3 v2| Bridge
```

Wersja tekstowa: most i socket administracyjny używają tylko API rdzenia
(`CoreRuntime`, C7). Rdzeń zawiera StateSync, DeviceRegistry,
DeviceProfiles i Observability. DeviceRegistry rozwiązuje sekrety przez
SecretStore. StateSync wywołuje TuyaTransport i mapuje dane przez
DeviceProfiles. Proces SUPLA dociera do rdzenia tylko przez most. Graf nie
ma cykli: StateSync publikuje zdarzenia, a jego klienci je subskrybują
(ADR 0006).

<!-- section: data -->
## Dane na wolumenie

Wolumen `/data` (tryb 0700, właściciel 10001) zawiera:

| Plik | Zawartość | Właściciel |
|---|---|---|
| `channels.json` | format 3: dla każdego identyfikatora urządzenia zakres kanałów, `subdevice_id`, status (`active` albo `reserved`) i `extra_channels` (`funkcja -> {offset, kind}`) | DeviceRegistry |
| `channels.json.v1.bak`, `channels.json.v2.bak` | kopie starszych formatów zrobione przed migracją | DeviceRegistry |
| `supla/identity` | GUID i AUTHKEY urządzenia SUPLA, tworzone raz przy pierwszym starcie z `SUPLA_EMAIL` i `SUPLA_SERVER` | SuplaGateway |
| `supla/config.json` | konfiguracja SUPLA zapisywana przez bibliotekę i SUPLA Cloud, w tym harmonogram tygodniowy | SuplaGateway (`GatewayConfig`) |
| `supla/channels-registered.json` | kanały zarejestrowane w SUPLA Cloud; kanał, którego nie ma w `snapshot`, zostaje jako kanał offline | SuplaGateway (`ChannelRegistry`) |
| `supla/rejected`, `supla/blocked-reason` | znacznik odrzucenia (brak połączenia z SUPLA Cloud do resetu) i powód kodu wyjścia 4 | SuplaGateway |
| `supla/identity-backup-<czas>/` | stare pliki SUPLA po `gateway supla-identity reset`; nigdy nie są usuwane automatycznie | IdentityResetter |
| `secrets/store.enc`, `secrets/store.key` | zaszyfrowane sekrety urządzeń dodanych w panelu i klucz w trybie `keyfile` | SecretStore |
| `config/devices.panel.yaml` | urządzenia dodane w panelu (sekrety tylko jako odwołania) | DeviceRegistry |
| `diagnostics/` | zanonimizowane snapshoty i wyniki `capture` | Diagnostics |
| `logs/` | opcjonalny plik logu z rotacją | Observability |
| `profiles/` | profile zapisane z kreatora nowego urządzenia w panelu (S8), czytane razem z profilami z obrazu; identyfikator może wystąpić tylko raz | Rdzeń (`save_profile`), DeviceProfiles |
| `history.sqlite3` (z `-wal`, `-shm`) | historia do wykresu w panelu: jedna próbka na urządzenie na minutę (temperatura w pomieszczeniu i zadana, wilgotność, zasilanie, tryb) i jeden wiersz na okno pomiaru energii (2 minuty, sekundy i Wh), SQLite `WITHOUT ROWID` z kluczem urządzenie i czas; trzymana `GATEWAY_HISTORY_DAYS` dni (90) i najwyżej `GATEWAY_HISTORY_MAX_MB` (100); uszkodzony plik trafia do `history.sqlite3.broken`; tabela `events` to dziennik urządzenia (zmiany DP, zmiany stanu, komendy, zmiany połączenia; 7 dni) | Rdzeń (`gateway/history.py`, `gateway/journal.py`) |
| `energy.json` | zużycie energii urządzeń w Wh na dzień (400 dni) i ostatnie okno pomiaru, dla profili z `profile.energy`; zapis najwyżej co 10 minut i przy zatrzymaniu; uszkodzony plik trafia do `energy.json.broken` | rdzeń (`gateway/energy.py`) |
| `thermostat.json` | faza każdego termostatu pokojowego (pracuje, czeka, wstrzymany), od kiedy i co zostało wysłane; istnieje tylko, gdy termostat działa, nigdy nie trafia do kopii | Rdzeń (`gateway/thermostat.py`) |
| `held-settings.json` | ustawienia zmienione przy wyłączonym urządzeniu, do zapisania po jego włączeniu; istnieje tylko, gdy coś czeka, nigdy nie trafia do kopii | Rdzeń (`gateway/held.py`) |
| `device-settings.json`, `device-images/<id>[.off].<png\|jpg\|svg>` | nazwy nadane w panelu urządzeniom z `gateway.yaml` (plik jest tylko do odczytu) i zdjęcia urządzeń; uszkodzony plik trafia do `device-settings.json.broken`, a ustawienia zaczynają się od nowa; usunięte urządzenie traci nazwę i zdjęcie | Rdzeń (`gateway/device_settings.py`, `gateway/media.py`) |

Każdy plik jest zapisywany atomowo (plik tymczasowy, `fsync`, `rename`) w
trybie 0600; `/data/supla` ma tryb 0700. `/config/gateway.yaml` jest
montowany tylko do odczytu. Sekrety
urządzeń nigdy nie trafiają do `gateway.yaml`, logów, mostu ani obrazu.

<!-- section: channels -->
## Numery kanałów

Każdy identyfikator urządzenia dostaje stały zakres numerów kanałów SUPLA
(domyślnie 16) i stały `SubDeviceId` (ADR 0001). W zakresie:

| Przesunięcie | Kanał |
|---|---|
| 0 | kanał HVAC |
| 1 | termometr (termometr główny kanału HVAC) |
| 2 | `fan_speed` (zarezerwowane) |
| 3 | `swing` (zarezerwowane) |
| od 4 | `features.*`, najmniejsze nigdy nieużyte przesunięcie, nowe funkcje alfabetycznie |

Przydzielony numer nigdy nie zmienia rodzaju i nigdy nie jest usuwany:
SUPLA Cloud zgłasza konflikt kanałów, gdy kanał znika albo zmienia typ.
Funkcja, która zniknęła, zostaje jako kanał nieaktywny (ADR 0007).
Wyłączone albo usunięte urządzenie zachowuje zakres jako `reserved`.

<!-- section: flow-state -->
## Przepływ zmiany stanu

```mermaid
sequenceDiagram
    participant AC as klimatyzator
    participant T as TuyaTransport (watek nadzorcy)
    participant S as StateSync
    participant B as GatewayBridge
    participant P as proces SUPLA
    participant C as SUPLA Cloud
    AC->>T: raport DPS albo odczyt
    T->>S: surowe DPS (call_soon_threadsafe)
    S->>S: mapowanie profilem, porownanie z ostatnio opublikowanym stanem
    S-->>B: zdarzenie StateUpdate
    B->>P: state_update (v 2)
    P->>C: wartosci kanalow
```

Wersja tekstowa: wątek nadzorcy urządzenia dostaje raport DPS albo odczytuje
stan. Surowe DPS trafiają do pętli asyncio. StateSync mapuje je profilem na
model HVAC i publikuje `StateUpdate` tylko wtedy, gdy stan potwierdzony różni
się od ostatnio opublikowanego (po ponownym połączeniu zawsze). Most wysyła
`state_update` do każdej połączonej sesji, a proces SUPLA ustawia wartości
kanałów w SUPLA Cloud. Zmiana pilotem albo w aplikacji w telefonie idzie tą
samą drogą i nigdy nie staje się komendą (brak pętli).

<!-- section: flow-command -->
## Przepływ komendy

```mermaid
sequenceDiagram
    participant C as SUPLA Cloud
    participant P as proces SUPLA
    participant B as GatewayBridge
    participant S as StateSync
    participant T as TuyaTransport (watek nadzorcy)
    C->>P: nowa wartosc kanalu
    P->>B: command (command_id, changes)
    B->>S: submit_command
    S->>S: sprawdzenie, paczka (300 ms ciszy, najwyzej 1 s)
    S->>T: zapis DPS
    T->>S: odczyt potwierdzajacy
    S-->>B: wynik i StateUpdate
    B->>P: command_result, state_update
```

Wersja tekstowa: SUPLA Cloud wysyła nową wartość do procesu SUPLA, a ten
wysyła `command` z unikalnym `command_id`. Most sprawdza linię i wywołuje
`submit_command`. StateSync sprawdza komendę (znane urządzenie, funkcja z
potwierdzonym zapisem, poprawna wartość) i dokłada ją do zbieranej paczki
urządzenia; paczka zamyka się po 300 ms ciszy albo 1 s po pierwszej
komendzie. Wątek nadzorcy zapisuje DPS, a potem ponownie odczytuje stan.
Komendę kończy tylko stan potwierdzony: `command_result` ze statusem
`confirmed`, `superseded`, `timeout` albo innym, i `state_update`. Bez
potwierdzenia w czasie `command_confirm_s` wynik to `timeout`, a zapis tej
paczki, który wciąż czeka w kolejce nadzorcy, jest porzucany, więc
urządzenie nigdy nie dostaje zmiany zgłoszonej już jako nieudana.

<!-- section: supla-process -->
## Proces SUPLA (U6)

```mermaid
flowchart TD
    start["start supla-gateway (umask 077)"] --> guard["StartupGuard"]
    guard -->|"dziennik resetu, uszkodzona lub zgubiona tożsamość, uszkodzony rejestr"| blocked["kod wyjścia 4 (blocked)"]
    guard -->|"znacznik rejected"| offline["kanały, bez SUPLA Cloud"]
    guard -->|gotowe| config["GatewayConfig.init()"]
    config --> snapshot["kanały ze snapshot i z rejestru"]
    snapshot --> cloud["StartCloud: begin() z SUPLA_EMAIL i SUPLA_SERVER"]
    cloud -->|"zmiana zestawu kanałów, okno 5 s"| restart["commit(), kod wyjścia 3"]
```

Wersja tekstowa: przy starcie proces SUPLA ustawia `umask 077` i uruchamia
`StartupGuard`. Pozostały dziennik resetu, uszkodzona tożsamość, brak
tożsamości mimo kanałów w rejestrze albo
uszkodzony rejestr kanałów zapisują `blocked-reason` i kończą proces kodem
wyjścia 4; rdzeń nie uruchamia go wtedy ponownie (`blocked`), a kontener
staje się `unhealthy` bez pętli restartów. Znacznik odrzucenia trzyma proces
z dala od SUPLA Cloud. W pozostałych przypadkach `GatewayConfig` raz czyta
`/data/supla/config.json`, kanały powstają ze `snapshot` mostu i z rejestru
kanałów, i dopiero wtedy `StartCloud` woła `begin()`. Zmiana zestawu kanałów
(nowe urządzenie, nowy kanał dodatkowy) czeka 5 s, zapisuje konfigurację
przez `commit()` i kończy się kodem wyjścia 3; rdzeń od razu uruchamia
proces ponownie.

- **Tożsamość.** Nowa tożsamość powstaje tylko wtedy, gdy ustawione są obie
  zmienne `SUPLA_EMAIL` i `SUPLA_SERVER` (jak w U1); log pokazuje wtedy
  `.../supla/identity: new identity created`. Bez nich plik tożsamości nie
  powstaje, a proces się nie łączy. Istniejący plik jest wczytywany, a jego
  wartości od razu trafiają do redagowania.
- **Stałe wartości połączenia.** `GatewayConfig` zawsze używa portu 2016 z
  TLS (`security_level` 0) i protokołu SUPLA; GUID, AUTHKEY, e-mail i serwer
  nigdy nie pochodzą z `config.json`.
- **Kanały.** Kanał HVAC z funkcją `HVAC_THERMOSTAT_HEAT_COOL` (`cool` ->
  `COOL`, `heat` -> `HEAT`, `auto` -> `HEAT_COOL`), termometr i kanały
  dodatkowe według rodzaju: `switch` (`VirtualRelay`), `level`
  (`GatewayDimmer`), `measurement` (`VirtualHygroMeter`). Każdy kanał
  pokazuje tylko stan potwierdzony; niepotwierdzona zmiana w SUPLI wraca.
  Kanał, który zna SUPLA Cloud, a którego nie ma już w `snapshot`, zostaje
  jako kanał offline.
- **Odrzucenie i reset.** Gdy SUPLA Cloud odrzuci bramkę, proces zapisuje
  `/data/supla/rejected` i przestaje się łączyć, także po restarcie.
  `gateway supla-identity reset --confirm <gateway.name>` (C5) wstrzymuje
  proces SUPLA, przenosi `config.json`, `channels-registered.json`,
  `rejected` i `identity` do `identity-backup-<czas>/` z dziennikiem i
  wznawia go z nową tożsamością. Odmowy: `confirm_mismatch`,
  `supla_not_rejected`, `device_busy`, `reset_timeout`, `io_error`.
- **Strefa czasowa.** Harmonogram tygodniowy używa czasu lokalnego kontenera
  (`TZ`, `Europe/Warsaw` w `docker-compose.yml`); obraz nie ma `ENV TZ`.

<!-- section: supla-limits -->
## Zasada harmonogramu i ograniczenie trybów

- **Zasada harmonogramu (decyzja 2B).** Gdy kanał HVAC jest w trybie
  harmonogramu, program wygrywa ze zmianami z pilota i aplikacji producenta:
  proces wysyła komendę przywracającą program, najwyżej raz na 60 s na
  urządzenie, a jeden punkt programu daje najwyżej jedną komendę. Żeby pilot
  znowu wygrywał, przełącz kanał w aplikacji SUPLA na tryb ręczny. W trybie
  ręcznym wygrywa stan potwierdzony.
- **Ograniczenie 1B.** `supla-device` v26.12 nie obsługuje trybów `dry` i
  `fan`. Gdy klimatyzator potwierdzi jeden z nich, kanał HVAC pokazuje `OFF`,
  choć urządzenie działa. Ten `OFF` nie wysyła komendy (`shadow_off`).
  Wyłączenie urządzenia z aplikacji SUPLA nie jest wtedy możliwe jednym
  krokiem, bo kanał już pokazuje `OFF`. Obejście: wybierz w aplikacji tryb
  (np. `COOL`), potem `OFF`, albo wyłącz urządzenie pilotem lub jego
  panelem. `gateway status` pokazuje to ograniczenie.
- W trybie harmonogramu potwierdzony `dry`/`fan` z pilota wygrywa z
  programem, aż urządzenie wróci do trybu obsługiwanego przez SUPLĘ; nowy
  punkt programu z `OFF` nadal wyłącza urządzenie.
- Całe mapowanie trybów jest w jednym miejscu (`ModeMap`), więc `DRY` i
  `FAN_ONLY` da się włączyć jedną zmianą, gdy biblioteka zacznie je
  obsługiwać. Działanie na prawdziwym klimatyzatorze jest `UNVERIFIED`
  (`REQUIRES_PHYSICAL_DEVICE`).

<!-- section: isolation -->
## Izolacja awarii

- Każde urządzenie ma własny wątek nadzorcy, kolejkę, instancję transportu,
  odstępy ponownego łączenia i strażnika zawieszeń. Zawieszony albo
  uszkodzony klimatyzator nie opóźnia pozostałych.
- Każda komenda z mostu działa we własnym zadaniu.
- Urządzenie z błędem konfiguracji, brakującym profilem albo nieznanym
  sekretem dostaje `config_error`; pozostałe urządzenia startują.
- Awaria procesu SUPLA nie zatrzymuje rdzenia; rdzeń uruchamia go ponownie z
  rosnącym odstępem (kod wyjścia 1) albo od razu (kod wyjścia 3). Kod 4 nie
  daje restartu: stan na dysku wymaga człowieka. Zerwane połączenie mostu kończy się nowym `snapshot` po
  ponownym połączeniu.
- `channels.json`, którego nie da się odczytać albo który ma nieznany format,
  nigdy nie jest nadpisywany; żadne urządzenie nie startuje, dopóki plik nie
  zostanie poprawiony albo przywrócony.

<!-- section: security -->
## Bezpieczeństwo

- Sekrety (`local_key`, GUID, AUTHKEY, hasła) nigdy nie trafiają do logów;
  każda linia logu i wyjście procesu SUPLA przechodzą przez redagowanie.
- Proces SUPLA dostaje tylko dozwoloną listę zmiennych środowiskowych.
- Sockety mają tryb 0600 w katalogu 0700; most sprawdza każdą linię
  przychodzącą (rozmiar, JSON, typ, wersja, schemat).
- Zapis do urządzenia jest dozwolony tylko dla funkcji z dowodem poziomu 1–3
  (odczyt z urządzenia, schemat urządzenia, zmiana potwierdzona na
  urządzeniu).
- Obraz nie zawiera danych testowych, przypadków kontraktowych, pakietów
  deweloperskich ani plików z `helpers/`; sprawdza to
  `tools/check_image_files.py`.

<!-- section: build -->
## Budowa i bramka jakości

Obraz powstaje etapami: `builder-cpp` buduje `supla-gateway` CMake z
przypiętych submodułów, `builder-python` instaluje pakiety produkcyjne przez
`uv`, a `runtime` zawiera tylko to, co działa. `make check` to bramka lokalna
i w CI: kontrole repozytorium (w tym `tools/check_doc_sections.py` dla tej
pary dokumentów), lint, typy, zależności, sekrety, podatności, testy z
pokryciem linii co najmniej 80% osobno dla Pythona i C++, obraz, test
end-to-end w kontenerze i raport zasobów.

<!-- section: adr -->
## Decyzje

| ADR | Decyzja |
|---|---|
| [0001](adr/0001-supla-device-model.md) | jedno urządzenie SUPLA, klimatyzatory jako podurządzenia, stałe zakresy kanałów |
| [0002](adr/0002-supla-integration-language.md) | proces SUPLA w C++ na `supla-device` |
| [0003](adr/0003-process-architecture.md) | dwa procesy w jednym kontenerze, rdzeń nadzoruje proces SUPLA |
| [0004](adr/0004-ipc-protocol.md) | Unix socket z JSON Lines, tylko wersja 2, wspólne przypadki kontraktowe |
| [0005](adr/0005-device-profile-format.md) | profile urządzeń jako pliki YAML z poziomami dowodu |
| [0006](adr/0006-state-synchronization.md) | stan potwierdzony jako jedyna prawda, paczki komend, zdarzenia |
| [0007](adr/0007-channel-identity.md) | stałe kanały dodatkowe, które nigdy się nie zmieniają ani nie znikają |
