# Wzorzec bramki Z2S (Faza 1)

Z2S Library to bramka Zigbee ↔ SUPLA dla ESP32. Traktujemy ją wyłącznie jako
inspirację: nie kopiujemy kodu i nie przenosimy założeń ESP32, Zigbee,
Arduino ani pamięci flash (opis projektu, Q z Intent Capture).

Źródło: https://github.com/lsroka76/Z2S_Library, gałąź `main`, commit
`e417e25c495f4f8483642a21f4f5fdd0e41919d6` (2026-12-10), sklonowany do
`build/research/` (katalog ignorowany przez git). Etykiety: `FACT` (ze
źródłem), `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

## 1. Co robi Z2S

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 1.1 | Z2S to dwukierunkowy most między urządzeniami Zigbee a SUPLĄ bez pośrednika typu Zigbee2MQTT, działający na ESP32-C6 albo ESP32-S3 z koprocesorem ESP32-C6. | FACT | `README.md`, „Zigbee <=> SUPLA Gateway”, „Prerequisites” |
| 1.2 | Z2S jest zbudowany na `supla-device` i używa jego API kanałów i protokołu (np. `setChannelNumber`, `setSubDeviceId`, `sendSubdeviceDetails`). | FACT | `examples/Z2S_Gateway/z2s_device_action_trigger.cpp:30`, `:118`; `examples/Z2S_Gateway/z2s_devices_table.h:773` |
| 1.3 | Repozytorium nie ma pliku licencji, a GitHub API nie podaje licencji (`license: null`). Bez licencji kod nie może być kopiowany do tego projektu. | FACT | GitHub API `repos/lsroka76/Z2S_Library`; brak pliku `LICENSE*` w katalogu głównym i `src/` |

## 2. Wzorce, które bierzemy jako inspirację

| # | Wzorzec w Z2S | Etykieta | Źródło | Jak go używamy |
|---|---|---|---|---|
| 2.1 | Każde urządzenie Zigbee jest podurządzeniem SUPLA: `SubDeviceId` = indeks urządzenia + 1. | FACT | `examples/Z2S_Gateway/z2s_devices_table.h:753` | Każdy klimatyzator jako osobne podurządzenie (ADR 0001). Identyfikator podurządzenia bierzemy z trwałego przydziału, a nie z kolejności w YAML. |
| 2.2 | Szczegóły podurządzenia (nazwa „lokalna nazwa (producent::model)”, numer seryjny z adresu IEEE) są wysyłane po jednym w `iterateConnected()`, z flagą „wysłano” zapisaną przy urządzeniu. | FACT | `examples/Z2S_Gateway/z2s_devices_table.h:740–790` | Nazwa z `gateway.yaml`; numer seryjny nie może zawierać `device_id` Tuya (sekret), więc używamy identyfikatora z konfiguracji (`id`). |
| 2.3 | Numer kanału SUPLA jest trwale zapisany przy kanale urządzenia (`Supla_channel`, `Supla_secondary_channel`) i ustawiany przez `setChannelNumber` przy starcie. | FACT | `src/Z2S_common.h:2281–2297`; `examples/Z2S_Gateway/z2s_device_action_trigger.cpp:30` | Trwały plik `channels.json` z zakresem na urządzenie (BR1.2, BR1.3). |
| 2.4 | Rejestr urządzeń i kanałów jest zapisywany w pamięci flash (LittleFS) przez własny menedżer pamięci. | FACT | `src/Z2S_StorageManager.h`, `src/z2s_little_fs.cpp` | Nie przenosimy: na Linuksie plik na wolumenie `/data` z zapisem atomowym. |
| 2.5 | Parowanie urządzeń z poziomu Cloud implementuje `SubdevicePairingHandler` (`ZbPairingManager::startPairing`). | FACT | `examples/Z2S_Gateway/z2s_devices_table.h:817–880` | Poza MVP: urządzenia dodajemy w `gateway.yaml`, nie przez parowanie z Cloud. |
| 2.6 | Z2S ma kanały HVAC dla urządzeń Zigbee (np. głowice termostatyczne), rozpoznawane po typie `SUPLA_CHANNELTYPE_HVAC`. | FACT | `src/Z2S_common.h:1221` | Potwierdza, że kanał HVAC działa w bramce z podurządzeniami. Szczegóły ich prezentacji w aplikacji: UNVERIFIED. |
| 2.7 | Lokalne grupy czujników (np. wielokanałowe czujniki I2C) też są podurządzeniami („one sensor = one local group = one Supla subdevice”). | FACT | `src/Z2S_common.h:118`, `src/Z2S_control/Z2S_local_action_handlers.h:1061` | Potwierdza wzorzec „jedno urządzenie fizyczne = jedno podurządzenie z kilkoma kanałami”. |

## 3. Czego nie przenosimy

- Założeń ESP32 (pamięć flash, partycje, OTA, LittleFS).
- Protokołu Zigbee i koprocesora.
- Interfejsu WWW i telnetu Z2S. Lokalny panel bramki to osobny komponent
  (LocalPanel) w późniejszych jednostkach.
- Kodu źródłowego (brak licencji, 1.3).

## 4. Otwarte punkty

| # | Twierdzenie | Etykieta |
|---|---|---|
| 4.1 | Podurządzenie z kanałem HVAC i kanałem termometru jest pokazywane w aplikacji SUPLA jako jedno urządzenie z dwoma kanałami. | UNVERIFIED |
| 4.2 | Usunięcie podurządzenia z Cloud bez zmiany firmware bramki nie powoduje konfliktu kanałów dla pozostałych podurządzeń. | UNVERIFIED |
