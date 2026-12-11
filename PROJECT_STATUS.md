# Stan projektu

Bramka SUPLA dla klimatyzatorów opartych na Tuya (lokalnie przez Tuya LAN,
bez chmury w normalnej pracy). Ten plik jest aktualizowany po każdej fazie
(FR12.1, BR8.2). Każdy wpis fazy ma te same sekcje: ukończone elementy,
polecenia i testy, wyniki, ograniczenia, `UNVERIFIED`,
`REQUIRES_PHYSICAL_DEVICE` i następny etap. Po każdej fazie powstaje też
podsumowanie A–G według szablonu na końcu pliku.

Oznaczenia w dokumentach badawczych i ADR:

- `FACT`: potwierdzone źródłem (plik i tag albo link).
- `UNVERIFIED`: nie udało się potwierdzić ze źródeł.
- `HYPOTHESIS`: przypuszczenie do sprawdzenia.
- `REQUIRES_PHYSICAL_DEVICE`: da się potwierdzić tylko na fizycznym urządzeniu.

| Faza | Stan | Commit |
|---|---|---|
| Faza 0: szkielet repozytorium, narzędzia, CI | ukończona | `phase-0: repository skeleton, tooling and CI` |
| Faza 1: badania SUPLA i Z2S, licencje, ADR 0001 i 0002 | ukończona, ADR przyjęte przez autora | `phase-1: SUPLA and Z2S research, licensing, ADR 0001 and 0002` |
| Przygotowanie części B (Step 11a) | ukończone | `skeleton-prep: pinned C++ dependencies, typing stubs, range size 16` |
| Walking skeleton (część B jednostki U1) | ukończony lokalnie; pierwszy `make e2e-cloud` autora 2026-12-11 | `skeleton: end-to-end slice with fake transport and SUPLA app` |
| Poprawki szkieletu po teście w SUPLA Cloud i recenzji kodu (Step 26) | ukończone lokalnie; ponowny `make e2e-cloud` czeka na autora | `skeleton-fixes: main thermometer channel, stable subdevice ids, review follow-ups` |
| Faza 5: rdzeń Pythona (jednostka U4 `u4-core-runtime`) | ukończona lokalnie; `make check` zielone | `u4-core-runtime: core runtime with registry, secret store, profiles, state sync, observability and admin socket` |

---

## Faza 0: szkielet repozytorium, narzędzia i CI

### Ukończone elementy

- Gałąź `main` (przemianowana z `master` przed pierwszym commitem) i sekcja
  projektu w `.gitignore` z `helpers/`, `.env`, `/data/`, `/dist/`, `/build/`,
  `.venv/`, `__pycache__/`, `.coverage`, `coverage*.xml`, `*.key`, `*.pem`.
  Katalogi `data`, `dist` i `build` są zakotwiczone w katalogu głównym, bo
  wzorzec `data/` ukrywałby też `.kiro/tools/data/` (graf etapów AI-DLC).
- `pyproject.toml` (Python `>=3.12,<3.13`, pakiet `gateway`, polecenie
  `gateway`), `uv.lock` z hashami (50 pakietów), konfiguracja Ruff, mypy
  `strict`, pytest (`asyncio_mode = auto`) i coverage z progiem 80.
- `gateway/__init__.py` (wersja pakietu) i `gateway/cli.py` (na razie tylko
  `gateway --version`; `run` i `health` dochodzą w części B).
- `.clang-format` (Google), `.clang-tidy`, `.editorconfig`, `.dockerignore`,
  `LICENSE` (MIT dla kodu własnego).
- Narzędzia kontroli w `tools/`: nazwy marek w identyfikatorach,
  `helpers/` poza git (także w historii), przypięcie submodułu
  `supla-device`, zgodność `THIRD_PARTY_NOTICES.md` z `uv.lock`, polityka
  podatności (pip-audit i OSV-Scanner), przypięcie akcji CI do SHA,
  przypięcie obrazów i pakietów `apt` w `Dockerfile`.
- `tools/forbidden-identifiers.txt` i `tools/image-allowlist.txt`.
- `.gitleaks.toml` z regułami dla 16-znakowych kluczy w kontekście
  `local_key`, `localKey` i `key` w JSON i YAML.
- `Makefile` z celami `check`, `check-online`, `repo`, `lint`, `typecheck`,
  `deps`, `secrets`, `audit`, `test`, `cov-python`, `cov-cpp`, `image`,
  `image-export`, `e2e`, `e2e-cloud`, `backup-data`, `restore-data`.
- `.github/workflows/ci.yml` z zadaniami `checks` i `image-e2e`, akcje
  przypięte do pełnego SHA, uprawnienia `contents: read`.
- `SECURITY.md` z zasadami dla sekretów i sekcją
  „Known vulnerabilities without a fix”.
- `THIRD_PARTY_NOTICES.md` w pierwszej wersji (wszystkie pakiety z
  `uv.lock` oraz gitleaks i OSV-Scanner); Faza 1 uzupełnia go o
  `supla-device`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 z `cicd-pipeline.md` po kolei |
| `uv run pytest tests/test_package.py tests/test_tools.py` | testy pakietu i narzędzi kontroli |
| `make secrets` | gitleaks na historii i zmianach w indeksie |
| `make audit` | pip-audit i OSV-Scanner według polityki SD7 |
| `make check-online` | tag `supla-device` w repozytorium źródłowym |

