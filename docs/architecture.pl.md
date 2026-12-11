# Architektura bramki SUPLA dla klimatyzatorów

Ten dokument opisuje budowę bramki: procesy, komponenty, dane na wolumenie
oraz przepływ komendy i zmiany stanu. Opisuje stan po jednostce U5. Wersja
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
  zapisuje co 5 s. Zgłasza błąd, gdy proces SUPLA nie działa albo gdy ponad
  60 s po starcie przez ponad 30 s nie było sesji mostu. Odrzucona
  rejestracja w SUPLI go nie zmienia.

<!-- section: components -->
## Komponenty

| Komponent | Kod | Zadanie |
|---|---|---|
| DeviceRegistry | `gateway/registry/` | `gateway.yaml` i `devices.panel.yaml`, stałe zakresy kanałów, `SubDeviceId` i kanały dodatkowe w `channels.json` |
| SecretStore | `gateway/secrets/` | sekrety urządzeń ze zmiennych, plików, Docker secrets albo zaszyfrowanego magazynu |
| TuyaTransport | `gateway/transport/` | jedno połączenie na klimatyzator (TinyTuya); `FakeTuyaTransport` do testów i symulatora |
| DeviceProfiles | `gateway/profiles/`, `profiles/` | mapowanie DPS na model HVAC, dostęp dla każdej funkcji (`writable` tylko przy dowodzie poziomu 1–3) |
| StateSync | `gateway/state/` | stan potwierdzony, komendy i paczki, jeden wątek nadzorcy na urządzenie, strażnik zawieszeń, zdarzenia |
| CoreRuntime | `gateway/core.py` | API rdzenia (C7), z którego korzystają most, socket administracyjny i później panel |
| GatewayBridge | `gateway/bridge.py` | serwer C3 v2: walidacja, handshake, `snapshot`, zdarzenia, komendy |
| SuplaGateway | `supla/src/` | proces SUPLA: `BridgeClient`, kanały HVAC i termometry, magazyn tożsamości, połączenie z SUPLA Cloud |
| Diagnostics | `gateway/diagnostics/` | CLI `gateway inspect`, `capture`, `propose-profile`, `validate-profile`, `status` |
| Observability | `gateway/observability/` | logi z redagowaniem, dziennik błędów, plik zdrowia, tablica statusu (status SUPLI) |
| Socket administracyjny | `gateway/admin/` | serwer C5 dla CLI |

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
| `supla/identity` | GUID i AUTHKEY urządzenia SUPLA | SuplaGateway |
| `secrets/store.enc`, `secrets/store.key` | zaszyfrowane sekrety urządzeń dodanych w panelu i klucz w trybie `keyfile` | SecretStore |
| `config/devices.panel.yaml` | urządzenia dodane w panelu (sekrety tylko jako odwołania) | DeviceRegistry |
| `diagnostics/` | zanonimizowane snapshoty i wyniki `capture` | Diagnostics |
| `logs/` | opcjonalny plik logu z rotacją | Observability |

Każdy plik jest zapisywany atomowo (plik tymczasowy, `fsync`, `rename`) w
trybie 0600. `/config/gateway.yaml` jest montowany tylko do odczytu. Sekrety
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
potwierdzenia w czasie `command_confirm_s` wynik to `timeout`.

<!-- section: isolation -->
## Izolacja awarii

- Każde urządzenie ma własny wątek nadzorcy, kolejkę, instancję transportu,
  odstępy ponownego łączenia i strażnika zawieszeń. Zawieszony albo
  uszkodzony klimatyzator nie opóźnia pozostałych.
- Każda komenda z mostu działa we własnym zadaniu.
- Urządzenie z błędem konfiguracji, brakującym profilem albo nieznanym
  sekretem dostaje `config_error`; pozostałe urządzenia startują.
- Awaria procesu SUPLA nie zatrzymuje rdzenia; rdzeń uruchamia go ponownie z
  rosnącym odstępem. Zerwane połączenie mostu kończy się nowym `snapshot` po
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
