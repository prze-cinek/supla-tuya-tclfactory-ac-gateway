# Protokół GatewayBridge (kontrakt C3, wersja 2)

Ten dokument opisuje wiadomości między procesem rdzenia (Python,
`gateway/bridge.py`) a procesem SUPLA (C++, `supla/src/bridge_client.cc`).
Schemat do odczytu maszynowego to `contracts/bridge-v2.schema.json`, a
wspólne przypadki kontraktowe są w `contracts/bridge-cases/`. Wersja
angielska to `docs/ipc-protocol.md`; ma te same sekcje w tej samej kolejności.

Pojęcia: **bramka** to proces rdzenia, **proces SUPLA** to binarka
`supla-gateway`, **sesja** to jedno połączenie przez socket.

<!-- section: overview -->
## Przegląd

Proces SUPLA jest procesem potomnym procesu rdzenia w tym samym kontenerze
(ADR 0003). Nie wie nic o Tuya: dostaje od bramki listę urządzeń, ich stałe
numery kanałów i stan potwierdzony, a odsyła komendy z SUPLA Cloud i stan
swojego połączenia. Bramka jest jedynym źródłem prawdy o stanie urządzeń
(ADR 0006).

| Kierunek | Wiadomości |
|---|---|
| proces SUPLA do bramki | `hello`, `heartbeat`, `command`, `supla_status`, `schedule`, `check_update`, `room_reading` |
| bramka do procesu SUPLA | `welcome`, `heartbeat`, `snapshot`, `device_added`, `device_removed`, `state_update`, `command_result`, `update_info`, `room_sensors`, `error` |

<!-- section: transport -->
## Transport i ramka

- Unix domain socket `/run/gateway/bridge.sock` (proces SUPLA dostaje ścieżkę
  w `GATEWAY_BRIDGE_SOCKET`). Plik socketu ma tryb 0600 przed `listen` i
  należy do użytkownika kontenera (UID 10001); `/run/gateway` to tmpfs z
  trybem 0700.
- JSON Lines: jeden obiekt JSON w UTF-8 na linię, zakończony `\n`.
- Najwyżej 64 KiB (65 536 bajtów) na linię, bez znaku nowej linii.
- Obie strony ignorują nieznane pola. Nowe pola opcjonalne można dodać bez
  nowej wersji.
- Może być otwartych kilka sesji naraz (proces SUPLA i w testach klient
  testowy). Zdarzenia trafiają do każdej sesji po handshake, a
  `command_result` tylko do sesji, która wysłała komendę.

<!-- section: versioning -->
## Wersja i handshake

Wersja 2 jest jedyną wersją obu stron (ADR 0004). Wersja 1 (U1–U4) została
usunięta razem z `contracts/bridge-v1.schema.json`.

1. Proces SUPLA łączy się i wysyła `hello` z `supported_versions: [2]`.
2. Bramka odpowiada `welcome` z `version: 2` i limitami czasu, potem
   `snapshot`.
3. Od tej chwili każda wiadomość obu stron ma `v: 2`.

Reguły:

- `hello` bez 2 w `supported_versions` dostaje `error` `unsupported_version`,
  a bramka po wysłaniu błędu zamyka połączenie.
- Po handshake wiadomość z `v` innym niż 2 dostaje `error`
  `unsupported_version`; połączenie trwa.
- Przed `hello` bramka przyjmuje tylko `hello`. Każda inna wiadomość dostaje
  `error` `unknown_type`, a sesja dalej czeka na `hello`.
- Bez `hello` przez `heartbeat_timeout_s` (domyślnie 15 s) bramka zamyka
  połączenie.

<!-- section: validation -->
## Kolejność sprawdzania linii przychodzących

Bramka sprawdza każdą linię przychodzącą w tej kolejności i zatrzymuje się na
pierwszym problemie. Każdy problem dostaje jeden `error`; połączenie trwa
(poza opisanym wyżej `hello` bez wersji 2), a do rdzenia trafia tylko
poprawna wiadomość.

| Krok | Problem | `error.code` |
|---|---|---|
| 1 | linia dłuższa niż 64 KiB | `message_too_large` |
| 2 | nie JSON albo nie obiekt JSON | `malformed_json` |
| 3 | nieznany `type`, typ, którego proces SUPLA nie wysyła, albo coś innego niż `hello` przed handshake | `unknown_type` |
| 4 | `v` inne niż 2 (po handshake) | `unsupported_version` |
| 5 | wiadomość niezgodna ze swoją definicją w schemacie (także `hello`) | `malformed_json` |
| 6 | `command` dla urządzenia, którego nie ma w konfiguracji | `unknown_device` |

