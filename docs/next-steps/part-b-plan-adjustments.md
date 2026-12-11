# Część B: punkty do decyzji przed startem (po Fazie 1)

Fazy 0 i 1 nie wykazały przeszkody, która uniemożliwia część B planu U1:
ADR 0002 potwierdza C++ na `supla-device`, a ADR 0001 jest zgodny z opisem
Step 21. Poniższe punkty zmieniają szczegóły części B albo wymagają decyzji
autora. Każdy ma propozycję. Część B może wystartować dopiero po zgodzie
autora; jeśli autor przyjmie któryś punkt, plan trzeba poprawić przed Step 12.

**Decyzja autora (po podsumowaniu A–G Faz 0 i 1):** „Start Part B with all
proposed adjustments and range size 16”. Wszystkie punkty 1–6 są przyjęte, a
domyślna wielkość zakresu to 16. Plan U1 zapisuje je jako Step 11a.

## 1. Zależności pobierane przez `FetchContent` (Step 21, Step 23)

- **Fakt:** `supla-device` przy konfiguracji CMake pobiera z GitHuba
  `nlohmann/json` v3.12.0, `cxxopts` v3.2.0 i `MQTT-C` v1.1.6, przypięte do
  tagów (`docs/research/supla-device-analysis.md`, 2.3).
- **Problem:** SD7 wymaga budowy obrazu bez sieci do repozytoriów źródłowych
  i niezmiennych wersji. Tag git da się przesunąć, SHA nie.
- **Propozycja:** dodać te trzy biblioteki jako submoduły w `third_party/`
  przypięte do SHA tagów (z plikami `.version` jak dla `supla-device`),
  podać je CMake przez `FETCHCONTENT_SOURCE_DIR_<NAZWA>` i ustawić
  `FETCHCONTENT_FULLY_DISCONNECTED=ON`. Rozszerzyć
  `tools/check_submodule.py` na wszystkie submoduły. Plan Step 21 tego nie
  wymienia, więc to zmiana planu.

## 2. `SubDeviceId` w procesie SUPLA (Step 21)

- **Fakt:** ADR 0001 wybiera podurządzenia; numer podurządzenia wynika z
  kolejności zakresów w `channels.json`, bez nowego pola danych.
- **Propozycja:** w Step 21 kanał HVAC dostaje `setSubDeviceId(...)`, a proces
  wysyła `TDS_SubdeviceDetails` po rejestracji. `snapshot` mostu (C3) już
  niesie zakres kanałów, więc proces SUPLA wylicza numer sam. Plan Step 21
  mówi „zgodnie z ADR 0001”, więc to mieści się w planie; zapisuję dla
  przejrzystości.

## 3. Protokół SUPLA co najmniej 25 (Step 21)

- **Fakt:** podurządzenia wymagają protokołu 25, a `SuplaDevice.begin()`
  domyślnie używa 23 (`supla-device-analysis.md`, 6.6).
- **Propozycja:** `main.cc` wywołuje `begin(27)` (wartość domyślna sd4linux).

## 4. Kanał termometru (Step 21, zmienione w Step 26)

- **Stan:** `FACT` z testu autora w SUPLA Cloud (2026-12-11): kanał HVAC bez
  termometru się rejestruje, ale aplikacja pokazuje „Główny termometr musi być
  ustawiony by termostat działał” (`supla-hvac-model.md`, 3.1).
- **Decyzja autora:** „Reopen Code Generation for u1-foundation-skeleton now”.
  Drugi numer zakresu każdego urządzenia ma kanał termometru
  (`Supla::Sensor::VirtualThermometer`) z tym samym `SubDeviceId`, ustawiony
  jako termometr główny kanału HVAC. Pokazuje `current_temperature` ze stanu
  mostu; wartość nieznana daje „brak wartości”, nigdy liczbę zastępczą
  (AC2.3.2). Profil testowy ma funkcję `current_temperature` tylko do odczytu
  (DP `"3"` symulowanego urządzenia).
- **Włączanie i wyłączanie:** przyczyną braku zmiany stanu był tryb `auto`,
  który `supla-device` wybiera przy włączaniu kanału z funkcją
  `HVAC_THERMOSTAT_HEAT_COOL`. Proces SUPLA wysyła teraz tylko funkcje, które
  `capabilities` oznacza jako `writable` (`supla-hvac-model.md`, 3).
- **Do sprawdzenia:** następny `make e2e-cloud` (`UNVERIFIED` w
  `PROJECT_STATUS.md`).

## 5. Wielkość zakresu kanałów (decyzja autora)

- **Fakt:** zakres 8 mieści 4 kanały MVP i funkcji S oraz 4 z 7 funkcji C;
  zmiana `range_size` działa tylko dla nowych przydziałów (ADR 0001).
- **Do decyzji:** zostawić 8 albo zmienić domyślną wartość na 16 przed
  pierwszą docelową rejestracją (wtedy 8 klimatyzatorów na bramkę).

## 6. Typy `jsonschema` dla mypy (Step 13)

- **Fakt:** pakiet `jsonschema` nie ma pliku `py.typed`, a mypy działa w
  trybie `strict` (sprawdzone w `.venv`, `jsonschema` 4.26.0).
- **Problem:** `gateway/config.py` (Step 13) importuje `jsonschema`, więc
  `mypy --strict` zgłosi brak typów. Plan Step 2 nie wymienia pakietu
  `types-jsonschema`, więc go nie dodałem.
- **Propozycja:** dodać `types-jsonschema` do zależności deweloperskich
  (`uv add --dev types-jsonschema`) na początku Step 13. Nie wyłączamy
  sprawdzania typów dla tego modułu.
