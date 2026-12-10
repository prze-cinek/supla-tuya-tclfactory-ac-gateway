# Analiza `supla-device` (Faza 1)

Źródło: submoduł `third_party/supla-device`, tag `v26.12`, commit
`1617de330c4f817887558d1abb4c9ae19451ea91` (zapis w
`third_party/supla-device.version`). Ścieżki w kolumnie „Źródło” są względne
do katalogu submodułu. Etykiety: `FACT` (ze źródłem), `UNVERIFIED`,
`HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

Przeczytane w całości: `LLM.md`, `README.md`, `docs/index.md`,
`docs/concepts/architecture.md`, `docs/concepts/channels.md`,
`docs/concepts/element-lifecycle.md`, `docs/howto/storage.md`,
`docs/quickstart/sd4linux.md`, `docs/troubleshooting.md`,
`extras/examples/linux/README.md` (części o budowie, trybach pracy, plikach
stanu, kanałach, HVAC i uruchomieniu jako usługa) oraz początek
`CHANGELOG.md` (wydanie 26.12). Przejrzane częściowo:
`docs/howto/remote-channels.md` (SupLAN i odczyt kanałów zdalnych, niepotrzebne
w tym projekcie). Pominięte świadomie: `docs/mqtt/*` (MQTT nie może być
wymagany w działaniu bramki), `docs/quickstart/arduino.md`,
`docs/quickstart/esp-idf.md`, `docs/esp-idf-web-server-custom-pages.md`,
`docs/class-size-budgets.md`, `docs/howto/networking.md` (sieć mikrokontrolerów),
`docs/glossary.md`, `docs/concepts/io-groups.md`. Kod czytany wybiórczo:
pliki wskazane w tabelach.

## 1. Wybór wersji

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 1.1 | Najnowsze wydanie na GitHubie w dniu analizy (2026-12-10) to `v26.12`, opublikowane 2026-12-08, nie jest oznaczone jako prerelease. | FACT | GitHub API `repos/SUPLA/supla-device/releases/latest` |
| 1.2 | `v26.12` to lekki tag (wskazuje bezpośrednio commit `1617de3…`). | FACT | `git cat-file -t v26.12` → `commit` |
| 1.3 | Biblioteka obsługuje Linuksa jako platformę („Arduino IDE, PlatformIO, ESP-IDF (ESP32), Linux”). | FACT | `LLM.md`, sekcja „Platforms” |
| 1.4 | Wydanie 26.12 zmienia API: własny backend konfiguracji musi implementować `bool Config::commit()`. | FACT | `CHANGELOG.md`, „26.12 → Breaking changes” |
| 1.5 | Wydanie 26.12 migruje ustawienia HVAC do nowego formatu przy starcie; starszy firmware może wymagać ich ponownego ustawienia po cofnięciu wersji. | FACT | `CHANGELOG.md`, „26.12 → Breaking changes” |

## 2. Budowa na Linuksie

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 2.1 | Budowa używa CMake. Wymagane pakiety Debiana: `libssl-dev`, `libyaml-cpp-dev`, `build-essential`, `cmake`; `libcurl4-openssl-dev` jest opcjonalny (tylko źródła HTTP). | FACT | `extras/examples/linux/README.md`, „Install dependencies” |
| 2.2 | Kod Linuksa jest dołączany funkcjami CMake `supla_device(...)`, `supla_common(...)` i `supla_linux(...)` do własnych bibliotek statycznych aplikacji. Własna aplikacja może więc budować się tak jak `supla-device-linux`. | FACT | `extras/examples/linux/CMakeLists.txt` (linie 20–60), `extras/porting/linux/SuplaLinux.cmake` (funkcja `supla_linux`) |
| 2.3 | `SuplaLinux.cmake` pobiera w czasie konfiguracji CMake trzy biblioteki przez `FetchContent` z GitHuba, przypięte do tagów, a nie do SHA: `nlohmann/json` `v3.12.0`, `jarro2783/cxxopts` `v3.2.0`, `LiamBindle/MQTT-C` `v1.1.6`. | FACT | `extras/porting/linux/SuplaLinux.cmake`, linie 30–47 |
| 2.4 | Z punktu 2.3 wynika, że budowa obrazu potrzebuje sieci do GitHuba, chyba że te źródła zostaną dostarczone lokalnie (np. `FETCHCONTENT_SOURCE_DIR_<NAME>`). Wpływa to na wymaganie budowy bez sieci do repozytoriów źródłowych (SD7). | HYPOTHESIS | wniosek z 2.3; do sprawdzenia w części B (Step 21) |
| 2.5 | Biblioteka linkuje OpenSSL (`OpenSSL::SSL`, `OpenSSL::Crypto`), `yaml-cpp`, wątki i `dl`. | FACT | `extras/porting/linux/SuplaLinux.cmake`, `target_link_libraries` w `supla_linux` |
| 2.6 | Własna aplikacja C++ w `supla/` buduje się z tym submodułem bez zmian w nim. | UNVERIFIED | do sprawdzenia w Step 21 |

## 3. Cykl życia urządzenia

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 3.1 | Logika urządzenia składa się z Elementów (logika wewnętrzna) i Kanałów (to, co widzi użytkownik). Wszystkie Elementy powinny powstać przed startem urządzenia. | FACT | `docs/concepts/architecture.md`, „Elements and Channels”, „Initialization phase” |
| 3.2 | Urządzenie startuje przez `SuplaDevice.begin(...)`, a pracuje w pętli przez powtarzane `SuplaDevice.iterate()`. | FACT | `docs/concepts/architecture.md`, „Runtime phase”; `src/SuplaDevice.h:183`, `:218` |
| 3.3 | Biblioteka sama zarządza siecią i połączeniem z SUPLA Server, łącznie z ponownym łączeniem. Kod urządzenia nie powinien zarządzać siecią sam. | FACT | `LLM.md`, „Networking”, „Constraints and pitfalls” |
| 3.4 | Urządzenie łączy się tylko z SUPLA Server (nie z SUPLA Cloud), domyślnie przez TLS na porcie 2016. Port 2015 bez szyfrowania jest przestarzały. sd4linux zawsze używa TLS na porcie 2016. | FACT | `docs/concepts/architecture.md`, „Network ports and encryption”; `extras/examples/linux/README.md`, „Supla server connection” |
| 3.5 | `SuplaDevice.begin()` domyślnie używa protokołu 23. sd4linux domyślnie używa protokołu 27 (zakres 23–30). | FACT | `CHANGELOG.md` 26.12 („`SuplaDevice.begin()` still defaults to protocol 23”); `extras/examples/linux/README.md`, „Parameter `proto`” |
| 3.6 | Statusy urządzenia mają stałe kody, m.in. `STATUS_REGISTER_IN_PROGRESS` 10, `STATUS_REGISTERED_AND_READY` 17, `STATUS_CHANNEL_CONFLICT` 27, `STATUS_BAD_CREDENTIALS` 25, `STATUS_DEVICE_IS_DISABLED` 28, `STATUS_MISSING_CREDENTIALS` 32. | FACT | `src/SuplaDevice.h`, linie 22–59 |
| 3.7 | sd4linux obsługuje SIGINT, SIGTERM, SIGHUP i SIGQUIT jako żądanie zakończenia; przy zatrzymaniu zapisuje stan i konfigurację i kończy się kodem 0 (1, gdy końcowy zapis konfiguracji się nie uda). | FACT | `extras/examples/linux/README.md`, „GUID, AUTHKEY and persistent state files” |
| 3.8 | Punkt 3.7 dotyczy też własnej aplikacji opartej na tych samych plikach portu Linuksa. | HYPOTHESIS | obsługa sygnałów może być w `main.cpp` przykładu, a nie w bibliotece; do sprawdzenia w Step 21 |
| 3.9 | Kolejność wywołań Elementu: `onLoadConfig`, `onLoadState`, `onInit`, `onRegistered` (po każdej udanej rejestracji), a w pętli `iterateAlways` (zawsze), `iterateConnected` (tylko po rejestracji), `onTimer` (~10 ms), `onFastTimer` (~1 ms) i co jakiś czas `onSaveState`. Wszystkie muszą być nieblokujące. | FACT | `docs/concepts/element-lifecycle.md` |
| 3.10 | Z 3.9 wynika, że klient mostu w procesie SUPLA (plan Step 21) musi czytać socket bez blokowania pętli `iterate()`, np. w osobnym wątku albo z odpytywaniem nieblokującym. | HYPOTHESIS | wniosek z 3.9 |

## 4. Rejestracja i tożsamość (e-mail, serwer, GUID, AUTHKEY)

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 4.1 | Do rejestracji potrzebne są adres serwera i e-mail konta SUPLA (w sd4linux klucze `supla.server` i `supla.mail`, oba obowiązkowe). | FACT | `extras/examples/linux/README.md`, „Supla server connection” |
| 4.2 | `SuplaDevice` ma publiczne metody `setGUID`, `setAuthKey`, `setEmail`, `setServer`, `setName` oraz wariant `begin(GUID, …)`. Aplikacja może więc podać tożsamość sama, bez generowania jej przez bibliotekę. | FACT | `src/SuplaDevice.h`, linie 177–198 |
| 4.3 | Gdy obiekt konfiguracji nie zwraca GUID albo AUTHKEY, `SuplaDevice` wywołuje `cfg->generateGuidAndAuthkey()` i tworzy nową tożsamość. | FACT | `src/SuplaDevice.cpp`, linie 976–1004 |
| 4.4 | W sd4linux (`LinuxYamlConfig`) GUID i AUTHKEY są w pliku `guid_auth.yaml` w katalogu `state_files_path` (domyślnie `var/lib/supla-device`). Nazwy pliku nie da się zmienić, katalog tak. | FACT | `extras/examples/linux/README.md`, „GUID, AUTHKEY and persistent state files”; `extras/porting/linux/linux_yaml_config.cpp:104` |
| 4.5 | Pliki `guid_auth.yaml`, `config_storage.bin`, `state.bin` i `last_state.txt` są tworzone z trybem 0600, a przy przepisywaniu tryb jest zawężany do 0600. | FACT | jw. oraz `extras/porting/linux/linux_secure_file.cpp` (`kSecureFileMode`, `fchmod`) |
| 4.6 | `guid_auth.yaml` jest zapisywany funkcją `writeSecureFile` bez zapisu atomowego: plik jest otwierany, obcinany (`ftruncate`) i zapisywany w miejscu, bez `fsync` (`durable = false`). `config_storage.bin` jest zapisywany atomowo (`writeSecureFileAtomic`: plik tymczasowy, `fsync`, `rename`). | FACT | `extras/porting/linux/linux_yaml_config.cpp` (`saveGuidAuth`, linie ~3410–3430; `commit`, linie ~530–550); `extras/porting/linux/linux_secure_file.cpp`, linie 48–160 |
| 4.7 | GUID albo AUTHKEY o złej długości w `guid_auth.yaml` jest traktowany jak brak wartości (ostrzeżenie w logu), a błąd YAML jest tylko logowany. Według 4.3 prowadzi to do wygenerowania nowej tożsamości i nadpisania pliku, czyli do nowego urządzenia w SUPLI. | FACT | `extras/porting/linux/linux_yaml_config.cpp`, `loadGuidAuthFromPath` (linie ~3373–3405) i `generateGuidAndAuthkey` (linie 492–513) |
| 4.8 | Z 4.6 i 4.7 wynika, że przerwany zapis albo uszkodzony plik może zmienić tożsamość urządzenia. Własna aplikacja musi więc mieć własny magazyn tożsamości z zapisem atomowym i odmową startu przy uszkodzonym pliku (plan Step 21, `identity_store`). | FACT | wniosek z 4.3, 4.6, 4.7; decyzja w ADR 0001 |
| 4.9 | Uprawnienia katalogu: dokumentacja zaleca `chmod 700` dla katalogu stanu i `UMask=0077` dla usługi. | FACT | `extras/examples/linux/README.md`, „Running supla-device as a service” |
| 4.10 | Zachowanie SUPLA Cloud przy pierwszej rejestracji nowego GUID (np. czy trzeba włączyć rejestrację urządzeń w Cloud) nie jest opisane w przeczytanych plikach. | UNVERIFIED | wymaga testu z kontem SUPLA (`make e2e-cloud`) |

## 5. Kanały i ich numeracja

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 5.1 | Kanał ma Typ (ustalony w firmware, sprawdzany przy rejestracji, musi być stały) i Funkcję (wybieraną w Cloud, bez sprawdzania przy rejestracji). | FACT | `docs/concepts/channels.md`, „Channel type and function” |
| 5.2 | Domyślnie numery kanałów wynikają z kolejności tworzenia, a usunięcie kanału zagęszcza numerację. Dla bramek dokumentacja zaleca ręczną numerację (`setChannelNumber(...)`). | FACT | `docs/concepts/channels.md`, „Creation order”, „Manual channel numbering” |
| 5.3 | Serwer przyjmuje dodanie kanałów, a usunięcie, zmiana typu albo przestawienie bez numeracji powoduje „channel conflict”; ostatecznością jest usunięcie urządzenia z Cloud i ponowna rejestracja. | FACT | `docs/concepts/channels.md`, „Channel registration and conflicts”; `docs/concepts/architecture.md`, „Channel order and registration” |
| 5.4 | Limit protokołu to 128 kanałów na urządzenie (`SUPLA_CHANNELMAXCOUNT 128`). W konfiguracji sd4linux `channel_number` przyjmuje 0–127. | FACT | `src/supla-common/proto.h:398`; `extras/examples/linux/README.md`, „Common parameters” |
| 5.5 | Kanał można oznaczyć jako offline i online (`setStateOffline`, `setStateOnline`, `setStateOnlineAndNotAvailable`), co dokumentacja wskazuje jako przydatne dla bramek. | FACT | `src/supla/channels/channel.h:85–89`; `docs/concepts/channels.md`, „Channel state and updates” |
| 5.6 | Kanał jest widoczny w aplikacjach dopiero, gdy ma Funkcję inną niż „none”, lokalizację, włączone „Show on the Client’s devices” i dostęp przez identyfikator dostępu klienta. | FACT | `docs/concepts/channels.md`, „Channel visibility in client applications” |

## 6. Podurządzenia (subdevices)

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 6.1 | Kanał ma pole `SubDeviceId` (`Channel::setSubDeviceId(uint8_t)`), wysyłane serwerowi w strukturze rejestracji kanału. | FACT | `src/supla/channels/channel.h:382`; `src/supla/channels/channel.cpp:1734`, `:1865` |
| 6.2 | Szczegóły podurządzenia (nazwa, wersja oprogramowania, kod produktu, numer seryjny) urządzenie wysyła strukturą `TDS_SubdeviceDetails` przez `sendSubdeviceDetails`. Wywołanie `SUPLA_DS_CALL_SET_SUBDEVICE_DETAILS` istnieje od protokołu 25. | FACT | `src/supla-common/proto.h:302`, `:4249–4262`; `src/supla/protocol/supla_srpc.h:97` |
| 6.3 | W bibliotece podurządzenia stosuje `MultiDsHandlerBase` (wiele czujników DS18B20): każdy czujnik dostaje `SubDeviceId`, a szczegóły są wysyłane w `iterateConnected()` po jednym na iterację. | FACT | `src/supla/sensor/multi_ds_handler_base.cpp`, linie 200–225; `src/supla/sensor/multi_ds_sensor.h:36` |
| 6.4 | Parowanie podurządzeń z poziomu Cloud obsługuje interfejs `Supla::Device::SubdevicePairingHandler` (`startPairing`), z flagą urządzenia `SUPLA_DEVICE_FLAG_CALCFG_SUBDEVICE_PAIRING` od protokołu 25. | FACT | `src/supla/device/subdevice_pairing_handler.h`; `src/supla-common/proto.h:640`, `:2449` |
| 6.5 | Konfiguracja YAML sd4linux nie udostępnia `SubDeviceId` ani parowania podurządzeń; trzeba je ustawić w kodzie C++. | FACT | `extras/examples/linux/README.md`, „Common parameters” (lista parametrów bez `subdevice`) |
| 6.6 | Podurządzenia wymagają protokołu co najmniej 25, a domyślny `begin()` używa 23, więc aplikacja musi wywołać `begin` z wyższą wersją. | FACT | wniosek z 3.5 i 6.2 |
| 6.7 | SUPLA Cloud i aplikacje pokazują kanały z `SubDeviceId` jako osobne podurządzenia pod bramką. | UNVERIFIED | nie sprawdzono w repozytoriach Cloud i aplikacji; wymaga testu z kontem SUPLA |

## 7. Logowanie

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 7.1 | Biblioteka loguje przez makra `SUPLA_LOG_DEBUG/INFO/WARNING/ERROR` w stylu `printf`; logowanie da się wyłączyć przy kompilacji. | FACT | `LLM.md`, „Logging” |
| 7.2 | Na Linuksie `supla_vlog` w `extras/porting/linux/linux_log.c` wypisuje linię na standardowe wyjście (z czasem, poziomem i kodami kolorów ANSI) albo do syslog w trybach daemon i service. | FACT | `extras/porting/linux/linux_log.c`, funkcja `supla_vlog` |
| 7.3 | Biblioteka nie ma funkcji zwrotnej do przechwytywania logów; jedyną drogą zmiany jest podmiana `linux_log.c` własną implementacją `supla_vlog` przy linkowaniu albo przechwycenie standardowego wyjścia procesu. | HYPOTHESIS | wniosek z 7.2; do potwierdzenia w Step 21 |
| 7.4 | Plan U1 przekazuje standardowe wyjście procesu SUPLA przez filtr redagowania w `gateway run` (Step 19), więc logi biblioteki przechodzą przez ten filtr bez zmian w bibliotece. | FACT | `code-generation-plan.md`, Step 19; wniosek z 7.2 |
| 7.5 | Opcja `proto_verbose_log` włącza zrzuty pakietów SRPC, które mogą zawierać sekrety. Musi pozostać wyłączona. | FACT | `extras/examples/linux/README.md`, „Parameter `proto_verbose_log`” |

## 8. Wnioski dla części B

- Własna aplikacja C++ używa `SuplaDevice` z ręczną numeracją kanałów,
  protokołem co najmniej 25 i własnym magazynem tożsamości (ADR 0001).
- Budowa obrazu musi rozwiązać pobieranie zależności przez `FetchContent`
  (2.3, 2.4), żeby spełnić SD7. To otwarty punkt dla Step 21 i Step 23.
- Prezentacja kanałów i podurządzeń w Cloud i aplikacjach (5.6, 6.7) jest do
  sprawdzenia w `make e2e-cloud` z kontem autora.