`hello` niezgodne ze schematem dostaje `malformed_json`, a sesja dalej czeka
na poprawne `hello`. Walidatory powstają raz na typ wiadomości. Wiadomości
wychodzące są sprawdzane schematem w testach, nie w czasie pracy.

<!-- section: session -->
## Cykl życia sesji

```mermaid
stateDiagram-v2
    [*] --> Connected: accept
    Connected --> Ready: hello v2 / welcome + snapshot
    Connected --> Closed: hello bez v2 / unsupported_version
    Connected --> Closed: brak hello 15 s albo EOF
    Connected --> Connected: inna wiadomosc albo zla linia / error
    Ready --> Ready: heartbeat, command, supla_status, schedule, check_update, room_reading, zla linia / error
    Ready --> Closed: brak heartbeatu 15 s albo EOF
    Closed --> [*]
```

Wersja tekstowa: po `accept` sesja czeka na `hello`. Inne wiadomości i złe
linie przed `hello` dostają `error`, a sesja dalej czeka. `hello` z wersją 2
przenosi sesję do stanu gotowości (`welcome`, potem `snapshot`); `hello` bez
wersji 2 kończy się błędem i zamknięciem sesji. Brak `hello` albo heartbeatu
przez `heartbeat_timeout_s` albo zamknięcie socketu przez drugą stronę kończy
sesję. Proces SUPLA łączy się wtedy ponownie (odstęp od 0,5 s do 10 s) i
dostaje nowy `snapshot`.

<!-- section: shared-types -->
## Typy wspólne

Te definicje są w `$defs` schematu i są wspólne z API rdzenia (C7) i statusem
CLI (C5).

- `HvacState`: `power` (boolean), `mode` (tekst, otwarta lista: `cool`,
  `heat`, `dry`, `fan`, `auto`), `target_temperature` (liczba, zawsze °C),
  `current_temperature` (liczba albo null), `fan_speed` (tekst albo null) i
  `swing` (tekst, boolean dla funkcji profilu typu tak/nie (U6) albo null;
  wartości z profilu), `features` (obiekt z wartościami boolean, tekst
  albo liczba, jeden klucz na funkcję dodatkową). W komendzie każde pole jest
  opcjonalne. Odbiorca, który nie zna wartości `mode`, pokazuje tryb jako
  nieznany i nie odrzuca wiadomości.
- `ConnectionState`: `online`, `offline`, `connecting`, `config_error`,
  `auth_error`, `disabled`.
- `Capabilities`: obiekt z kluczem funkcji (`power`, `mode`,
  `target_temperature`, `current_temperature`, `fan_speed`, `swing`,
  `features.<nazwa>`). Każda wartość ma `access` (`writable`, `read_only`,
  `hidden`) i opcjonalnie `type` (`boolean`, `integer`, `enum`, `string`,
  `composite`, z profilu urządzenia), `values`, `minimum`, `maximum`, `step`.
- `ChannelRange`: `first` (liczba całkowita ≥ 0) i `size` (≥ 1).
- `CommandStatus`: `confirmed`, `timeout`, `superseded`,
  `rejected_unconfirmed_function`, `device_offline`, `invalid`, `duplicate`.
  `superseded` oznacza, że w trakcie komendy urządzenie potwierdziło inną
  wartość (pilot, aplikacja w telefonie albo inna komenda); wygrywa stan
  potwierdzony. `duplicate` oznacza powtórzony `command_id`; komenda nie jest
  wykonywana drugi raz.
- `ExtraChannel`: opis w sekcji o kanałach dodatkowych.
- `DeviceEntry`: `device_id` (stały identyfikator z `gateway.yaml`, nigdy
  identyfikator Tuya), `name`, `channel_range`, `subdevice_id` (1–255,
  zapisany w `channels.json`, ADR 0001), `capabilities`, `extra_channels`
  (lista, może być pusta), `state`, `connection_state`, `state_revision`
  (liczba całkowita ≥ 0).

<!-- section: msg-hello -->
## `hello`

Proces SUPLA do bramki, pierwsza wiadomość każdej sesji.

```json
{"v": 2, "type": "hello", "client": "supla-gateway", "supported_versions": [2]}
```

