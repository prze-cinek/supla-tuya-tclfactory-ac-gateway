# ADR 0001: Model urządzenia SUPLA dla bramki klimatyzatorów

- **Status:** zaakceptowany (autor, po podsumowaniu A–G Faz 0 i 1: „Start Part B with all proposed adjustments and range size 16”)
- **Data:** 2026-12-10
- **Zmiana:** 2026-12-11 (Step 26, decyzja autora po punkcie kontrolnym szkieletu): termometr główny w drugim numerze zakresu, `SubDeviceId` liczony w rdzeniu ze wszystkich przydziałów (punkty 2 i 3)
- **Zmiana:** 2026-12-11 (jednostka U4, Faza 5, BR1.2, BR1.12): `SubDeviceId` zapisany w przydziale w `channels.json`, a zwolnione zakresy wracają do puli (punkt 3, poprawka niżej)
- **Wymagania:** FR5.2, FR5.4, FR5.5, BR1.2, BR1.3, BR6.1, NFR3.4
- **Źródła:** `docs/research/supla-device-analysis.md` (dalej „SDA”),
  `docs/research/supla-hvac-model.md` („HVM”),
  `docs/research/z2s-gateway-pattern.md` („Z2S”); `supla-device` `v26.12`

Etykiety jak w dokumentach badawczych: `FACT`, `UNVERIFIED`, `HYPOTHESIS`,
`REQUIRES_PHYSICAL_DEVICE`.

## Kontekst

Bramka ma obsłużyć kilka klimatyzatorów (autor ma trzy) w jednym kontenerze.
Każdy klimatyzator potrzebuje kanału HVAC, a później kanałów dodatkowych
(FR5.3). Zmiana kolejności w YAML nie może zmienić numerów kanałów ani
tożsamości (FR2, BR1.2). Restart nie może tworzyć nowego urządzenia SUPLA
(FR5.5).

Fakty, na których opiera się decyzja:

- Limit protokołu to 128 kanałów na urządzenie (`FACT`, SDA 5.4).
- Serwer przyjmuje dodanie kanałów, a usunięcie, zmiana typu albo
  przenumerowanie daje konflikt kanałów (`FACT`, SDA 5.3).
- Biblioteka pozwala ręcznie ustawić numer kanału (`FACT`, SDA 5.2) i
  identyfikator podurządzenia `SubDeviceId` z opisem podurządzenia (`FACT`,
  SDA 6.1–6.2). Podurządzenia wymagają protokołu co najmniej 25 (`FACT`,
  SDA 6.6).
- Z2S używa wzorca „jedno urządzenie fizyczne = jedno podurządzenie SUPLA z
  kilkoma kanałami” (`FACT`, Z2S 2.1, 2.7).
- Magazyn tożsamości sd4linux zapisuje `guid_auth.yaml` bez zapisu atomowego,
  a uszkodzony plik prowadzi do wygenerowania nowej tożsamości (`FACT`,
  SDA 4.6–4.7).

## Decyzja

1. **Jedna bramka, klimatyzatory jako podurządzenia.** Proces SUPLA rejestruje
   jedno urządzenie SUPLA (jeden GUID i AUTHKEY). Każdy klimatyzator jest
   podurządzeniem z własnym `SubDeviceId` i opisem (`TDS_SubdeviceDetails`:
   nazwa z `gateway.yaml`, numer seryjny z identyfikatora `id` z konfiguracji,
   nigdy z Tuya `device_id`). Proces SUPLA startuje z protokołem co najmniej
   25.
2. **Stałe numery kanałów z zakresu.** Każde urządzenie dostaje trwały zakres
   kanałów z `channels.json` (BR1.2, BR1.3). Kanał HVAC to pierwszy numer
   zakresu, a drugi numer to kanał termometru (`Supla::Sensor::VirtualThermometer`)
   ustawiony jako termometr główny kanału HVAC (`setMainThermometerChannelNo`).
   Kolejne numery są dla kanałów dodatkowych w stałej kolejności. Oba kanały
   mają ten sam `SubDeviceId`. Numer kanału jest zawsze ustawiany ręcznie
   (`setChannelNumber`). Przy zakresie o wielkości 1 kanał termometru nie
   powstaje, a proces SUPLA zapisuje ostrzeżenie w logu (Step 26).