### Wyniki

- `make check`: zielone. Kroki 1–7 wykonane, kroki 8 (obraz) i 9 (test
  end-to-end) wypisują „not yet available”, bo powstają w części B.
- Testy Pythona: 36 testów, wszystkie przechodzą. Pokrycie pakietu
  `gateway`: 100% linii (18 instrukcji).
- Pokrycie C++: brak źródeł C++, krok raportuje brak źródeł i nie blokuje
  (BR9.3).
- gitleaks: brak wycieków w zmianach przed pierwszym commitem.
- pip-audit i OSV-Scanner: brak znanych podatności (OSV-Scanner przeczytał
  `uv.lock` z 50 pakietami).
- Wykluczenia z pokrycia: dwa miejsca z `# pragma: no cover` (dostawca:
  coverage.py 7.18, domyślny wzorzec wykluczeń). `gateway/__init__.py`:
  gałąź `PackageNotFoundError`, osiągalna tylko przy uruchomieniu z surowego
  checkoutu bez instalacji pakietu, czego `uv sync` nie dopuszcza.
  `gateway/cli.py`: blok `if __name__ == "__main__"`. Raport z
  `make cov-python` (`coverage-python.xml` i tabela w terminalu) pokazuje 4
  instrukcje w `__init__.py` i 14 w `cli.py`, czyli wykluczenia działają.

### Ograniczenia

- Workflow CI nie był jeszcze uruchomiony: repozytorium nie ma zdalnej kopii.
  Pierwsze uruchomienie zapiszemy tu po publikacji.
- W CI `clang-format`, `clang-tidy` i `gcovr` są instalowane z `apt` runnera
  bez przypiętych wersji (przypięcie wersji dotyczy `Dockerfile`, a nie
  maszyny CI). Lokalnie używane są wersje z hosta (`clang-format` 19.1.7).
- gitleaks i OSV-Scanner działają jako kontenery Docker przypięte do digestu,
  więc `make secrets` i `make audit` wymagają Dockera i (przy pierwszym
  uruchomieniu) sieci do pobrania obrazów. OSV-Scanner zawsze potrzebuje
  sieci do bazy podatności.
- Puste katalogi z planu (`supla/`, `contracts/`, `config/`, `security/`,
  `docs/next-steps/`) istnieją lokalnie, ale git ich nie śledzi, dopóki nie
  pojawią się w nich pliki.
- `backup-data` i `restore-data` używają obrazu bramki (`gateway:<tag>`), więc
  zadziałają po zbudowaniu obrazu w części B.

### UNVERIFIED

- Czas pełnego przebiegu CI z cache (cel: poniżej 20 min) nie jest znany do
  pierwszego uruchomienia CI.

### REQUIRES_PHYSICAL_DEVICE

- Brak w tej fazie.

### Następny etap

Faza 1: submoduł `supla-device`, badania SUPLA i Z2S, licencje, ADR 0001
(model urządzenia SUPLA) i ADR 0002 (język integracji z SUPLĄ).

---

## Faza 1: badania SUPLA i Z2S, licencje, ADR 0001 i 0002

### Ukończone elementy

- Submoduł `third_party/supla-device` przypięty do tagu `v26.12`
  (`1617de330c4f817887558d1abb4c9ae19451ea91`, najnowsze stabilne wydanie z
  obsługą Linuksa w dniu 2026-12-10) i plik
  `third_party/supla-device.version`.
- `docs/research/supla-device-analysis.md`: budowa na Linuksie, cykl życia,
  rejestracja i tożsamość, numeracja i limit kanałów, podurządzenia,
  logowanie.
- `docs/research/supla-hvac-model.md`: kanał HVAC, tryby, flagi i mapowanie
  `HvacState`.
- `docs/research/z2s-gateway-pattern.md`: wzorzec bramki z podurządzeniami
  (tylko inspiracja).
- `docs/research/licensing.md`, `LICENSES/` (`GPL-2.0-or-later.txt`,
  `MIT.txt`, `PSF-2.0.txt`), wiersz `supla-device` w
  `THIRD_PARTY_NOTICES.md`.
- `docs/adr/0001-supla-device-model.md`, `docs/adr/0002-supla-integration-language.md`,
  `docs/adr/index.md`.
- `docs/next-steps/part-b-plan-adjustments.md`: punkty do decyzji przed
  częścią B.

### Polecenia i testy

| Polecenie | Wynik |
|---|---|
| `make check` | zielone (kroki 1–7; 8 i 9 „not yet available”) |
| `make check-online` | zielone: tag `v26.12` w repozytorium SUPLA wskazuje zapisany SHA |
| `uv run pytest tests/test_package.py tests/test_tools.py` | 36 testów, wszystkie przechodzą |

### Wyniki

- Model SUPLA (ADR 0001, zaproponowany): jedno urządzenie SUPLA (bramka),
  każdy klimatyzator jako podurządzenie z ręcznie numerowanymi kanałami z
  trwałego zakresu; własny, atomowy magazyn GUID i AUTHKEY.
- Język (ADR 0002, zaproponowany): własna aplikacja C++17 na `supla-device`.
- Licencje: kod własny MIT; binarka procesu SUPLA podlega GPL przy
  rozpowszechnianiu; OpenSSL 3 wymaga skorzystania z „or later” (GPL-3.0).
  Szczegóły z etykietami w `licensing.md`.