Wymagane: `v`, `type`, `client`, `supported_versions`. Bramka odpowiada
`welcome` i `snapshot` albo, gdy w `supported_versions` nie ma 2, `error`
`unsupported_version` i zamyka połączenie.

<!-- section: msg-welcome -->
## `welcome`

Bramka do procesu SUPLA, odpowiedź na poprawne `hello`.

```json
{"v": 2, "type": "welcome", "session_id": "s1", "version": 2,
 "timeouts": {"command_confirm_s": 10, "heartbeat_interval_s": 5, "heartbeat_timeout_s": 15}}
```

`version` to wybrana wersja (zawsze 2). `timeouts` podaje limity, których
używa proces SUPLA: `command_confirm_s` (z `gateway.yaml`, domyślnie 10 s),
`heartbeat_interval_s` (5 s) i `heartbeat_timeout_s` (15 s).
Opcjonalne: `gateway_version` (SUPLA Cloud pokazuje ją jako wersję firmware)
i `update_check` (`true`: bramka odpowiada na `check_update`, więc SUPLA
Cloud może pokazać przyciski aktualizacji).

<!-- section: msg-heartbeat -->
## `heartbeat`

Oba kierunki, co `heartbeat_interval_s` po handshake.

```json
{"v": 2, "type": "heartbeat", "ts": "2026-12-10T00:00:00Z"}
```

`ts` to znacznik czasu UTC. Bramka zamyka sesję, która przez
`heartbeat_timeout_s` nie wysłała heartbeatu; proces SUPLA zrywa połączenie,
przez które przez `heartbeat_timeout_s` nie przyszła żadna linia, i łączy się
ponownie. Czas ostatniego heartbeatu od procesu SUPLA trafia do healthchecku
(ponad 60 s po starcie brak sesji mostu dłużej niż 30 s oznacza kontener
`unhealthy`).

<!-- section: msg-snapshot -->
## `snapshot`

Bramka do procesu SUPLA, zaraz po `welcome` przy każdym połączeniu i
ponownie, gdy most nie nadążył za zdarzeniami rdzenia.

```json
{"v": 2, "type": "snapshot", "devices": [
  {"device_id": "test-ac-1", "name": "Living room",
   "channel_range": {"first": 0, "size": 16}, "subdevice_id": 1,
   "capabilities": {"power": {"access": "writable", "type": "boolean"},
                    "fan_speed": {"access": "read_only", "type": "enum", "values": ["low", "high"]}},
   "extra_channels": [{"function": "fan_speed", "kind": "level", "offset": 2,
                       "active": true, "access": "read_only", "values": ["low", "high"]}],
   "state": {"power": true, "fan_speed": "low"},
   "connection_state": "online", "state_revision": 7}]}
```

`devices` zawiera każde urządzenie, które most wysyła (sekcja „Urządzenia,
których most nie wysyła”). Cała linia musi zmieścić się w 64 KiB; rdzeń
pilnuje budżetu rozmiaru (ta sama sekcja).

<!-- section: msg-device_added -->
## `device_added`

Bramka do procesu SUPLA, gdy urządzenie zostaje dodane albo włączone w
trakcie pracy.

```json
{"v": 2, "type": "device_added", "device": {"device_id": "test-ac-2", "...": "DeviceEntry"}}
```

`device` to pełny `DeviceEntry` z `extra_channels`. Proces SUPLA tworzy
kanały w podanym zakresie.

<!-- section: msg-device_removed -->
## `device_removed`

Bramka do procesu SUPLA, gdy urządzenie zostaje usunięte albo wyłączone.

```json
{"v": 2, "type": "device_removed", "device_id": "test-ac-2", "reserved": true}
```

Przy `reserved: true` zakres kanałów zostaje zarezerwowany: proces SUPLA
przestaje obsługiwać kanały i zostawia je jako offline. Przy
`reserved: false` usuwa je w granicach możliwości `supla-device`
(`UNVERIFIED`, obsługuje U6).

<!-- section: msg-state_update -->
## `state_update`

Bramka do procesu SUPLA, po każdej potwierdzonej zmianie stanu urządzenia
albo stanu jego połączenia.

```json
{"v": 2, "type": "state_update", "device_id": "test-ac-1",
 "state": {"power": true, "mode": "cool", "target_temperature": 22, "features": {"humidity_current": 48}},
 "connection_state": "online", "state_revision": 8}
```