3. **`SubDeviceId` liczony w rdzeniu ze wszystkich przydziałów.** `SubDeviceId`
   to pozycja zakresu urządzenia wśród wszystkich zakresów w `channels.json`
   (aktywnych i zarezerwowanych), w kolejności rosnących `first`, liczona od 1.
   Liczy go rdzeń w Pythonie (`gateway/registry.py`, `subdevice_ids`) i wysyła
   w polu `subdevice_id` wpisu urządzenia w `snapshot` mostu (rozszerzenie C3 v1,
   `contracts/bridge-v1.schema.json`). Zakresy nie są usuwane (wyłączone albo
   usunięte z YAML urządzenie rezerwuje zakres, BR1.4), więc numer się nie
   zmienia, także gdy inne urządzenie zniknie z `gateway.yaml` albo ma błąd
   konfiguracji. Przy 128 kanałach mieści się w `uint8_t`. Nie dodajemy nowego
   pola do `ChannelAllocation` ani do `channels.json`.

   **Poprawka pkt 3 (U4, Faza 5).** Opis wyżej dotyczy szkieletu (U1). Od U4
   obowiązuje:
   - `SubDeviceId` jest polem przydziału (`ChannelAllocation.subdevice_id`,
     `subdeviceId` w `channels.json` w formacie 2) i jest zapisany raz, przy
     przydziale. Rdzeń go nie przelicza (`gateway/registry/channels.py`,
     `subdevice_ids` czyta zapisane wartości). Most wysyła go dalej w polu
     `subdevice_id` wpisu `snapshot` (od U5 w schemacie
     `contracts/bridge-v2.schema.json`, który zastąpił
     `contracts/bridge-v1.schema.json`; ADR 0004).
   - Nowy przydział dostaje najniższy wolny zakres w limicie 128 kanałów i
     najniższy wolny `SubDeviceId`.
   - Wyłączone, usunięte z panelu albo brakujące w konfiguracji urządzenie
     dalej rezerwuje zakres i `SubDeviceId` (BR1.4, BR1.11). Rezerwację zwalnia
     tylko `release_reservation` z potwierdzeniem identyfikatora. Zwolniony
     zakres i jego `SubDeviceId` wracają do puli i może je dostać następne
     nowe urządzenie. Numery pozostałych urządzeń się nie zmieniają (S20).
   - Plik z U1 (bez `subdeviceId`) jest migrowany raz przy starcie obrazu z U4:
     każdy przydział dostaje numer z pozycji zakresu, czyli tę samą wartość, którą
     liczył szkielet. Stara wersja zostaje w `channels.json.v1.bak`.
   - Ponowne użycie zwolnionego `SubDeviceId` przez inne urządzenie może w SUPLA
     Cloud pokazać stare podurządzenie z nowymi kanałami (`HYPOTHESIS`, R6).
     Zwolnienie rezerwacji jest więc świadomą decyzją autora.

   Uwaga o profilach (C2): `scale` w profilu nadal jest potęgą dziesięciu
   (wartość modelu = wartość DP / 10^`scale`), tak jak w schemacie C2 z U1.
   U4 nie zmienia tej reguły (`gateway/profiles/library.py`).
4. **Domyślna wielkość zakresu to 16.** Decyzja autora po Fazie 1, przed
   pierwszą rejestracją. 16 kanałów mieści kanał HVAC, termometr, prędkość
   wentylatora i swing (4 kanały dla MVP i funkcji S), wszystkie 7 funkcji
   dodatkowych (C) i 5 numerów zapasu. 128 / 16 = 8 klimatyzatorów na
   bramkę. Wartość dalej da się zmienić kluczem `gateway.channels.range_size`
   (zmienna `GATEWAY_CHANNEL_RANGE_SIZE`), ale tylko dla nowych przydziałów
   (BR1.2).
5. **Własny magazyn tożsamości.** GUID i AUTHKEY są na wolumenie `/data`:
   - tworzone raz, z `umask 077`, w trybie 0600, w katalogu 0700;
   - zapisywane atomowo: plik tymczasowy w tym samym katalogu, `fsync`,
     `rename`, `fsync` katalogu (tak jak `writeSecureFileAtomic` w
     bibliotece, SDA 4.6);
   - przy starcie sprawdzane (format i długość); plik uszkodzony albo
     niekompletny kończy start błędem z instrukcją i nigdy nie jest
     nadpisany ani wygenerowany na nowo;
   - przekazywane bibliotece przez `setGUID` i `setAuthKey` (SDA 4.2) albo
     przez backend konfiguracji, który czyta już sprawdzony plik. Wybór
     sposobu należy do Step 21; warunek jest jeden: biblioteka nie może sama
     wygenerować tożsamości.
6. **Ponowna rejestracja tylko świadomie.** Nowa tożsamość powstaje tylko,
   gdy plików nie ma wcale (pierwszy start) albo gdy autor usunie je według
   dokumentacji (FR5.6).

## Rozważone alternatywy

### A. Jedno urządzenie SUPLA, wszystkie kanały bez podurządzeń

- Plusy: najprostsze; działa na każdym protokole od 21; nie zależy od
  obsługi podurządzeń w Cloud i aplikacjach.
- Minusy: w aplikacji wszystkie kanały wszystkich klimatyzatorów są w
  jednym urządzeniu, bez grupowania; usunięcie klimatyzatora z Cloud
  dotyczy pojedynczych kanałów, a nie całego urządzenia.
- Odrzucone, bo opis projektu preferuje model bramki z podurządzeniami, a
  biblioteka go obsługuje (SDA 6.1–6.4). Zostaje jako plan awaryjny (patrz
  „Ryzyka”).

