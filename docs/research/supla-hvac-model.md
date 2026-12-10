# Model HVAC w SUPLI a `HvacState` (Faza 1)

Źródło: `third_party/supla-device`, tag `v26.12`, commit
`1617de330c4f817887558d1abb4c9ae19451ea91`. Ścieżki są względne do
katalogu submodułu. `HvacState` to typ wspólny kontraktu C3 z
`contract-summary.md` (pola `power`, `mode`, `target_temperature`,
`current_temperature`, `fan_speed`, `swing`, `features`).

Etykiety: `FACT` (ze źródłem), `UNVERIFIED`, `HYPOTHESIS`,
`REQUIRES_PHYSICAL_DEVICE`.

## 1. Natywny kanał HVAC

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 1.1 | Typ kanału HVAC to `SUPLA_CHANNELTYPE_HVAC` (6100), od protokołu 21. | FACT | `src/supla-common/proto.h:449` |
| 1.2 | Funkcje kanału HVAC: `HVAC_THERMOSTAT` (420), `HVAC_THERMOSTAT_HEAT_COOL` (422), `HVAC_DRYER` (423), `HVAC_FAN` (424), `HVAC_THERMOSTAT_DIFFERENTIAL` (425), `HVAC_DOMESTIC_HOT_WATER` (426), `HVAC_HRV` (430, od protokołu 29). | FACT | `src/supla-common/proto.h:509–515` |
| 1.3 | Wartość kanału to `THVACValue`: `IsOn` (0/1 albo 2..102 jako 0–100%), `Mode`, `SetpointTemperatureHeat` i `SetpointTemperatureCool` (liczby całkowite w setnych °C) oraz `Flags`. | FACT | `src/supla-common/proto.h`, `typedef struct … THVACValue` (linie ~1135–1143) |
| 1.4 | Tryby: `NOT_SET` 0, `OFF` 1, `HEAT` 2, `COOL` 3, `HEAT_COOL` 4, `FAN_ONLY` 6, `DRY` 7; komendy `CMD_TURN_ON` 8 (włącza i przywraca tryb sprzed wyłączenia), `CMD_WEEKLY_SCHEDULE` 9, `CMD_SWITCH_TO_MANUAL` 10. `NOT_SET` w komendzie oznacza zmianę samych temperatur. | FACT | `src/supla-common/proto.h:1110–1133` |
| 1.5 | Flagi wartości obejmują m.in. `SETPOINT_TEMP_HEAT_SET`, `SETPOINT_TEMP_COOL_SET`, `HEATING`, `COOLING`, `FAN_ENABLED`, `THERMOMETER_ERROR`, `COOL` (tylko dla `HVAC_THERMOSTAT`). | FACT | `src/supla-common/proto.h:1086–1108` |
| 1.6 | To, które tryby kanał przyjmuje, zależy od funkcji: `HVAC_THERMOSTAT_HEAT_COOL` przyjmuje `HEAT`, `COOL`, `HEAT_COOL`, a `DRY` tylko przy `setDrySupported(true)`; `FAN_ONLY` wymaga `setFanSupported(true)` albo funkcji `HVAC_FAN`; `OFF` i `CMD_TURN_ON` są zawsze dostępne. | FACT | `src/supla/control/hvac_base.cpp`, `HvacBase::isModeSupported` (linie 2868–2930); `src/supla/control/hvac_base.h:118–120` |
| 1.7 | `THVACValue` nie ma pól na prędkość wentylatora ani na swing (żaluzje). | FACT | `src/supla-common/proto.h`, `THVACValue` (1.3) |
| 1.8 | sd4linux ma typ `HvacRemote` dla termostatu, który sam reguluje temperaturę: czyta stan z parsera i wysyła ustawienia przez wyjście, bez odsyłania tych samych ustawień po odczycie z urządzenia. Wymaga `main_thermometer_channel_no`. Obsługuje tryby `off`, `heat`, `cool`, `heat_cool`. | FACT | `extras/examples/linux/README.md`, „HvacRemote”; `extras/porting/linux/supla/control/hvac_remote.h` |
| 1.9 | Klimatyzator najlepiej pasuje do modelu `HvacRemote` (urządzenie samo reguluje temperaturę, bramka przekazuje tryb i temperaturę zadaną). Własna klasa w części B może dziedziczyć po `HvacBase` tak jak `HvacRemote`, ale z danymi z mostu zamiast parsera. | HYPOTHESIS | wniosek z 1.8; do potwierdzenia w Step 21 |
| 1.10 | Kanał HVAC w sd4linux wskazuje osobny kanał termometru (`main_thermometer_channel_no`); temperatura aktualna nie jest polem `THVACValue`. | FACT | `extras/examples/linux/README.md`, „Hvac”, „HvacRemote”; `src/supla/control/hvac_base.h:163` (`setMainThermometerChannelNo`) |

## 2. Mapowanie `HvacState` na SUPLĘ

Kolumny „Cloud”, „Android” i „iOS” dotyczą prezentacji w SUPLA Cloud i
aplikacjach. Nie analizowano repozytoriów Cloud, Android i iOS w tej fazie,
więc te kolumny są `UNVERIFIED` i zostaną sprawdzone w `make e2e-cloud`.