- Pokrycie i testy bez zmian względem Fazy 0 (brak nowego kodu).

### Ograniczenia

- Repozytoria SUPLA Cloud, Core, Android, iOS i Docker nie były analizowane
  w tej fazie; prezentacja HVAC i podurządzeń w Cloud i aplikacjach jest
  `UNVERIFIED` i zostanie sprawdzona w `make e2e-cloud`.
- Dokumentacja `supla-device` przeczytana w całości poza częściami
  niezwiązanymi z Linuksem i bramką (MQTT, Arduino, ESP-IDF, sieć
  mikrokontrolerów); lista w `supla-device-analysis.md`.
- OSV-Scanner widzi submoduł `supla-device`, ale nie znajduje w nim pakietów
  do sprawdzenia, więc audyt podatności nie obejmuje kodu C++ biblioteki.
- Z2S nie ma licencji, więc kod nie może być kopiowany.

### UNVERIFIED

- Prezentacja podurządzeń i kanału HVAC w Cloud i aplikacjach.
- Rejestracja kanału HVAC bez kanału termometru.
- Budowa własnej aplikacji C++ z submodułem bez zmian w bibliotece.
- Obsługa sygnałów i przechwytywanie logów w aplikacji opartej na porcie
  Linuksa (`HYPOTHESIS`).
- Licencje w `THIRD_PARTY_NOTICES.md` pochodzą z metadanych pakietów.

### REQUIRES_PHYSICAL_DEVICE

- Mapa DPS klimatyzatora, liczba dostępnych funkcji dodatkowych (wpływa na
  wielkość zakresu kanałów).

### Następny etap

Zatrzymanie. Część B (walking skeleton, plan Step 12–25) startuje dopiero po
zgodzie autora i decyzjach z `docs/next-steps/part-b-plan-adjustments.md`.
Faza 2 (TinyTuya, rodzina TCL, profile Tuya HVAC) według planu jednostek.

---

## Walking skeleton (część B jednostki U1)

Decyzja autora po podsumowaniu A–G Faz 0 i 1: „Start Part B with all
proposed adjustments and range size 16”
(`docs/next-steps/part-b-plan-adjustments.md`).

### Ukończone elementy

- **Przygotowanie (Step 11a):** submoduły `third_party/nlohmann-json`
  (v3.12.0), `third_party/cxxopts` (v3.2.0), `third_party/mqtt-c` (v1.1.6)
  i `third_party/googletest` (v1.18.0) przypięte do SHA tagów, każdy z plikiem
  `.version`; `tools/check_submodule.py` i `tools/check_notices.py`
  sprawdzają wszystkie submoduły; `types-jsonschema` w zależnościach
  deweloperskich; ADR 0001 i 0002 zaakceptowane; domyślna wielkość zakresu
  kanałów 16.
- **Kontrakty:** `contracts/gateway-config.schema.json` (C6 z
  `gateway.channels.range_size` i `gateway.shutdown_grace_s`,
  `additionalProperties: false` według SD3),
  `contracts/device-profile.schema.json` (C2 z `profile.test_only`),
  `contracts/bridge-v1.schema.json` (podzbiór C3).
- **Rdzeń w Pythonie (`gateway/`):** konfiguracja z walidacją per wpis i
  komunikatami bez wartości (`config.py`, `validation.py`), sekrety ze
  zmiennych i lista redagowania (`secrets_env.py`), stałe zakresy kanałów w
  `/data/channels.json` z zapisem atomowym (`registry.py`), interfejs C1 i
  `FakeTuyaTransport` (`transport/`), profile C2 i reguła zapisywalności
  (`profiles.py`, `profiles/test-sim-ac.yaml`), StateSync z potwierdzeniem,
  timeoutem, `superseded` i `duplicate` (`state.py`), most v0 na UDS
  (`bridge.py`), format logów i redagowanie (`logging_setup.py`), nadzorca
  procesu SUPLA, healthcheck i zatrzymanie (`runtime.py`), polecenia
  `gateway run` i `gateway health` (`cli.py`).
- **Proces SUPLA w C++ (`supla/`):** `supla-gateway` na `supla-device`
  v26.12 bez zmian w bibliotece. Klient mostu (`bridge_client`), własny
  magazyn GUID i AUTHKEY z zapisem atomowym (`identity_store`), kanał HVAC w
  pierwszym numerze zakresu z `SubDeviceId` z kolejności zakresów
  (`hvac_channel`), logika aplikacji i `supla_status` (`app`), połączenie z
  biblioteką (`supla_platform`), `main.cc` z `begin(27)`. Biblioteka loguje
  przez własną implementację `supla_vlog` (`log.cc`), więc jej linie, w tym
  `GUID: ...`, przechodzą przez filtr redagowania.
- **Obraz i uruchomienie:** `Dockerfile` (etapy `cpp-toolchain`, `cpp-dev`,
  `builder-cpp`, `builder-python`, `runtime`; obrazy z digestem, pakiety
  `apt` z wersją, użytkownik 10001, `tini`, `HEALTHCHECK`),
  `docker-compose.yml`, `config/gateway.example.yaml`, `.env.example`,
  `tools/image-allowlist.txt` i `tools/check_image_files.py` (lista plików
  obrazu, `/etc/` i `/var/` zawężone do plików pakietów Debiana i jawnej
  listy).
