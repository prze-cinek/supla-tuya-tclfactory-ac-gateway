# Stan projektu

Bramka SUPLA dla klimatyzatorów opartych na Tuya (lokalnie przez Tuya LAN,
bez chmury w normalnej pracy). Ten plik mówi, co działa, co trzeba jeszcze
sprawdzić na urządzeniach i co przyniosły ostatnie wydania. Aktualizujemy go
przed każdym wydaniem (FR12.1, BR8.2). Pełna lista zmian: `CHANGELOG.md`.

Fazy 0-9 i wydania do 0.1.23 są w
[docs/archive/project-status-0.1.23.md](docs/archive/project-status-0.1.23.md).
Gdy sekcja „Ostatnie wydania” urośnie ponad ok. 15 wpisów, najstarsze
przenosimy do nowego pliku w `docs/archive/`.

Ścieżki `aidlc/...` w tym pliku i w ADR prowadzą do lokalnego zapisu AI-DLC,
który nie jest częścią repozytorium (ignoruje go `.gitignore`).

Oznaczenia w dokumentach badawczych i ADR:

- `FACT`: potwierdzone źródłem (plik i tag albo link).
- `UNVERIFIED`: nie udało się potwierdzić ze źródeł.
- `HYPOTHESIS`: przypuszczenie do sprawdzenia.
- `REQUIRES_PHYSICAL_DEVICE`: da się potwierdzić tylko na fizycznym urządzeniu.

## Co działa

- Dwa modele mają działający profil, z głównymi zapisami sprawdzonymi na
  urządzeniach: `AC-like-Fresh` (protokół 3.3) i `AC-like-Teta` (3.5). Inne
  zaczynają od `diagnostic-only` i kreatora capture.
- SUPLA: termostat z harmonogramem, termometr, suwaki i przełączniki z
  profilu, informacja o nowej wersji.
- Panel lokalny: sterowanie, historia temperatury, zużycie energii Tety,
  kreatory nowego urządzenia i capture, diagnostyka, kopie zapasowe, tryb TV.
- Obraz dla amd64 i arm64 na `ghcr.io`, publikowany po komplecie testów.

## Do sprawdzenia na urządzeniach

Każdy punkt to `REQUIRES_PHYSICAL_DEVICE`. Po sprawdzeniu odhacz punkt i popraw
poziom dowodu w profilu.

### Teta

- [x] **Ciche komendy (DP 16).** Sprawdzone 2026-12-24: z włączonymi „Cichymi
  komendami” Teta nie piszczy.
- [ ] **Ochrona przed pleśnią (DP 9) i łagodny nawiew (DP 123).** Włącz i wyłącz
  oba z panelu.
- [ ] **Zestaw DP.** Po wyłączeniu i włączeniu urządzenia nie ma komunikatu o
  zmianie DP.

### Fresh

- [ ] **Eco, podświetlenie, UV i łagodny nawiew (bity DP 123).** Włącz i wyłącz
  każdy z panelu; łagodny nawiew tylko w chłodzeniu.

### SUPLA i komputer

- [ ] **Restart.** Przy włączonym harmonogramie zrób `docker compose restart`:
  klimatyzator nie dostaje zbędnej komendy, a harmonogram dalej działa.
- [ ] **Odliczanie.** „Chłodź przez godzinę” wyłącza urządzenie po czasie.
- [ ] **Nowa wersja w SUPLA Cloud.** Strona bramki pokazuje, że jest nowsza
  wersja; „Zaktualizuj firmware” zostaje odrzucone.
- [ ] **Protokół 30 SUPLI** (0.1.37): rejestracja, sterowanie, harmonogram
  tygodniowy i odliczanie na prawdziwym koncie.
- [ ] **Termostat według termometru w pokoju**, po udanej pierwszej próbie:
  odłączony termometr, restart bramki w trakcie grzania, chłodzenie, odczyt
  „z sieci domowej” (SupLAN).
- [ ] **Tryb TV** (`#/tv`) na prawdziwym telewizorze.
- [ ] **Raspberry Pi 4 lub 5** z systemem 64-bitowym (obraz arm64 testuje tylko
  serwer GitHuba).

### Sprawdzone przez autora 2026-12-28

- Termometr w pokoju i „Steruj klimatyzatorem”: pierwsza próba udana.

### Sprawdzone przez autora 2026-12-23

- Energia Tety zgadza się z licznikiem (DP 127-129: `device_read`).
- Żaluzje Fresha i Tety ustawiają się tak jak na rysunku w panelu
  (`device_confirmed_change`, `write`).