Most wysyła tylko stan potwierdzony przez urządzenie (FR4.2); wartość
zażądana, ale jeszcze niepotwierdzona, nigdy tu nie trafia. Stan kanału
dodatkowego jest w `state.features.<nazwa>` (albo `state.fan_speed`,
`state.swing`).

<!-- section: msg-command -->
## `command`

Proces SUPLA do bramki, zmiana zlecona w SUPLA Cloud.

```json
{"v": 2, "type": "command", "command_id": "c-1", "device_id": "test-ac-1",
 "changes": {"power": false, "mode": "heat", "target_temperature": 21.5}}
```

`command_id` ma od 1 do 128 znaków i jest unikalny dla komendy. `changes` to
`HvacState` tylko z polami do zmiany; komenda z kanału dodatkowego używa
klucza tej funkcji (np. `{"features": {"fresh": true}}`). Każda komenda
działa we własnym zadaniu, więc wolna albo błędna komenda jednego urządzenia
nie opóźnia wiadomości innych urządzeń. Komenda dla nieznanego urządzenia
dostaje `error` `unknown_device` i nie dostaje `command_result`.

<!-- section: msg-command_result -->
## `command_result`

Bramka do procesu SUPLA, wynik końcowy jednej komendy `command`.

```json
{"v": 2, "type": "command_result", "command_id": "c-1", "status": "confirmed",
 "state": {"power": false, "mode": "heat", "target_temperature": 21.5}}
```

`status` to `CommandStatus`; `state` (opcjonalne) to stan potwierdzony.
Bramka zawsze wysyła wynik najpóźniej po `command_confirm_s` (plus 1 s
zapasu wewnątrz bramki); proces SUPLA uznaje komendę bez wyniku po
`command_confirm_s` plus 2 s za utraconą. Funkcja bez potwierdzonego zapisu
dostaje `rejected_unconfirmed_function`. Komendy w toku przy zerwaniu
połączenia mostu dokańcza rdzeń; ich wyniki nie są powtarzane, a następny
`snapshot` pokazuje stan potwierdzony.

Gdy `power` ma wartość `false`, rdzeń zapamiętuje ustawienie i zapisuje je po
włączeniu urządzenia. Most zgłasza taką komendę jako `confirmed`, a `state` w
`command_result`, `state_update` i `snapshot` pokazuje zapamiętane wartości,
więc kanały SUPLA zostają przy tym, co ustawił użytkownik.

Nie ma wiadomości „przyjęto” ani „zapisano”: `command_result` to jedyna
odpowiedź, a jej status jest końcowy. Pilnują tego dwie zasady:

- Rdzeń nigdy nie zapisuje zmiany, którą już zakończył. Zapis, który wciąż
  czeka w kolejce urządzenia, gdy każda komenda jego paczki ma status
  końcowy (`timeout`, `device_offline`, zatrzymanie bramki), jest
  porzucany; zapis już wykonywany nie jest przerywany.
- Proces SUPLA wysyła naraz jedną komendę na urządzenie. Gdy przyjdzie
  wynik (albo minie jego własny limit czasu), pokazuje stan potwierdzony,
  z wyjątkiem kanału, który użytkownik w tym czasie znowu zmienił: ten kanał
  zachowuje wartość użytkownika, a różnica względem stanu potwierdzonego
  idzie jako następna komenda.

<!-- section: msg-supla_status -->
## `supla_status`

Proces SUPLA do bramki, po każdej zmianie połączenia z SUPLA Cloud.

```json
{"v": 2, "type": "supla_status", "cloud_connection": "connected", "registration": "registered"}
```

- `cloud_connection`: `connected`, `connecting`, `disconnected`.
- `registration`: `registered`, `pending`, `rejected_device_removed`,
  `rejected_registration_disabled`, `error`.
- `last_error` (opcjonalne): krótki tekst; przed zapisem i logowaniem
  przechodzi przez redagowanie logów.

Bramka zapamiętuje ostatni status i pokazuje go w `gateway status` razem z
`bridge_connected`. Przy `rejected_registration_disabled` i
`rejected_device_removed` rdzeń ustawia kod instrukcji `registration_hint`
(`enable_registration` albo `device_removed`) i przy każdej zmianie
`registration` zapisuje w logu jedno ostrzeżenie z instrukcją po angielsku;
CLI pokazuje instrukcję po angielsku albo po polsku (`--lang`). Odrzucona
rejestracja nie zmienia healthchecku. Wiadomość nigdy nie zawiera GUID ani
AUTHKEY.