### B. Jedno urządzenie z podurządzeniami (wybrane)

Opis w „Decyzji”.

### C. Osobne urządzenie SUPLA dla każdego klimatyzatora

Każdy klimatyzator to osobny proces SUPLA z własnym GUID i AUTHKEY.

- Plusy: pełna izolacja w Cloud; limit 128 kanałów na klimatyzator.
- Minusy: N połączeń TLS do serwera, N procesów C++ do nadzorowania, N
  magazynów tożsamości; dodanie klimatyzatora to nowa rejestracja urządzenia.
  Sprzeczne z hipotezą „jeden proces C++” z opisu projektu i z modelem
  procesów U1 (jeden proces SUPLA nadzorowany przez `gateway run`).
- Odrzucone.

### D. Tożsamość przez magazyn biblioteki (`LinuxYamlConfig`)

- Plusy: brak własnego kodu.
- Minusy: zapis nieatomowy i automatyczne wygenerowanie nowej tożsamości przy
  uszkodzonym pliku (SDA 4.6–4.7) łamią FR5.5.
- Odrzucone dla GUID i AUTHKEY. Backend biblioteki może dalej przechowywać
  konfigurację kanałów (`config_storage.bin`, zapis atomowy).

## Konsekwencje

- Pierwsza rejestracja w Cloud musi już używać podurządzeń. Późniejsza zmiana
  z A na B (albo odwrotnie) zmienia strukturę zarejestrowanych kanałów i może
  dać konflikt kanałów (`HYPOTHESIS`, wniosek z SDA 5.3 i 6.1).
- `make e2e-cloud` (Step 24) używa osobnego wolumenu, więc test modelu B w
  Cloud nie dotyka docelowej rejestracji.
- Przy zakresie 16 jedna bramka obsługuje najwyżej 8 klimatyzatorów (autor
  ma trzy). Każdy klimatyzator ma miejsce na wszystkie 11 kanałów (4 dla MVP
  i S, 7 funkcji C). Wcześniejsza propozycja (zakres 8, 16 klimatyzatorów)
  nie mieściła wszystkich funkcji C i została odrzucona przez autora.
  Zmiana `range_size` działa tylko dla nowych przydziałów (BR1.2), więc dla
  już przydzielonych klimatyzatorów jest wiążąca.
- Szkielet (część B) dostaje `SubDeviceId` w polu `subdevice_id` wiadomości
  `snapshot` mostu, wysyła `TDS_SubdeviceDetails` po rejestracji i wywołuje
  `begin(27)`. Pierwsza wersja liczyła numer w procesie SUPLA tylko z urządzeń
  obecnych w `snapshot`; usunięcie urządzenia z YAML przesuwało wtedy numery
  pozostałych (uwaga Major z recenzji kodu, poprawione w Step 26).
- Termometr główny w drugim numerze zakresu jest wymagany: test autora w SUPLA
  Cloud (2026-12-11) pokazał przy kanale HVAC bez termometru komunikat
  „Główny termometr musi być ustawiony by termostat działał”.
- Liczba funkcji dostępnych w konkretnym klimatyzatorze nie jest znana
  (`REQUIRES_PHYSICAL_DEVICE`).

## Ryzyka i otwarte punkty

| # | Twierdzenie | Etykieta |
|---|---|---|
| R1 | SUPLA Cloud i aplikacje pokazują podurządzenia z kanałem HVAC poprawnie. | UNVERIFIED (SDA 6.7, Z2S 4.1); sprawdzenie w `make e2e-cloud` |
| R2 | Kanał HVAC bez przypisanego termometru nie działa poprawnie: aplikacja pokazuje „Główny termometr musi być ustawiony by termostat działał”. Dlatego drugi numer zakresu ma kanał termometru. | FACT: test autora `make e2e-cloud`, 2026-12-11 (HVM 3.1) |
| R5 | Po zmianie układu kanałów (nowy kanał termometru) urządzenie zarejestrowane wcześniej w SUPLA Cloud przyjmuje nowy kanał bez konfliktu i bierze termometr główny z konfiguracji urządzenia. | UNVERIFIED; sprawdzenie w następnym `make e2e-cloud` |
| R3 | Jeśli R1 się nie potwierdzi, wracamy do alternatywy A przed pierwszą docelową rejestracją; zmiana dotyczy tylko kodu procesu SUPLA. | HYPOTHESIS |
| R4 | Kolejność wysyłania szczegółów podurządzeń (po jednym na iterację, jak w bibliotece i Z2S) wystarcza dla kilku klimatyzatorów. | HYPOTHESIS (SDA 6.3, Z2S 2.2) |
| R6 | Zwolniony `SubDeviceId` dany innemu urządzeniu może w SUPLA Cloud połączyć się ze starym podurządzeniem (nazwa, historia). | HYPOTHESIS; zwolnienie tylko świadomie, przez `release_reservation` |