- **Testy:** 154 testy Pythona (jednostkowe i integracyjne), 43 testy C++
  (GoogleTest), 6 testów end-to-end w kontenerze
  (`tests/e2e/test_container.py`, testowy klient mostu
  `tests/e2e/bridge_test_client.py`), `tools/e2e_cloud.py` dla
  `make e2e-cloud`.
- **Dokumentacja:** `docs/next-steps/nas-deployment.md`,
  `docs/next-steps/supla-cloud-first-run.md`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 z `cicd-pipeline.md`, teraz wszystkie aktywne |
| `make cov-python` | 154 testy Pythona, próg pokrycia 80% |
| `make cov-cpp` | 43 testy C++ w kontenerze `cpp-dev`, `gcovr --fail-under-line 80` |
| `make image` | kontrola submodułów, budowa obrazu, lista plików obrazu, gitleaks na systemie plików obrazu |
| `make e2e` | kontener z `GATEWAY_TRANSPORT=fake`, scenariusze WF7, restarty z tym samym wolumenem, `docker stop -t 15` |
| `make check-online` | tagi wszystkich pięciu submodułów w repozytoriach źródłowych |
| `make e2e-cloud` | ręcznie przez autora: rejestracja w SUPLA Cloud i stała tożsamość |

### Wyniki

- `make check`: zielone, wszystkie 9 kroków (repozytorium, lint i format,
  typy, zależności, sekrety, podatności, testy z pokryciem, obraz, test
  end-to-end).