<!-- section: msg-schedule -->
## `schedule`

Proces SUPLA do bramki: harmonogram tygodniowy kanału HVAC urządzenia, tylko
do odczytu, na podgląd w panelu (S3). Wysyłany po rejestracji
(`registered`), potem tylko po zmianie (sprawdzanej co 5 sekund) i ponownie
po nowej sesji mostka.

```json
{"v": 2, "type": "schedule", "device_id": "test-ac-1", "enabled": true,
 "programs": [{"id": 1, "mode": "heat", "heat": 21.0, "cool": null}],
 "days": ["000...111...000", "...7 napisów po 96 znaków"]}
```

- `enabled`: kanał działa według harmonogramu (`false`: tryb ręczny).
- `programs`: najwyżej 4, `id` 1-4, `mode` jak w stanie (`off` dla programu
  wyłączonego), `heat` i `cool` w °C albo `null`.
- `days`: 7 napisów od poniedziałku, każdy 96 znaków `0`-`4`: program każdego
  kwadransa (`0`: brak programu). Czas lokalny kontenera (`TZ`).

Bramka trzyma ostatni harmonogram każdego urządzenia tylko w pamięci i nic
nie zapisuje z powrotem: harmonogram zmienia się w aplikacji SUPLA.
Harmonogram bez 7 dni po 96 kwadransów jest odrzucany (`malformed_json`).

<!-- section: msg-check_update -->
## `check_update`

Proces SUPLA do bramki: ktoś kliknął „Sprawdź dostępność aktualizacji” na
stronie bramki w SUPLA Cloud.

```json
{"v": 2, "type": "check_update"}
```

Bramka pyta ghcr.io o najnowszą wersję (nie częściej niż raz na minutę) i
odpowiada jednym `update_info`. Proces SUPLA czeka 12 s, a potem zgłasza błąd
do SUPLA Cloud.

<!-- section: msg-update_info -->
## `update_info`

Bramka do procesu SUPLA, odpowiedź na `check_update`.

```json
{"v": 2, "type": "update_info", "result": "available", "version": "0.2.0",
 "url": "https://example.invalid/changes"}
```

`result` to `available`, `up_to_date` albo `error`; `version` i `url` (lista
zmian) są tylko przy `available`. To sama informacja: prośbę o instalację
proces SUPLA odrzuca (`supla/src/update_check.cc`), bo kontener nie może
podmienić sam siebie.

<!-- section: msg-room_sensors -->
## `room_sensors`

Bramka do procesu SUPLA: termometry innych urządzeń SUPLI do odczytania
(SupLAN, protokół 30), najwyżej jeden na urządzenie. Wiadomość idzie między
`welcome` a `snapshot` i ponownie po zmianie ustawienia.

```json
{"v": 2, "type": "room_sensors",
 "sensors": [{"device_id": "test-ac-1", "channel_id": 1234, "via": "server"}]}
```

`channel_id` to identyfikator kanału w SUPLA Cloud. `via`: `server` czyta go
przez serwer SUPLI, `lan` bezpośrednio w sieci domowej. Przy pustej liście
SupLAN jest wyłączony, a rejestracja w SUPLI się nie zmienia. Termometry są
ustalane przy starcie biblioteki, więc inna lista później kończy proces z
kodem 3, a bramka od razu uruchamia go ponownie.

<!-- section: msg-room_reading -->
## `room_reading`

Proces SUPLA do bramki: stan termometru z pokoju, tylko do odczytu. Wysyłany,
gdy zmieni się dostęp albo odczyt (sprawdzane co 5 sekund), i ponownie po
nowej sesji mostka.

```json
{"v": 2, "type": "room_reading", "device_id": "test-ac-1", "access": "authorized",
 "temperature": 18.5, "age_s": 42}
```

| `access` | Znaczenie |
|---|---|
| `waiting` | SUPLA jeszcze nie odpowiedziała |
| `pending_approval` | dostęp trzeba zatwierdzić w SUPLA Cloud |
| `rejected` | dostęp odrzucony |
| `provisioning` | zatwierdzony, klucze w drodze |
| `authorized` | bramka może czytać kanał |
| `invalid` | SUPLA nie zna kanału |
| `own_channel` | kanał tej bramki |
| `no_room` | za dużo zdalnych kanałów |
| `unsupported` | brak SupLAN: serwer odrzucił protokół 30 albo SupLAN nie ruszył |