| Funkcja klimatyzatora (`HvacState`) | Klasa / API `supla-device` | Typ i funkcja kanału | Cloud | Android | iOS | Ograniczenia | Etykieta i źródło |
|---|---|---|---|---|---|---|---|
| `power` | `HvacBase::setTargetMode(SUPLA_HVAC_MODE_OFF)` i `SUPLA_HVAC_MODE_CMD_TURN_ON` | HVAC 6100, funkcja `HVAC_THERMOSTAT_HEAT_COOL` (422) | UNVERIFIED | UNVERIFIED | UNVERIFIED | `CMD_TURN_ON` przywraca poprzedni tryb, nie wybiera go | FACT: `proto.h:1116`, `:1124`; `hvac_base.h:94` |
| `mode: cool` | `SUPLA_HVAC_MODE_COOL` | jw. | UNVERIFIED | UNVERIFIED | UNVERIFIED | — | FACT: `proto.h:1118`, `hvac_base.cpp` `isModeSupported` |
| `mode: heat` | `SUPLA_HVAC_MODE_HEAT` | jw. | UNVERIFIED | UNVERIFIED | UNVERIFIED | — | FACT: `proto.h:1117` |
| `mode: dry` | `SUPLA_HVAC_MODE_DRY`, `setDrySupported(true)` | jw. | UNVERIFIED | UNVERIFIED | UNVERIFIED | tylko przy włączonym wsparciu dry | FACT: `proto.h:1121`, `hvac_base.h:120` |
| `mode: fan` | `SUPLA_HVAC_MODE_FAN_ONLY`, `setFanSupported(true)` | jw. | UNVERIFIED | UNVERIFIED | UNVERIFIED | tylko przy włączonym wsparciu wentylatora | FACT: `proto.h:1120`, `hvac_base.h:119` |
| `mode: auto` | `SUPLA_HVAC_MODE_HEAT_COOL` | jw. | UNVERIFIED | UNVERIFIED | UNVERIFIED | `HEAT_COOL` w SUPLI używa dwóch temperatur zadanych (grzanie i chłodzenie), a tryb auto klimatyzatora zwykle jednej | HYPOTHESIS (mapowanie); FACT: dwie temperatury w `THVACValue` (`proto.h` 1.3) |
| `target_temperature` | `setTemperatureSetpointHeat` / `setTemperatureSetpointCool` | jw. | UNVERIFIED | UNVERIFIED | UNVERIFIED | wartość w setnych °C (int16); przy `cool` używana temperatura chłodzenia, przy `heat` grzania | FACT: `hvac_base.h:97–98`, `proto.h` 1.3; wybór pola według trybu: HYPOTHESIS |
| `current_temperature` | osobny kanał termometru wskazany przez `setMainThermometerChannelNo` | termometr (typ z `channel_types.h`) | UNVERIFIED | UNVERIFIED | UNVERIFIED | wymaga drugiego kanału w zakresie urządzenia | FACT: `hvac_base.h:163`; README „Hvac” |
| `fan_speed` | brak pola w `THVACValue` | osobny kanał (FR5.3), typ do wyboru | UNVERIFIED | UNVERIFIED | UNVERIFIED | nie ma natywnego odpowiednika | FACT: brak pola (1.7); wybór kanału: UNVERIFIED |
| `swing` | brak pola w `THVACValue` | osobny kanał (FR5.3), np. przekaźnik dla wł./wył. | UNVERIFIED | UNVERIFIED | UNVERIFIED | nie ma natywnego odpowiednika | FACT: brak pola (1.7); typ kanału: HYPOTHESIS |
| `features.*` (turbo, eco, quiet …) | brak pól w `THVACValue` | osobne kanały po MVP | UNVERIFIED | UNVERIFIED | UNVERIFIED | poza zakresem MVP | FACT: brak pól (1.7) |
| stan offline | `Channel::setStateOffline()` / `setStateOnline()` | każdy kanał | UNVERIFIED | UNVERIFIED | UNVERIFIED | — | FACT: `channels/channel.h:85–89` |
| błąd termometru | flaga `SUPLA_HVAC_VALUE_FLAG_THERMOMETER_ERROR` | HVAC | UNVERIFIED | UNVERIFIED | UNVERIFIED | — | FACT: `proto.h:1098` |

## 3. Szkielet (część B)

Szkielet obsługuje tylko `power` i `target_temperature` (plan Step 21):

- jeden kanał HVAC w pierwszym numerze zakresu urządzenia;
- `power` jako `OFF` i `CMD_TURN_ON`;
- `target_temperature` jako temperatura zadana w setnych °C;
- tryb `mode` w profilu testowym ma `confidence: hypothesis` i
  `writable: false`, więc komenda trybu daje
  `rejected_unconfirmed_function` (BR4.2).

Szkielet nie tworzy kanału termometru. To zgodne z planem (jeden kanał HVAC),
ale według 1.10 natywny kanał może wymagać kanału termometru. Jeśli
`HvacBase` bez termometru nie da się zarejestrować albo pokazać w aplikacji,
Step 21 zgłosi to jako zmianę planu.

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 3.1 | `HvacBase` bez przypisanego termometru rejestruje się w SUPLA Server i daje się sterować z aplikacji. | UNVERIFIED | do sprawdzenia w `make e2e-cloud` |
| 3.2 | Mapa DPS fizycznego klimatyzatora (power, tryb, temperatura, skala) nie jest znana i nie jest częścią tej fazy. | REQUIRES_PHYSICAL_DEVICE | Faza 2 i Faza 9 |
| 3.3 | Sposób, w jaki aplikacja SUPLA pokazuje kanał HVAC z funkcją `HVAC_THERMOSTAT_HEAT_COOL` dla klimatyzatora (np. czy pokazuje przyciski trybów `DRY` i `FAN_ONLY`). | UNVERIFIED | wymaga testu z kontem SUPLA |