- Pokrycie Pythona: 96,06% (1666 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (777 z 875, `gcovr`, filtr
  `supla/src`, z `main.cc`; niepokryte są `main.cc` i `supla_platform.cc`,
  które wymagają działającej biblioteki z serwerem SUPLA).
- Test end-to-end: kontener `healthy` w kilka sekund (próg 30 s); komendy
  power i temperatury `confirmed`, czas od `command` do zapisu w
  symulatorze poniżej 1 s; `drop_writes` daje `timeout`, `mode` daje
  `rejected_unconfirmed_function` bez zapisu; zmiana zewnętrzna daje
  `state_update`; środowisko procesu SUPLA zawiera tylko zmienne z listy
  SD2; brak `SUPLA_EMAIL` albo `SUPLA_SERVER` daje w logu tylko nazwę
  zmiennej; testowe `local_key`, `device_id`, e-mail, GUID i AUTHKEY nie
  występują w ruchu mostu ani w logach; restart z tym samym wolumenem
  zachowuje skróty `channels.json` i pliku tożsamości; `docker stop -t 15`
  kończy oba procesy kodem 0.
- `make check-online`: zielone dla wszystkich pięciu submodułów.
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk.
- Wykluczenia z pokrycia: bez nowych `# pragma: no cover` w części B.

### Ograniczenia

- `make check` uruchamia narzędzia C++ (CMake, kompilator, `clang-format` 14,
  `clang-tidy` 14, `gcovr` 5.2) w etapie `cpp-dev` obrazu Debian bookworm, a
  nie na hoście: host nie ma `libssl-dev`, `libyaml-cpp-dev` ani `gcovr`.
  Dzięki temu lokalnie i w CI działają te same przypięte wersje. Workflow CI
  nie instaluje już tych narzędzi z `apt`.
- OSV-Scanner pomija katalog `third_party/nlohmann-json/docs`: to wymagania
  `mkdocs` dokumentacji tej biblioteki, nieużywane przy budowie ani w
  obrazie (znalazł w nich podatności pakietów `mkdocs-material`,
  `pymdown-extensions`, `certifi`, `idna`, `wheel`).
- Proces SUPLA tworzy kanały z pierwszego `snapshot`. Urządzenie dodane do
  `gateway.yaml` później wymaga restartu kontenera (`device_added` należy do
  U5 i U6).
- Urządzenie usunięte z `gateway.yaml` zachowuje zakres w `channels.json`,
  ale nie trafia do `snapshot`, więc proces SUPLA nie tworzy jego kanału.
  Zgodnie z dokumentacją `supla-device` usunięcie kanału może dać konflikt
  kanałów w Cloud; obsługa należy do U4 i U6.
- Bez obiektu konfiguracji `supla-device` (świadomie: tożsamość trzyma
  własny magazyn) ustawienia kanału HVAC z Cloud nie są zapisywane na
  wolumenie; po restarcie kanał bierze stan z mostu.
- Gdy komenda z SUPLI czeka na wynik, kolejna zmiana w aplikacji jest
  nadpisywana stanem potwierdzonym po wyniku (szkielet obsługuje jedną
  komendę na urządzenie naraz po stronie procesu SUPLA).
- Tryby `dry` i `fan` z profilu są w kanale SUPLA pokazywane jako
  chłodzenie (kanał nie ma włączonego wsparcia tych trybów; tryb jest w
  szkielecie tylko do odczytu).
- Test end-to-end łączy się z mostem jako druga sesja obok procesu SUPLA i
  steruje symulatorem przez gniazdo `/run/gateway/fake-control.sock`
  (0600), które istnieje tylko przy `GATEWAY_TRANSPORT=fake`.
- Workflow CI nadal nie był uruchomiony (brak zdalnego repozytorium).

### UNVERIFIED

- Rejestracja w SUPLA Cloud, prezentacja podurządzenia i kanału HVAC w
  Cloud i aplikacjach oraz sterowanie z aplikacji: wymaga `make e2e-cloud`
  z kontem autora (`docs/next-steps/supla-cloud-first-run.md`).
- Kanał HVAC bez kanału termometru: rejestruje się w bibliotece lokalnie,
  działanie w Cloud niesprawdzone.
- Mapowanie kodów statusu `supla-device` na `registration`: kody 25 i 33 na
  `rejected_device_removed`, 31 na `rejected_registration_disabled`
  (`HYPOTHESIS` do sprawdzenia z Cloud).
- Zachowanie biblioteki przy utracie połączenia z Cloud (ponowne łączenie):
  lokalnie widać ponawianie połączenia z nieosiągalnym serwerem, z Cloud
  niesprawdzone.
- `network_mode: host` w Docker Desktop na Windows; powiadomienia UGOS Pro o
  stanie `unhealthy`.
- Czas pełnego przebiegu CI z cache (cel poniżej 20 min). Lokalnie
  `make check` z ciepłym cache trwa kilka minut.

### REQUIRES_PHYSICAL_DEVICE

- Mapa DPS prawdziwego klimatyzatora, prawdziwy transport TinyTuya (U3) i
  liczba funkcji dodatkowych. Szkielet działa wyłącznie z symulatorem i
  profilem testowym `test-sim-ac`.

### Następny etap

Punkt kontrolny szkieletu: autor uruchamia `make check` (polecenie
weryfikacji) i `make e2e-cloud`, sprawdza aplikację SUPLA według
`docs/next-steps/supla-cloud-first-run.md` i zatwierdza szkielet. Potem
autor wybiera tryb kolejnych punktów kontrolnych i startuje Faza 2
(TinyTuya, rodzina TCL, profile Tuya HVAC).

---

## Poprawki szkieletu po teście w SUPLA Cloud i recenzji kodu (Step 26)

Wynik pierwszego `make e2e-cloud` autora (2026-12-11): bramka i kanał
„termostat automatyczny” się utworzyły, aplikacja pokazywała „Główny
termometr musi być ustawiony by termostat działał”, a włączanie i wyłączanie
nie zmieniało stanu kanału. Autor wybrał „Reopen Code Generation for
u1-foundation-skeleton now”.

### Ukończone elementy

- **Kanał termometru:** drugi numer zakresu każdego urządzenia ma kanał
  termometru (`GatewayThermometer` na `Supla::Sensor::VirtualThermometer`) z
  tym samym `SubDeviceId` co kanał HVAC. Kanał HVAC dostaje go jako termometr
  główny (`setMainThermometerChannelNo` przed `onInit`). Termometr pokazuje
  `current_temperature` ze stanu mostu, także gdy komenda czeka na wynik.
  Wartość nieznana (brak pola albo `null`) daje `TEMPERATURE_NOT_AVAILABLE`,
  nigdy liczbę zastępczą (AC2.3.2). Termometr jest online i offline razem z
  kanałem HVAC. Zakres o wielkości 1 nie ma termometru (ostrzeżenie w logu).
- **Profil testowy:** funkcja `current_temperature` tylko do odczytu
  (`writable: false`, `device_schema`) na DP `"3"` symulowanego urządzenia
  (`temp_current` w `SIMULATED_SCHEMA`, odczyt początkowy 25 °C, zmieniany
  przez `inject_external_change`).
- **Włączanie i wyłączanie:** proces SUPLA wysyła w komendzie tylko funkcje,
  które `capabilities` z `snapshot` oznacza jako `writable` (`KeepWritable` w
  `supla/src/hvac_channel.cc`). Zmiana funkcji tylko do odczytu (np. trybu)
  wraca od razu do stanu potwierdzonego bez komendy, z ostrzeżeniem w logu.
- **Stałe `SubDeviceId`:** rdzeń liczy numer ze wszystkich zakresów w
  `/data/channels.json` (aktywnych i zarezerwowanych), w kolejności `first`,
  od 1 (`subdevice_ids` w `gateway/registry.py`), i wysyła go w polu
  `subdevice_id` wpisu urządzenia w `snapshot`
  (`contracts/bridge-v1.schema.json`, pole wymagane, 1–255). Proces SUPLA
  używa tej wartości; snapshot bez poprawnego `subdevice_id` jest odrzucany.
  Funkcja `SubDeviceIdFor` w C++ została usunięta.
- **Uwagi z recenzji:**
  - `identity_store.cc`: gdy `rename` się uda, a `fsync` katalogu nie,
    `Create` zwraca `kCreated` i loguje ostrzeżenie zamiast błędu zapisu;
  - minimum `command_confirm_s` w `contracts/gateway-config.schema.json` znowu
    wynosi 1 s (`entities.md`); testy z krótszym czasem tworzą `StateSync` i
    `BridgeServer` bezpośrednio, a `tests/fixtures/gateway-valid.yaml` ma 1 s;
  - `SECURITY.md`: opis testowego gniazda `FakeControlServer` i uzasadnienie
    wykluczenia `third_party/nlohmann-json/docs` ze skanu OSV.
- **Dokumentacja:** ADR 0001 (punkty 2 i 3, R2 jako `FACT`, nowe R5),
  `docs/research/supla-hvac-model.md` (3.1 jako `FACT`, nowe 3.1a),
  `docs/next-steps/part-b-plan-adjustments.md` (punkt 4),
  `docs/next-steps/supla-cloud-first-run.md` (sprawdzenie termometru i
  włączania).

### Przyczyna problemu z włączaniem i wyłączaniem

Ustalona z kodu `supla-device` `v26.12` i potwierdzona testem na prawdziwym
`HvacBase` (`GatewayHvacTest.TurnOnFromSuplaPicksAutoAndOnlyPowerIsKept`):

1. Kanał HVAC ma wyjście główne i dodatkowe, więc biblioteka nadaje mu
   funkcję `HVAC_THERMOSTAT_HEAT_COOL` („termostat automatyczny”).
2. Włączenie z aplikacji (`CMD_TURN_ON`) bez zapamiętanego trybu pracy
   ustawia domyślny tryb ręczny tej funkcji, czyli `HEAT_COOL` (`auto`).
3. Proces SUPLA wysyłał więc komendę `{"power": true, "mode": "auto"}`.
   `mode` w profilu testowym nie jest zapisywalny, więc rdzeń odrzucał całą
   komendę z `rejected_unconfirmed_function`, a kanał wracał do stanu
   wyłączonego.

Brak termometru głównego dawał osobny objaw: żółty komunikat w aplikacji i
błąd termometru kanału w trybach `COOL`, `HEAT` i `HEAT_COOL`. Kod nie
pokazuje, żeby blokował zmianę trybu. Kanał był online, bo symulator był
`online`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 z `cicd-pipeline.md` |
| `make cov-python` | 166 testów Pythona, próg pokrycia 80% |
| `make cov-cpp` | 55 testów C++, `gcovr --fail-under-line 80` |
| `make e2e` | 6 testów end-to-end w kontenerze |

Nowe testy: `subdevice_id` w `tests/test_registry.py` (usunięcie urządzenia
z YAML, błąd schematu we wpisie, urządzenie wyłączone), `tests/test_state.py`
i `tests/test_runtime.py` (numery w `snapshot`, także dla `config_error`),
`current_temperature` w `tests/test_profiles.py`, `tests/test_state.py` i
`tests/test_bridge.py`, minimum 1 s w `tests/test_config.py`; w C++
`AppTest` (termometr w drugim numerze, „brak wartości”, aktualizacja w trakcie
komendy, włączenie wysyła tylko `power`, zmiana trybu bez komendy, zakres o
wielkości 1), `BridgeParse` (`subdevice_id`, `current_temperature: null`,
brak `current_temperature` w komendzie), `GatewayThermometerTest` i
`GatewayHvacTest` na prawdziwej bibliotece (termometr główny po `onInit`,
włączenie wybiera `auto`).

### Wyniki

- `make check`: zielone, wszystkie 9 kroków.
- Pokrycie Pythona: 96,13% (1675 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (826 z 935, `gcovr`, filtr
  `supla/src`).
- Test end-to-end: 6 testów przechodzi; restart z tym samym wolumenem
  zachowuje skróty `channels.json` i pliku tożsamości.
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk; `git ls-files helpers` pusty.
- Wykluczenia z pokrycia: bez nowych.

### Ograniczenia

- Gałąź `kWrittenNotSynced` w `identity_store.cc` (nieudany `fsync`
  katalogu po udanym `rename`) nie ma testu: nie da się jej wywołać bez
  wstrzykiwania błędów systemu plików.
- Gdy profil kiedyś oznaczy `mode` jako zapisywalny, włączenie z aplikacji
  wyśle tryb `auto` wybrany przez bibliotekę, a nie tryb klimatyzatora. Trzeba
  to rozwiązać razem z zapisem trybu (po fazie z dowodem DPS).
- Wykluczenie `third_party/nlohmann-json/docs` ze skanu OSV czeka na
  zatwierdzenie autora (`SECURITY.md`, „Supply chain”).

### UNVERIFIED

Do sprawdzenia przy następnym `make e2e-cloud`
(`docs/next-steps/supla-cloud-first-run.md`):

- czy aplikacja nie pokazuje już komunikatu „Główny termometr musi być
  ustawiony by termostat działał” i pokazuje 25 °C w kanale termometru;
- czy włączanie i wyłączanie zmienia stan kanału, a po włączeniu kanał
  pokazuje chłodzenie;
- czy urządzenie testowe zarejestrowane wcześniej bez kanału termometru
  przyjmuje nowy kanał bez konfliktu. Status `channel_conflict` w logu
  oznacza, że trzeba usunąć urządzenie testowe w SUPLA Cloud i katalog
  `build/e2e-cloud-data`, a potem powtórzyć test (ADR 0001, R5);
- czy SUPLA Cloud bierze termometr główny z konfiguracji urządzenia, czy z
  konfiguracji zapisanej w Cloud przy pierwszej rejestracji. Jeśli
  komunikat zostaje, sprawdź w ustawieniach kanału HVAC, czy termometr jest
  wybrany.

### REQUIRES_PHYSICAL_DEVICE

- DP temperatury aktualnej prawdziwego klimatyzatora; profil testowy używa
  wyłącznie DP symulowanego urządzenia.

### Następny etap

Autor uruchamia ponownie `make e2e-cloud`, sprawdza punkty `UNVERIFIED`
powyżej i zatwierdza szkielet. Potem autor wybiera tryb kolejnych punktów
kontrolnych i startuje Faza 2.

---

## Faza 5: rdzeń Pythona (jednostka U4 `u4-core-runtime`)

Plan: `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u4-core-runtime/code-generation/code-generation-plan.md`
(kroki 1–15). Metodyka test-after: każda warstwa najpierw zaimplementowana,
potem przetestowana. Numer fazy pochodzi z nazewnictwa projektu; jednostka U4
powstała przed U3 (Faza 2) z decyzji planu jednostek.

### Ukończone elementy

- **Układ pakietów:** płaskie moduły z U1 przeniesione do pakietów
  `gateway/registry/`, `gateway/state/`, `gateway/profiles/`,
  `gateway/secrets/`, `gateway/observability/`; nowe `gateway/admin/`,
  `gateway/core.py` (API rdzenia C7) i `gateway/clock.py` (zegar i losowość do
  wstrzykiwania).
- **Konfiguracja C6:** drugi plik `/data/config/devices.panel.yaml` (tylko
  `secret_ref`), pole `origin`, duplikaty `id` w jednym pliku i w obu dają
  `config_error`, `gateway.timeouts.poll_interval_s` (zmienna
  `GATEWAY_POLL_INTERVAL_S`), źródło każdej wartości (env, yaml, default),
  komunikaty bez wartości sekretów. Błędny poziom logów daje INFO i WARNING
  zamiast błędu startu (zmiana względem U1).
- **Rejestr kanałów:** `channels.json` w formacie 2 z `subdevice_id`,
  statusem i przyczyną rezerwacji; migracja pliku z U1 z kopią
  `channels.json.v1.bak` i tymi samymi numerami; przydział najniższego
  wolnego zakresu i `SubDeviceId`; rezerwacje i `release_reservation`;
  jeden pisarz wolumenu (`VolumeWriter`); podkatalogi `/data` z trybem 0700.
- **Sekrety:** zmienna, `<NAZWA>_FILE` i `/run/secrets/<nazwa>`; zaszyfrowany
  magazyn `/data/secrets/store.enc` (AES-256-GCM, scrypt albo plik klucza
  `store.key`), stany `absent`, `unlocked`, `locked` z przyczyną;
  uzgadnianie wpisów przy starcie; wszystkie wartości na liście redagowania.
- **Profile:** biblioteka z obrazu i wolumenu, pełne mapowania w obie
  strony, dostęp według poziomu dowodu (BR3.2), zależność od trybu,
  `validate_profile`, kontrola nazw marek w `profile.id`. Lista nazw marek
  jest teraz w obrazie (`/app/tools/forbidden-identifiers.txt`), więc kontrola
  działa też w kontenerze.
- **StateSync i nadzorcy:** komendy z `command_id`, partie z oknem ciszy
  300 ms, `superseded`, potwierdzenia, odczyt okresowy, kolejka priorytetowa
  na urządzenie, backoff z jitterem, progi `offline`, `auth_error`, strażnik
  zawieszeń z limitami porzuconych wątków i `reset_device`.
- **Observability:** redagowanie (krótkie wartości jako całe słowa), plik
  logów `/data/logs/gateway.log` z rotacją 10 MB × 5, przechwytywanie
  nieobsłużonych wyjątków, bufor 100 ostatnich błędów, `status()`, plik
  zdrowia co 5 s i `evaluate_health` z okresem startowym 60 s.
- **Socket administracyjny C5:** `/run/gateway/admin.sock` (0600),
  `SO_PEERCRED`, żądania `list_devices`, `read_dps`, `monitor`, `cancel`,
  `raw_write` (tylko z `confirmed: true`), `reset_device`.
- **`gateway run`:** most z U1 korzysta z C7, `subdevice_id` pochodzi z
  przydziału, GUID i AUTHKEY są na liście redagowania.
- **Obraz i narzędzia:** `HEALTHCHECK --start-period=60s`; zakomentowany
  przykład Docker secrets w `docker-compose.yml`; nowe zmienne w
  `.env.example`; `tools/measure_resources.py` z `make resources-quick`
  (krok 10 `make check`, tylko raport) i `make resources`; komunikat
  `make backup-data` o `store.enc` i `store.key`; krok 10 w CI
  (`continue-on-error`).
- **Licencje:** `LICENSES/Apache-2.0.txt` (cryptography) i
  `LICENSES/MIT-0.txt` (cffi), opis w `THIRD_PARTY_NOTICES.md`.
- **Dokumentacja:** ADR 0001 (poprawka pkt 3: `SubDeviceId` zapisany w
  przydziale, zwolnione zakresy wracają do puli, nowe R6; `scale` dalej
  potęgą dziesięciu jak w C2), `docs/next-steps/nas-deployment.md` (kopia z
  kluczem magazynu, pliki Docker secrets z właścicielem 10001 i trybem 0400,
  wycofanie do obrazu U1 przez `make restore-data`), `SECURITY.md` (magazyn,
  redagowanie, socket administracyjny zamiast nieaktualnego akapitu).

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 blokują, krok 10 (zasoby) tylko raportuje |
| `make cov-python` | 298 testów Pythona (w tym 128 w `tests/core/`), próg pokrycia 80% |
| `make cov-cpp` | 55 testów C++ bez zmian, `gcovr --fail-under-line 80` |
| `make e2e` | 11 testów end-to-end w kontenerze |
| `make resources-quick` | 8 urządzeń `FakeTuyaTransport`, 60 s pomiaru RSS i CPU |
| `make resources` | ten sam pomiar przez 5 minut (NFR2.10, ręcznie) |

Nowe testy: `tests/core/` (konfiguracja, rejestr, sekrety, profile,
observability, StateSync, nadzorcy, API C7, socket C5, integracja z
`gateway run`; scenariusze S1–S22 z `FakeClock`), 5 testów
`tools/measure_resources.py` w `tests/test_tools.py`. Test w kontenerze
(`tests/e2e/test_container.py`, `tests/e2e/admin_test_client.py`): 3
urządzenia z sekretami ze zmiennej, z `<NAZWA>_FILE` i z `/run/secrets`
(pliki z właścicielem 10001 i trybem 0400), tryby 0700 katalogów `/data` i
0600 `admin.sock`, `gateway.log`, `store.enc`, `store.key`, socket przez
`docker exec` (`list_devices`, `read_dps`, `raw_write` bez `confirmed` daje
`not_confirmed`, `reset_device` jednego urządzenia przy pracy pozostałych),
urządzenie z panelu w magazynie i dwa restarty z tym samym wolumenem
(zakresy i `SubDeviceId` bez zmian), redagowanie w `docker logs`, pliku logów
i odpowiedziach socketu, `healthy` w ciągu 90 s i `gateway health` z
`GATEWAY_RUN_DIR=/tmp/no-health` z kodem 1 i `missing or unreadable`.

### Wyniki

- `make check`: zielone, kroki 1–10 (2026-12-11).
- Pokrycie Pythona: 93,85% (4850 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (826 z 935, `gcovr`, filtr `supla/src`,
  kod C++ bez zmian).
- Test end-to-end: 11 testów przechodzi.
- Zasoby (`make resources-quick`, 8 urządzeń, 60 s po 60 s rozgrzewki): RSS
  procesu Pythona najwyżej 40,6 MB (budżet 150 MB), średnie CPU 0,08% (budżet
  2%). Pełny pomiar 5-minutowy (`make resources`) nie był jeszcze uruchomiony.
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk; `git ls-files helpers` pusty;
  `check_image_files`: OK (6530 plików).

### Ograniczenia

- Dodawanie urządzeń z panelu (`add_device`) nie ma żądania w socketcie C5.
  Test w kontenerze dodaje urządzenie z panelu przez `CoreRuntime.add_device`
  w osobnym kontenerze przy zatrzymanej bramce; pełny przebieg S12 sprawdza
  test integracyjny w `tests/core/`.
- Wyjście procesu SUPLA trafia tylko na wyjście kontenera (`docker logs`), nie
  do `/data/logs/gateway.log`; plik ma tylko logi rdzenia (OD-U4-1).
- Ponowne użycie zwolnionego `SubDeviceId` przez inne urządzenie może w SUPLA
  Cloud połączyć je ze starym podurządzeniem (ADR 0001, R6, `HYPOTHESIS`).
- Wycofanie z obrazu U4 do obrazu U1 wymaga przywrócenia kopii danych sprzed
  pierwszego startu U4 (`make restore-data`), bo obraz U1 nie czyta nowego
  formatu `channels.json`.
- Obraz tylko amd64; obraz arm64 (koło `cryptography` dla aarch64) w U8.
- Wykluczenie `third_party/nlohmann-json/docs` ze skanu OSV dalej czeka na
  zatwierdzenie autora.

### UNVERIFIED

- Zachowanie rdzenia U4 z SUPLA Cloud (`make e2e-cloud` po U4 nie był
  uruchomiony): numery kanałów i `SubDeviceId` po migracji `channels.json`
  powinny być te same co w szkielecie, więc rejestracja w Cloud nie powinna
  się zmienić.
- Powiadomienia UGOS Pro o stanie `unhealthy` z nowym okresem startowym 60 s.
- Pomiar zasobów na NAS (DXP2800); dotychczasowe liczby są z WSL.

### REQUIRES_PHYSICAL_DEVICE

- Wszystkie DP prawdziwego klimatyzatora. Profile mają dalej tylko symulowane
  urządzenie; zapis funkcji wymaga dowodu poziomu 1–3.
- Czasy odpowiedzi, reconnect i zawieszenia prawdziwego transportu Tuya
  (progi `offline` i strażnik zawieszeń są sprawdzone tylko z
  `FakeTuyaTransport`).

### Następny etap

Jednostka U3 `u3-tuya-research-diagnostics` (Faza 2): prawdziwy transport
Tuya LAN (C1), narzędzia badania i diagnostyki DPS oraz CLI przez socket
administracyjny C5 (`docker exec`), potem odczyt DPS z fizycznego
klimatyzatora przez autora. Warunek startu: zgoda autora po tym podsumowaniu.

---

## Szablon podsumowania A–G

Po każdej fazie autor dostaje podsumowanie w tym układzie (pierwsze zadanie
w opisie projektu):

```text
A. Podsumowanie ustaleń
B. Potwierdzony model SUPLA
C. Proponowana architektura
D. Utworzone pliki
E. Wyniki buildów i testów
F. Ryzyka i UNVERIFIED
G. Plan następnej fazy
```

Zasady wypełniania:

- A–C: tylko twierdzenia z etykietą `FACT` (ze źródłem) albo jawnie
  oznaczone `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.
- D: ścieżki plików utworzonych albo zmienionych w fazie.
- E: polecenia i ich wynik (liczba testów, pokrycie, kroki pominięte z
  powodem).
- F: ryzyka, otwarte pytania i wszystko, co ma wpływ na kolejną fazę.
- G: zakres następnej fazy i warunek startu (np. zgoda autora).