`temperature` (°C) i `age_s` (sekundy od nadejścia odczytu) są `null`, gdy nie
ma użytecznego odczytu. Bramka pokazuje odczyt i to, co by zrobiła
(`gateway/room.py`); do klimatyzatora nie idzie z tego żadna komenda.

<!-- section: msg-error -->
## `error`

Bramka do procesu SUPLA, odpowiedź na linię, której nie mogła użyć.

```json
{"v": 2, "type": "error", "code": "malformed_json", "message": "the line is not valid JSON"}
```

| `code` | Kiedy |
|---|---|
| `message_too_large` | linia dłuższa niż 64 KiB |
| `malformed_json` | nie JSON, nie obiekt albo niezgodne ze schematem |
| `unknown_type` | nieznany albo nieoczekiwany `type` albo coś innego niż `hello` przed handshake |
| `unsupported_version` | `hello` bez wersji 2 (połączenie zamknięte) albo `v` inne niż 2 |
| `unknown_device` | `command` dla urządzenia spoza konfiguracji |

`message` to tekst po angielsku do logu i nigdy nie zawiera sekretów. Po
`error` połączenie trwa. Bramka nie przyjmuje `error` od procesu SUPLA
(dostałby `unknown_type`).

<!-- section: extra-channels -->
## Kanały dodatkowe

Funkcje spoza natywnego kanału HVAC dostają własne kanały SUPLA (ADR 0007).
Liczy je rdzeń, zapisuje w `channels.json` i wpisuje do
`DeviceEntry.extra_channels`; most tylko przepisuje listę.

Pola `ExtraChannel`:

| Pole | Znaczenie |
|---|---|
| `function` | `fan_speed`, `swing` albo `features.<nazwa>` |
| `kind` | `switch` (typ `boolean`), `level` (`enum`, `composite`), `measurement` (`integer`); typ `string` nie dostaje kanału |
| `offset` | numer kanału SUPLA to `channel_range.first + offset`; 2 to `fan_speed`, 3 to `swing`, `features.*` od 4 |
| `active` | `false`, gdy funkcja zniknęła z profilu, stała się `hidden` albo wróciła z innym typem |
| `access` | `writable` albo `read_only`; zawsze `read_only` przy `active: false` |
| `values` | tylko dla `level`, w kolejności z profilu |

Reguły:

- Przesunięcia 0 (kanał HVAC) i 1 (termometr) są stałe (ADR 0001); 2 i 3 są
  zawsze zarezerwowane, także gdy profil nie ma `fan_speed` albo `swing`.
- Nowa funkcja `features.*` dostaje najmniejsze przesunięcie od 4, które nie
  było nigdy użyte w tym przydziale i jest mniejsze od `range_size`; nowe
  funkcje z jednego przeliczenia idą w kolejności alfabetycznej.
- Przydzielony kanał nigdy nie zmienia przesunięcia ani rodzaju i nigdy nie
  jest usuwany. Funkcja, która znika, zostaje z `active: false` i wraca do
  `active: true` z tym samym rodzajem. Funkcja, która wraca z innym typem,
  zostawia stary wpis nieaktywny i nie dostaje nowego kanału (ostrzeżenie
  `extra_channel_kind_conflict`).
- Brak wolnego przesunięcia daje ostrzeżenie `extra_channel_range_full`;
  nieudany zapis `channels.json` daje `extra_channel_store_failed`, a
  urządzenie działa z kanałami już zapisanymi.
- O tym, czy U6 użyje dla `fan_speed` i `swing` natywnego kanału HVAC, czy
  kanału dodatkowego, decyduje U6; nieużyte przesunięcie zostaje
  zarezerwowane.

<!-- section: device-filter -->
## Urządzenia, których most nie wysyła

Most pomija urządzenie w `snapshot` i `device_added` i nie wysyła dla niego
`state_update` ani `device_removed`, gdy rdzeń oznaczył je jako:

- `diagnostic_only` (profil `diagnostic-only`): urządzenie zachowuje zakres
  kanałów i `subdevice_id`, ale nie ma dla niego kanałów SUPLA. Po zmianie na
  zwykły profil numery kanałów są te same.
