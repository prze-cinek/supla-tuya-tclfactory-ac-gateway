# Pierwsza rejestracja w SUPLA Cloud (`make e2e-cloud`)

`make check` nigdy nie łączy się z SUPLA Cloud. Rejestrację, prezentację
kanału HVAC w aplikacji i stałość tożsamości po odtworzeniu kontenera
sprawdzasz ręcznie poleceniem `make e2e-cloud`. To ostatni punkt kontroli
szkieletu, który wymaga Twojego konta SUPLA.

## Przed uruchomieniem

1. `make check` jest zielone (obraz `gateway:dev` istnieje i przeszedł
   kontrole).
2. W `.env` (albo w zmiennych powłoki) ustaw:
   - `SUPLA_EMAIL`: adres e-mail konta SUPLA;
   - `SUPLA_SERVER`: adres serwera SUPLA Twojego konta (widoczny w SUPLA
     Cloud, np. `svrNN.supla.org`).
3. W SUPLA Cloud włącz rejestrację nowych urządzeń, jeśli jest wyłączona
   (`UNVERIFIED`: dokumentacja `supla-device` nie opisuje, czy to konieczne).

Wartości tych zmiennych nie trafiają do logów, na wyjście polecenia ani do
wiersza poleceń `docker` (kontener dostaje je ze środowiska).

## Uruchomienie

```bash
make e2e-cloud
```

Narzędzie `tools/e2e_cloud.py`:

1. Kończy się od razu z nazwą brakującej zmiennej, jeśli `SUPLA_EMAIL` albo
   `SUPLA_SERVER` jest puste.
2. Startuje kontener `gateway-e2e-cloud` z obrazem `gateway:dev`,
   `GATEWAY_TRANSPORT=fake` i osobnym katalogiem danych
   `build/e2e-cloud-data` (nie dotyka docelowej rejestracji bramki).
3. Czeka do 120 s na `registration: registered` w `gateway health`.
   Odrzucenie (`rejected_*`) kończy test z komunikatem i nie tworzy nowej
   tożsamości.
4. Wypisuje, co sprawdzić w aplikacji, i czeka na Enter.
5. Odtwarza kontener z tym samym katalogiem danych, czeka znowu na
   `registered` i porównuje skrót pliku tożsamości (GUID i AUTHKEY).

## Co sprawdzić w SUPLA Cloud i w aplikacji

- Jest dokładnie jedno nowe urządzenie „SUPLA Tuya AC gateway”.
- Ma kanał HVAC dla „Simulated air conditioner”. Jeśli aplikacja pokazuje
  podurządzenia, kanał jest pod podurządzeniem (ADR 0001, `UNVERIFIED` R1).
- Ma kanał termometru w tym samym podurządzeniu. Pokazuje 25 °C (odczyt
  symulatora) i jest termometrem głównym kanału HVAC: aplikacja nie pokazuje
  komunikatu „Główny termometr musi być ustawiony by termostat działał”.
  Jeśli komunikat zostaje, sprawdź w ustawieniach kanału HVAC, czy termometr
  główny jest wybrany, i zapisz, co pokazuje aplikacja.
- Zmiana temperatury zadanej w aplikacji wraca jako wartość potwierdzona
  (symulator potwierdza po 0,2 s).
- Wyłączenie i włączenie kanału działa: po włączeniu kanał pokazuje
  chłodzenie (tryb symulatora), a nie tryb automatyczny, który aplikacja
  może pokazać przez chwilę przed potwierdzeniem.
- Zmiana trybu (np. grzanie) wraca do chłodzenia bez komendy do symulatora:
  tryb w profilu testowym nie ma dowodu i jest celowo zablokowany (BR3.6).
- Po odtworzeniu kontenera w SUPLA Cloud nie pojawia się drugie urządzenie.

Wynik zapisz w `PROJECT_STATUS.md` (sekcja walking skeleton, `UNVERIFIED`),
w szczególności:

- czy z kanałem termometru komunikat o termometrze głównym znika i czy
  włączanie i wyłączanie zmienia stan kanału
  (`docs/research/supla-hvac-model.md`, 3.1a);
- czy urządzenie zarejestrowane wcześniej bez kanału termometru przyjmuje
  nowy kanał bez konfliktu (status `channel_conflict` w logu oznacza, że
  trzeba usunąć urządzenie testowe w SUPLA Cloud i katalog
  `build/e2e-cloud-data`, a potem powtórzyć test; ADR 0001, R5);
- jak aplikacja pokazuje podurządzenie i kanał HVAC (R1 w ADR 0001);
- jakie kody statusu daje usunięcie urządzenia w Cloud (mapowanie na
  `rejected_device_removed` jest `HYPOTHESIS`).

## Po teście

Urządzenie testowe usuń w SUPLA Cloud. Katalog `build/e2e-cloud-data`
zawiera jego GUID i AUTHKEY; usuń go po usunięciu urządzenia (właściciel
10001, więc przez kontener pomocniczy):

```bash
docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/build/e2e-cloud-data":/data gateway:dev \
  -c "rm -rf /data/* /data/.[!.]*"
```

Kanał termometru jest w drugim numerze zakresu od Step 26
(`docs/next-steps/part-b-plan-adjustments.md`, punkt 4).
