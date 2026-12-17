# Zasady projektu

Tych zasad nigdy nie wolno łamać, niezależnie od tego, kto zmienia kod i
jakim narzędziem. Pochodzą z zatwierdzonych zasad zespołu i projektu w
`aidlc/spaces/default/memory/team.md` i `project.md` (lokalny zapis AI-DLC,
poza repozytorium) oraz z `SECURITY.md`.
Wersja angielska to `docs/dev/rules.md` i ma te same sekcje.

<!-- section: secrets -->
## Sekrety i dane prywatne

- NEVER commituj ani nie loguj `local_key`, prawdziwych `device_id`, danych
  Tuya Cloud ani SUPLA GUID/AUTHKEY, i nie umieszczaj ich w obrazie Docker.
- NEVER czytaj ani nie commituj niczego z `helpers/` (pliki badawcze autora
  z prawdziwymi kluczami). ALWAYS wykluczaj folder `helpers/` z git (wpis w
  `.gitignore`), a `dump.py` przenoś do repozytorium dopiero po oczyszczeniu
  z danych wrażliwych.
- Nigdy nie wpisuj prawdziwych wartości do `.env.example`,
  `config/gateway.example.yaml`, profili, dokumentów badawczych, przypadków
  kontraktowych ani testów. Używaj zmyślonych: adresy IP z `192.0.2.0/24`,
  identyfikatory typu `test-ac-1`, klucze typu `<local_key>`.
  `make research-check` i gitleaks (`make secrets`) szukają wycieków.
- `.env`, `config/gateway.yaml` i `data/` zostają na hoście. Kopie `data/`
  zawierają tożsamość SUPLA i magazyn kluczy: nigdy ich nie udostępniaj.

<!-- section: names -->
## Nazwy

- NEVER używaj komercyjnych nazw marek w identyfikatorach kodu, takich jak
  klasy, moduły, zmienne i identyfikatory profili; marki mogą pojawiać się
  tylko w opisach. `tools/check_forbidden_identifiers.py` (`make repo`)
  sprawdza listę z `tools/forbidden-identifiers.txt`.
- Nazwy zgodne z idiomem języka: `snake_case` w Pythonie, konwencje
  `supla-device` w C++. Konfiguracja lintera i formatera w repozytorium ma
  pierwszeństwo przed osobistym stylem.

<!-- section: device -->
## Zapis do urządzeń

- NEVER włączaj automatycznego zapisu DPS bez dowodu poziomu 1–3 (odczyt z
  urządzenia `device_read`, schemat konkretnego `device_id` `device_schema`
  albo zmiana potwierdzona na urządzeniu `device_confirmed_change`).
- Stan potwierdzony przez urządzenie zawsze wygrywa. Kanał i panel pokazują
  tylko wartości potwierdzone; komenda kończy się dopiero odczytem
  potwierdzającym.
- Panel nigdy nie używa `raw_write`. Surowy zapis istnieje tylko w CLI
  diagnostyki (`gateway test-write`), z jawnym `--confirm` i propozycją
  przywrócenia. Tryb weryfikacji capture (`gateway capture --mode verify
  --write`, w panelu „Weryfikacja zapisu”) zapisuje tylko zwykłą ścieżką
  komend (C5 `command`, C7 `submit_command`), po jawnym potwierdzeniu, więc
  funkcja bez dowodów zapisu jest tam odrzucana.

<!-- section: isolation -->
## Izolacja awarii

- Awaria panelu nigdy nie zatrzymuje rdzenia ani procesu SUPLA i nigdy nie
  robi kontenera `unhealthy`.
- Uszkodzony albo zawieszony klimatyzator nigdy nie opóźnia pozostałych.
- Nieczytelny plik stanu (`channels.json`, `data/supla/*`) nigdy nie jest
  nadpisywany automatycznie.
- Numery kanałów i ich rodzaje nigdy się nie zmieniają po przydzieleniu.

<!-- section: quality -->
## Testy i jakość

- Testy są częścią każdej zmiany: implementujemy każdą testowalną warstwę, a
  potem piszemy i uruchamiamy testy tej warstwy (test-after).
- Pokrycie liniami co najmniej 80% osobno dla Pythona (`pytest-cov`, także
  osobno dla `gateway/panel/*`) i dla C++ (`gcovr`).
- Każdy plik testów obejmuje szczęśliwą ścieżkę i co najmniej dwa przypadki
  błędów albo brzegowe; żadnych testów, które przechodzą niezależnie od
  implementacji.
- Błąd lintera, formatera albo sprawdzania typów blokuje zmianę. Progów
  jakości nie obniżamy i kontroli nie osłabiamy, żeby przeszedł krok.
- Testy na fizycznym klimatyzatorze wykonuje autor; reszta używa
  `FakeTuyaTransport`.

<!-- section: workflow -->
## Sposób pracy

- Jedna gałąź `main`; bezpośredni push do publikacji repozytorium, potem
  wyłącznie pull requesty z zielonym CI.
- Na koniec jednostki AI-DLC lub przed wydaniem aktualizujemy
  `PROJECT_STATUS.md`, przygotowujemy podsumowanie A–G i robimy commit; nie
  przy codziennych zmianach.
- Przed niszczącymi operacjami git albo Docker (reset, force push, usuwanie
  danych albo wolumenów) pytaj.
- ALWAYS podawaj autorowi pełne, bezwzględne ścieżki do plików, o których
  mówisz (np. `/home/<user>/<repo>/.env`), a nie tylko nazwę
  pliku albo ścieżkę względną.
- Z autorem rozmawiamy po polsku; dokumenty są po angielsku z polskim
  bliźniakiem (`*.pl.md`) o tych samych sekcjach. Codzienne zmiany
  aktualizują tekst angielski i utrzymują zgodność sekcji bliźniaka; tekst
  polski odświeżamy przed wydaniem lub na prośbę.