- `bridge_excluded` (budżet rozmiaru `snapshot`): przy starcie i przy dodaniu
  urządzenia rdzeń liczy rozmiar najgorszego przypadku każdego wpisu
  (najdłuższe wartości z `Capabilities`, wartość `string` bez `values` liczona
  jako 32 znaki, liczby jako 12 znaków, np. ujemna wartość po skalowaniu taka
  jak `-214748364.8`, wszystkie kanały dodatkowe). Wpis ponad 8 KiB oraz
  pierwsze urządzenie, które razem z
  poprzednimi nie mieści się w jednej linii `snapshot` 64 KiB (i każde
  następne), dostają `config_error` z kodem `bridge_snapshot_too_large`.
  Decyzja obowiązuje do następnego restartu. Usunięcie urządzenia nie zwalnia
  jego części budżetu do następnego restartu, więc po kilku cyklach
  usuń/dodaj nowe urządzenie może dostać `bridge_snapshot_too_large`, chociaż
  prawdziwy `snapshot` by się zmieścił; restart bramki przelicza budżet.

Oba znaczniki istnieją tylko w API rdzenia (C7 `DeviceView`), nie w
schemacie C3.

<!-- section: kept-rules -->
## Reguły zachowane z wersji 1

- Socket w trybie 0600, właściciel to użytkownik kontenera.
- Najwyżej 64 KiB na linię; dłuższa linia dostaje `message_too_large`, a
  połączenie trwa.
- Uszkodzony JSON dostaje `malformed_json` bez zamykania połączenia.
- Heartbeat co 5 s, zerwane połączenie po 15 s bez heartbeatu.
- `welcome`, a potem `snapshot` po każdym połączeniu.
- Przez most przechodzi tylko stan potwierdzony.
- Powtórzony `command_id` dostaje `duplicate` bez ponownego wykonania.
- Nieznany typ wiadomości dostaje `unknown_type`; nieznane pola są
  ignorowane.

<!-- section: secrets -->
## Czego most nigdy nie przenosi

GUID i AUTHKEY urządzenia SUPLA, Tuya `local_key` i identyfikator urządzenia
Tuya nigdy nie pojawiają się w żadnej wiadomości. Urządzenia są nazywane
tylko stałym `id` z `gateway.yaml`. Test sprawdza, że żadna nazwa
właściwości w schemacie nie jest na liście zabronionych nazw (`guid`,
`authkey`, `local_key`, `tuya_device_id`, `password`, `secret`, `token` i
warianty).

<!-- section: contract-cases -->
## Przypadki kontraktowe

`contracts/bridge-cases/*.jsonl` zawiera wspólne przypadki kontraktowe.
Pierwsza linia pliku ma `sides` (`gateway`, `supla` albo obie), `description`
i `setup`. Każda kolejna linia to jeden krok:

- `dir`: `to_gateway` albo `to_supla`;
- `send`: `{"message": {...}}`, `{"raw": "<tekst>"}` albo
  `{"oversize": <bajty>}`;
- `expect`: odpowiedzi bramki (porównywane po podanych polach) albo dla
  `to_supla` zachowanie klienta C++ (`connected`, `client_sends`, `parsed`);
- `origin: "supla"`: test C++ sam buduje tę wiadomość i porównuje ją z
  `send.message`;
- `core_event`: zdarzenie rdzenia, które bramka musi przekazać;
- `wait_s` i `disconnect`: czekanie i zamknięcie połączenia;
- `valid: false`: wiadomość celowo błędna.

Każda `message` bez `valid: false` musi przejść schemat v2. Runner pytest
(`tests/contract/test_bridge_cases.py`) odtwarza kroki `to_gateway` na
prawdziwym `BridgeServer` z atrapą rdzenia, a runner C++
(`supla/tests/contract_cases_test.cc`, cel `u5_tests`) odtwarza kroki
`to_supla` na `BridgeClient`. Oba używają skróconych limitów czasu z
`contracts/bridge-cases/_timeouts.json`. Każdy typ wiadomości ze schematu ma
co najmniej jeden przypadek, a `tools/check_doc_sections.py` sprawdza, że
każdy typ ma sekcję w tym dokumencie.

<!-- section: references -->
## Odnośniki

- Schemat: `contracts/bridge-v2.schema.json`.
- ADR 0003 (architektura procesów), ADR 0004 (protokół IPC), ADR 0006
  (synchronizacja stanu), ADR 0007 (tożsamość kanałów) w `docs/adr/`.
- Architektura: `docs/architecture.pl.md`.