- Ustawienie wybrane przy wyłączonym Freshu czeka na włączenie, bez `E0`.

## Otwarte decyzje

- Wykluczenie `third_party/nlohmann-json/docs` ze skanu OSV czeka na zgodę
  autora (powód w `SECURITY.md`).
- Aktualizacja bramki przyciskiem w panelu (etap 2): na razie niepotrzebna.
- Termostat w pokoju: czy SUPLA ma pokazywać progi i „czeka” zamiast stanu
  klimatyzatora; plan w `docs/next-steps/suplan-and-room-sensor.md`.

## Ostatnie wydania

| Zakres | Stan | Wydanie |
|---|---|---|
| Poprawki po przeglądzie projektu: restart SUPLI, harmonogram, odliczanie, połączenie, healthcheck; stałe miejsca funkcji w panelu (poza workflow AI-DLC) | ukończone; testy zielone (Python 1214; C++ 176/176; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.24 (v0.1.24) |
| Dalsze poprawki po przeglądzie: jednoczesne zmiany urządzeń, historia przy pełnym dysku, długie logi SUPLI, DNS rebinding (poza workflow AI-DLC) | ukończone; testy zielone (Python 1239; C++ 176/176; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.25 (v0.1.25) |
| Trzecia grupa poprawek po przeglądzie: kopie zapasowe, brak `identity`, zegar historii, DXF, podgląd na żywo, wydania po kontrolach (poza workflow AI-DLC) | ukończone; testy zielone (Python 1254; C++ 178/178; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.26 (v0.1.26) |
| Obraz arm64 i zrzuty panelu w README (poza workflow AI-DLC) | ukończone; testy zielone (Python 1255; C++ 178/178; panel JS 97; przeglądarka 34; kontener 23 na amd64 i 23 na arm64 w GitHub Actions) | wydanie 0.1.27 (v0.1.27) |
| Zakres temperatur w SUPLI z profilu, szukanie urządzeń 3.5, sprzątanie obrazów na ghcr.io (poza workflow AI-DLC) | ukończone; testy zielone (Python 1270; C++ 182/182; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.28 (v0.1.28) |
| Informacja o nowej wersji w panelu i w SUPLA Cloud (poza workflow AI-DLC) | ukończone; testy zielone (Python 1292; C++ 190/190; panel JS 97; przeglądarka 40; kontener 23) | wydanie 0.1.29 (v0.1.29) |
| Ciche komendy Tety, plan: termometr z pokoju i SupLAN (poza workflow AI-DLC) | ukończone; testy zielone (Python 1293; C++ 190/190; panel JS 97; przeglądarka 40; kontener 23) | wydanie 0.1.30 (v0.1.30) |
| Położenie żaluzji Fresha i Tety, rysunki w ustawieniach panelu, zdjęcie wyłączonego klimatyzatora (poza workflow AI-DLC) | ukończone; testy zielone (Python 1305; C++ 190/190; panel JS 99; przeglądarka 40; kontener 23) | wydanie 0.1.31 (v0.1.31) |
| Panel: łagodna zmiana zdjęcia i odświeżanie po aktualizacji bramki (poza workflow AI-DLC) | ukończone; testy zielone (Python 1305; C++ 190/190; panel JS 100; przeglądarka 41; kontener 23) | wydanie 0.1.32 (v0.1.32) |
| Ustawienia przy wyłączonym klimatyzatorze czekają na jego włączenie (poza workflow AI-DLC) | ukończone; testy zielone (Python 1325; C++ 190/190; panel JS 102; przeglądarka 42; kontener 23); na urządzeniach niesprawdzone | wydanie 0.1.33 (v0.1.33) |
| Panel: nowy język to pliki tekstów i jeden wiersz (poza workflow AI-DLC) | ukończone; testy zielone (Python 1326; C++ 190/190; panel JS 103; przeglądarka 43; kontener 23) | wydanie 0.1.34 (v0.1.34) |
| Energia Tety: kafel i wykres; nazwy znanych DP; bez fałszywego ostrzeżenia o DP (poza workflow AI-DLC) | ukończone; testy zielone (Python 1342; C++ 190/190; panel JS 105; przeglądarka 44; kontener 23) | wydanie 0.1.35 (v0.1.35) |
| Podział `core.py` na pakiet, krótszy stan projektu, dokumenty przed forum; energia Tety i żaluzje potwierdzone (poza workflow AI-DLC) | ukończone; testy zielone (Python 1342; C++ 190/190; panel JS 105; przeglądarka 44; kontener 23) | wydanie 0.1.36 (v0.1.36) |
| SUPLA: protokół 30 z powrotem do 27, program próbny SupLAN, licencja obrazu, archiwum źródeł, statystyki pobrań (poza workflow AI-DLC) | ukończone; testy zielone (Python 1379; C++ 191/191; panel JS 105; przeglądarka 44; kontener 23); na prawdziwym koncie SUPLA niesprawdzone | wydanie 0.1.37 (v0.1.37) |
| Termometr w pokoju z innego urządzenia SUPLI i termostat według niego, grzanie i chłodzenie (poza workflow AI-DLC) | ukończone; testy zielone (Python 1423; C++ 198/198; panel JS 107; przeglądarka 46; kontener 23); pierwsza próba autora udana | wydanie 0.1.38 (v0.1.38) |

### Poprawki po przeglądzie projektu (2026-12-22, wydanie 0.1.24)

- Start procesu SUPLA nie wysyła komendy: `StartCloud` po `Begin` ponownie
  stosuje stan potwierdzony (`supla/tests/hvac_restart_test.cc`).
- Harmonogram zostaje włączony po restarcie (`<kanał>_gw_sched_on` w
  `data/supla/config.json`); odliczanie przeżywa potwierdzenie komendy, ale
  nie restart bramki.
- Wykładnik odstępu ponownych prób jest ograniczony (klimatyzator wraca po
  dowolnie długiej przerwie). Zerwanie połączenia zgłasza `on_lost`; zapis
  jest powtarzany raz i tylko po `TransportNotSentError`.
- `gateway health` ładuje tylko `gateway/healthcheck.py`; obraz ma
  skompilowane moduły Pythona.
- Panel S3: stałe miejsce każdej funkcji (`FEATURES` w `device.js`).
- `UNVERIFIED`: restart, harmonogram i odliczanie na prawdziwym
  klimatyzatorze.

### Dalsze poprawki po przeglądzie (2026-12-22, wydanie 0.1.25)

- Zmiany urządzeń i ich plików idą kolejno (`one_change_at_a_time` w
  `gateway/core/base.py`; `tests/core/test_concurrent_changes.py`).
- Historia: pełny dysk lub błąd wolumenu nie odkłada pliku; próbki czekają w
  pamięci (do 20 000), otwarcie jest ponawiane co 5 minut. Wynik
  `quick_check` jest sprawdzany.
- Linia logu procesu SUPLA powyżej 64 KiB jest pomijana z ostrzeżeniem i nie
  przerywa nadzoru.
- Panel bez hasła obsługuje tylko adresy lokalne i hosty z
  `GATEWAY_PANEL_PUBLIC_ORIGIN` (DNS rebinding).

### Trzecia grupa poprawek po przeglądzie (2026-12-22, wydanie 0.1.26)

- Przywracanie kopii odkłada stare pliki `history.sqlite3-wal`, `-shm` i
  `-journal`; kopia ponad limity przywracania jest odrzucana przy tworzeniu;
  rodzaj magazynu sekretów jest czytany z `store.enc`.
- Brak `identity` przy zarejestrowanych kanałach zatrzymuje proces SUPLA
  (`identity_missing`). Nowe urządzenie wymaga usunięcia także
  `channels-registered.json`.
- Częściowo wysłany komunikat do rdzenia kończy połączenie i proces łączy
  się ponownie.
- Historia: zły zegar usuwa najwyżej jeden dzień próbek na godzinę.
- DXF: ogromny kąt łuku nie zawiesza konwersji.
- Podgląd surowych wartości: ping liczony od ostatniego zapisu do klienta.
- `release.yml` publikuje obraz dopiero po kontrolach z `ci.yml`
  (`workflow_call`).

### Obraz arm64 i zrzuty w README (2026-12-22, wydanie 0.1.27)

- `release.yml` buduje i testuje amd64 i arm64 na maszynach o tej
  architekturze (`ubuntu-24.04`, `ubuntu-24.04-arm`), wysyła `X.Y.Z-<arch>`,
  a `X.Y.Z` i `latest` łączą oba obrazy. `ci.yml` sprawdza obie architektury.
- Na płytce ARM z prawdziwym klimatyzatorem nie sprawdzono
  (`REQUIRES_PHYSICAL_DEVICE`).
- Zrzuty panelu (`docs/img/`) powstały na symulowanych urządzeniach.

### Zakres temperatur i szukanie urządzeń 3.5 (2026-12-22, wydanie 0.1.28)

- Kanał HVAC dostaje zakres z profilu (`GatewayHvac::SetRange`); to parametr
  tylko do odczytu, więc biblioteka poprawia go w SUPLA Cloud po rejestracji.
- Biblioteka odrzuca cały harmonogram z jednym programem spoza zakresu,
  dlatego programy z chmury i z pliku są przesuwane do granicy.
- W trybie auto obie nastawy mieszczą się w zakresie; z SUPLI da się ustawić
  17–30 °C.
- `discover` wysyła co 2 s zapytanie na port 7000 (`REQ_DEVINFO`), na które
  czekają urządzenia z protokołem 3.5.
- `release.yml` zostawia na ghcr.io cztery najnowsze wersje
  (`tools/prune_images.py`).
- `UNVERIFIED`: zakres i harmonogram w aplikacji SUPLA, szukanie urządzenia
  3.5 w prawdziwej sieci, pierwsze sprzątanie obrazów.

### Informacja o nowej wersji (2026-12-22, wydanie 0.1.29)

- `gateway/updates.py`: minutę po starcie, a potem raz dziennie (po błędzie co
  godzinę) lista wersji obrazu z ghcr.io, bez logowania i bez danych bramki.
  `GATEWAY_UPDATE_CHECK=false` wyłącza sprawdzanie.
- Panel: karta „Wersja bramki” na ekranie Status, kropka w menu, pomoc „Jak
  zaktualizować bramkę?”.
- SUPLA Cloud: `check_update` / `update_info` w C3 i
  `supla/src/update_check.cc`. Ustawiana jest tylko flaga urządzenia, bez
  polityki aktualizacji; protokół zostaje w wersji 27. „Zaktualizuj firmware”
  w SUPLA Cloud jest odrzucane.
- Niesprawdzone na żywo: przyciski na stronie bramki w SUPLA Cloud.
- Etap 2 (aktualizacja przyciskiem przez pomocnika na NAS-ie): niezaczęty.

### Plan na później: termometr z pokoju i SupLAN (2026-12-22)

- `docs/next-steps/suplan-and-room-sensor.md`: termometr spoza
  klimatyzatora mówi mu „grzej” albo „nie grzej” (dwa progi), źródła
  temperatury, stan SupLAN i etapy. Niezaczęte; wersja bez kodu to reakcje w SUPLA Cloud.

### Ciche komendy Tety (2026-12-22, wydanie 0.1.30)

- AC-like-Teta: `quiet_command` z DP 16 = `false`; ustawienie „Ciche komendy”
  w S7, domyślnie wyłączone.
- Potwierdzone przez autora na urządzeniu 2026-12-24: Teta wtedy nie piszczy.

### Położenie żaluzji, rysunki w ustawieniach i drugie zdjęcie (2026-12-22, wydanie 0.1.31)

- AC-like-Fresh (DP 126 i 127) i AC-like-Teta (DP 31 i 34, wspólne z
  wachlowaniem): po pięć położeń góra–dół i lewo–prawo, `local_only`, bez
  kanału SUPLA. Pole profilu `read_as` sprawia, że na Tecie położenie czyta
  się jako wachlowanie wyłączone i odwrotnie.
- `UNVERIFIED` na obu urządzeniach: czy żaluzje ustawiają się zgodnie z
  opisem. Na Freshu tuya-local nazywa osie odwrotnie niż sprawdzenie autora.
- Drugie, niewymagane zdjęcie urządzenia „gdy wyłączony” (`image_off`,
  `POST /devices/{id}/image?power=off`); jedyne zdjęcie widać zawsze.
- Panel S3: rysunki na kaflach „Ustawień” (`option-picture.js`), „Odczyty”
  pod „Funkcjami” na szerokim ekranie.

### Łagodna zmiana zdjęcia i odświeżanie panelu (2026-12-23, wydanie 0.1.32)

- Dwa zdjęcia urządzenia przenikają się przez 0,8 s (`components/picture.js`,
  `plus-lighter`: wspólna część nie przygasa); bez animacji przy ograniczeniu
  ruchu w systemie.
- `services/version.js`: gdy `GET /status` poda inną wersję niż przy starcie
  strony, panel wczytuje się od nowa; nie podczas wpisywania, w oknie
  dialogowym, w S7 ani w kreatorach. Działa od następnej aktualizacji.

### Ustawienia przy wyłączonym klimatyzatorze (2026-12-23, wydanie 0.1.33)

- Zgłoszenie autora: świeże powietrze ustawione w panelu przy wyłączonym
  Freshu uruchomiło urządzenie i pokazało E0. `FACT` (log bramki): zapisany
  został tylko DP 102, a DP 1 został `false`. Przyczyna E0: `UNVERIFIED`.
- Decyzja autora: wszystkie ustawienia czekają na włączenie. `StateSync`
  zapamiętuje je (`HeldValue`, `data/held-settings.json`) i zapisuje 2 s po
  odczycie `power` = `true`; SUPLA pokazuje zapamiętane wartości.
- Do sprawdzenia na urządzeniach: Fresh i Teta, włączenie z panelu, SUPLI i
  pilota.

### Języki panelu (2026-12-23, wydanie 0.1.34)

- Jedna lista języków: `services/languages.js`; język z `complete: false`
  dostaje angielskie teksty tam, gdzie brakuje własnych; przy ponad trzech
  językach przełącznik jest listą. Przepis: `docs/dev/how-to.pl.md`.
- Obrazy 0.1.32 i 0.1.33 nie trafiły na `ghcr.io`: zawiodły testy zależne od
  czasu (limit 50 ms na serwerze GitHuba, odpowiedź `docker exec` z zabijanego
  kontenera), oba poprawione.

### Zużycie energii Tety i nazwy DP (2026-12-23, wydanie 0.1.35)

- `gateway/energy.py` sumuje okna pomiaru z DP 127–129 (`profile.energy`):
  dzisiaj, wczoraj i 30 dni w „Odczytach”; historia ma widok energii (średnia
  moc, zużycie na godzinę albo dzień, CSV). `HYPOTHESIS`: skala DP 127, do
  porównania z licznikiem energii (`REQUIRES_PHYSICAL_DEVICE`).
- Kafle częstotliwości sprężarki i wentylatora zewnętrznego ukryte: urządzenie
  nie odnawia tych wartości podczas pracy.
- `profile.known_dps`: nazwy DP, które nie są funkcjami, w tabeli surowych DP.
- Brak DP w odczycie wyłączonej jednostki nie jest już zmianą zestawu DP.

### Porządki w kodzie i potwierdzone próby (2026-12-23, wydanie 0.1.36)

- `gateway/core.py` jest pakietem `gateway/core/`: jeden plik na obszar, części
  składają się na `CoreRuntime`. Treść metod, API i nazwy w logach bez zmian.
- `PROJECT_STATUS.md` ma obecny stan i listę sprawdzeń; wpisy do 0.1.23 są w
  `docs/archive/`.
- Próby autora na urządzeniach: energia Tety, położenie żaluzji Fresha i Tety,
  ustawienie przy wyłączonym Freshu.
- Szkic posta na forum: `docs/next-steps/forum-post.md`.

### Protokół 30 SUPLI i próba SupLAN (2026-12-28, wydanie 0.1.37)

- Bramka rejestruje się z protokołem 30 (`kSuplaProtocolVersion`). Gdy serwer
  go odrzuci (`supla-core` starszy niż v26.12), ten sam proces łączy się
  ponownie z 27; każdy start zaczyna od 30, nic nie trafia na dysk. Sprawdzone
  z udawanym serwerem o protokole 29, nie na prawdziwym koncie.
- SupLAN w bramce jest wyłączony. `supla/probe/` (`make suplan-probe`) to osobne
  urządzenie do próby odczytu, poza obrazem.
- Wydanie na GitHubie dostaje archiwum źródeł (`tools/release_source.py`);
  pobrania obrazu dzień po dniu są na gałęzi `stats`.

### Termometr w pokoju i termostat (2026-12-28, wydanie 0.1.38)

- Proces SUPLA czyta termometr innego urządzenia (`supla/src/room_thermometer.cc`,
  przez serwer albo SupLAN) i podaje go mostem (`room_sensors`,
  `room_reading`); `gateway/room.py` liczy decyzję z dwóch progów.
- `gateway/thermostat.py` to sama logika termostatu, `gateway/core/room.py`
  łączy ją ze stanem i komendami (źródło `room`). Domyślnie wyłączony; stan w
  `data/thermostat.json`, poza kopią zapasową.
- Zmiana zasilania, trybu albo temperatury spoza termostatu, także z
  harmonogramu SUPLI, wstrzymuje go. Następny krok: harmonogram przesuwa progi
  (etap B2 w `docs/next-steps/suplan-and-room-sensor.md`).

---

## Szablon podsumowania A–G

Po większym etapie autor dostaje podsumowanie w tym układzie (pierwsze zadanie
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
