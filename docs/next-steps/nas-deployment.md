# Szkielet na NAS (UGREEN DXP2800, UGOS Pro)

Ten dokument opisuje, jak uruchomić walking skeleton na NAS bez rejestru
obrazów: przygotowanie katalogu danych, przeniesienie obrazu, kopię i
przywracanie danych oraz wycofanie wersji. Szkielet ma tylko symulowany
klimatyzator (`GATEWAY_TRANSPORT=fake`). Prawdziwy transport Tuya dochodzi w
jednostce U3.

Polecenia `docker` wpisujesz w sesji SSH na NAS (UGOS Pro pozwala włączyć SSH
w ustawieniach). `make` nie jest potrzebny na NAS.

## 1. Pliki na NAS

Utwórz katalog, np. `/volume1/docker/supla-gateway/`, i skopiuj do niego
(udział SMB albo `scp`):

- `docker-compose.yml` z repozytorium;
- `config/gateway.yaml` (kopia `config/gateway.example.yaml`, poprawiona pod
  siebie);
- `.env` (kopia `.env.example`; tu wpisujesz `SUPLA_EMAIL` i `SUPLA_SERVER`;
  pliku `.env` nigdy nie dodawaj do git ani nie wysyłaj nikomu).

## 2. Katalog danych (właściciel 10001:10001)

Kontener działa jako użytkownik o UID i GID 10001. Katalog `data/` musi
należeć do tego użytkownika, inaczej `gateway run` kończy się kodem 78 i
komunikatem z poleceniem `chown`.

```bash
cd /volume1/docker/supla-gateway
mkdir -p data
sudo chown 10001:10001 data
sudo chmod 0700 data
```

Bez `sudo` ten sam efekt daje jednorazowy kontener z obrazem bramki (po
kroku 3):

```bash
docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/data":/data gateway:<sha> \
  -c "chown 10001:10001 /data && chmod 0700 /data"
```

## 3. Przeniesienie obrazu

Na komputerze z repozytorium (WSL):

```bash
make check          # obraz przechodzi wszystkie kontrole
make image-export   # zapisuje dist/gateway-<sha>.tar.gz
```

Skopiuj `dist/gateway-<sha>.tar.gz` na NAS i wczytaj obraz:

```bash
docker load -i gateway-<sha>.tar.gz
```

W `.env` na NAS ustaw `GATEWAY_IMAGE_TAG=<sha>`, żeby zawsze było wiadomo,
która wersja działa. Zostaw na NAS co najmniej dwa ostatnie pliki
`gateway-<sha>.tar.gz` i obrazy (bieżący i poprzedni).

## 4. Start i sprawdzenie

```bash
docker compose up -d
docker compose ps                      # STATUS: healthy (zwykle po 5-10 s; najwyżej 60 s okresu startowego)
docker exec supla-tuya-gateway gateway health
docker compose logs --tail 50
```

`gateway health` pokazuje stan procesu SUPLA, mostu, rejestracji w SUPLA
Cloud (`registration`) i urządzeń. Bez `SUPLA_EMAIL` albo `SUPLA_SERVER`
rejestracja ma stan `error` z `last_error: not_configured: <zmienna>`, a
rdzeń działa dalej.

## 5. Kopia zapasowa danych bez `make`

Kopia zawiera GUID i AUTHKEY bramki. Od obrazu z U4 (Faza 5) zawiera też
zaszyfrowany magazyn sekretów `secrets/store.enc` i, w trybie klucza
`keyfile` (bez `GATEWAY_SECRET_STORE_PASSWORD`), plik `secrets/store.key`,
który ten magazyn odszyfrowuje. Taka kopia daje dostęp do `local_key`
klimatyzatorów dodanych z panelu. Trzymaj ją prywatnie (plik ma tryb 0600) i
nikomu jej nie wysyłaj.

```bash
docker compose stop
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data:ro -v "$PWD":/backup gateway:<sha> \
  -c "tar -C /data --numeric-owner -cpzf /backup/data-backup-$(date +%Y%m%d-%H%M%S)-<sha>.tar.gz . \
      && chmod 0600 /backup/data-backup-*.tar.gz"
docker compose start
```

Na komputerze z repozytorium to samo robi `make backup-data`
(`GATEWAY_DATA_HOST_DIR`, `BACKUP_DIR`, `GATEWAY_IMAGE_TAG`).

## 6. Przywracanie danych bez `make`

```bash
docker compose stop
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data -v "$PWD":/backup:ro gateway:<sha> \
  -c "find /data -mindepth 1 -delete && tar -C /data --numeric-owner -xpzf /backup/<plik kopii>"
docker compose start
```

Odpowiednik na komputerze z repozytorium: `make restore-data BACKUP=<plik>`.

## 7. Aktualizacja (strategia „recreate”)

Przy jednym urządzeniu SUPLA dwa kontenery nie mogą działać naraz.

1. `docker compose stop`.
2. Kopia danych (punkt 5).
3. `docker load -i gateway-<nowy sha>.tar.gz`, w `.env` ustaw
   `GATEWAY_IMAGE_TAG=<nowy sha>`, potem `docker compose up -d`.
4. Sprawdzenie jak w punkcie 4.

Pierwsza aktualizacja do obrazu z U5 zmienia format `channels.json`; przed
nią przeczytaj punkt 11.

## 8. Wycofanie wersji

1. `docker compose stop`.
2. Przywrócenie danych z kopii zrobionej przed aktualizacją (punkt 6), bo nowa
   wersja mogła zmienić pliki na wolumenie.
3. W `.env` ustaw poprzedni `GATEWAY_IMAGE_TAG` i `docker compose up -d`.
4. Sprawdzenie jak w punkcie 4.

Wycofanie z obrazu U4 do obrazu szkieletu (U1) zawsze wymaga przywrócenia
danych (punkt 6 albo `make restore-data BACKUP=<plik>`) z kopii sprzed
pierwszego startu obrazu U4. Obraz U4 przy pierwszym starcie zapisuje
`channels.json` w nowym formacie (z `subdeviceId`), a obraz U1 tego formatu
nie czyta. Stara wersja pliku zostaje na wolumenie jako
`channels.json.v1.bak`, ale przywrócenie całej kopii jest pewniejsze.

Wycofanie z obrazu U5 do obrazu U4 albo U1 opisuje punkt 11.

## 9. Sekrety urządzeń z Docker secrets (opcjonalnie)

Sekret urządzenia może zamiast zmiennej w `.env` pochodzić z pliku:
`<NAZWA>_FILE=<ścieżka>` albo plik `/run/secrets/<nazwa małymi literami>`
(Docker secrets, przykład zakomentowany w `docker-compose.yml`). Hasło
magazynu może przyjść jako `GATEWAY_SECRET_STORE_PASSWORD_FILE`.

Compose bez trybu Swarm pomija `uid` i `mode` sekretów i montuje plik z
hosta tak, jak jest. Kontener działa jako UID 10001, więc plik na hoście musi
mieć właściciela 10001 i tryb 0400:

```bash
sudo chown 10001:10001 ../gateway-secrets/<plik>
sudo chmod 0400 ../gateway-secrets/<plik>
```

Katalog z plikami sekretów trzymaj poza repozytorium i poza kopią `data/`.

## 10. Eksport plików diagnostyki bez `make`

Komendy diagnostyczne uruchamiasz w działającym kontenerze, np.
`docker exec -it supla-tuya-gateway gateway inspect --device salon` albo
`docker exec -it supla-tuya-gateway gateway capture --device salon --lang pl`.
Zapisują one zanonimizowane pliki w `data/diagnostics/` (katalog 0700, pliki
0600, właściciel 10001). Pliki nie zawierają `local_key`, pełnego
`device_id`, adresów IP ani MAC.

Na NAS skopiuj je do katalogu, który należy do Ciebie (tu
`diagnostics-export/`):

```bash
mkdir -p diagnostics-export
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data:ro -v "$PWD/diagnostics-export":/out gateway:<sha> \
  -c "cp -r /data/diagnostics/. /out/ && chown -R $(id -u):$(id -g) /out \
      && chmod -R u+rwX,go-rwx /out"
```

Kopiowany jest tylko `data/diagnostics`, bez sekretów i bez reszty danych.
Pliki przenieś na komputer z repozytorium (udział SMB albo `scp`) do
`build/diagnostics/` (katalog jest w `.gitignore`). Tam działają komendy
plikowe, np.
`uv run gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id AC-like-Fresh`
i `uv run gateway validate-profile profiles/AC-like-Fresh.yaml`.

Na komputerze z repozytorium to samo robi `make diagnostics-export`
(`GATEWAY_DATA_HOST_DIR`, `GATEWAY_IMAGE_TAG`), które kopiuje pliki do
`build/diagnostics/`.

Bramka nie usuwa starych plików z `data/diagnostics/`. Usuwasz je ręcznie,
gdy nie są już potrzebne:

```bash
docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/data":/data gateway:<sha> \
  -c "rm -f /data/diagnostics/*.json"
```

## 11. Aktualizacja do obrazu z U5 i powrót do starszego obrazu

Obraz z U5 (most w wersji 2, kanały dodatkowe) przy pierwszym starcie
zmienia `data/channels.json` na format 3 (pole `extra_channels` w każdym
przydziale). Robi to raz, w jednym atomowym zapisie, a wcześniej kopiuje
oryginał:

- plik z obrazu U4 (format 2) do `channels.json.v2.bak`;
- plik z obrazu U1 (format 1) do `channels.json.v1.bak`.

Kopia ma tryb 0600 i właściciela 10001. Gdy plik o tej nazwie już istnieje,
nie jest nadpisywany: nowa kopia dostaje przyrostek z czasem UTC, np.
`channels.json.v2.bak.20261211T120000Z`. Drugi start niczego nie zmienia.

Obrazy sprzed U5 nie czytają formatu 3. Dlatego przed aktualizacją:

1. `docker compose stop`.
2. Zrób kopię całego katalogu danych jak w punkcie 5 i zachowaj ją razem z
   poprzednim plikiem `gateway-<stary sha>.tar.gz` (obraz zostaw wczytany w
   Dockerze).
3. Zaktualizuj jak w punkcie 7.

**Objaw powrotu bez przywrócenia.** Gdy na danych w formacie 3 uruchomisz
obraz U4, kontener działa, ale żadne urządzenie nie startuje: w
`docker exec supla-tuya-gateway gateway health` wszystkie włączone
urządzenia mają `config_error`, a w `docker compose logs` jest linia
`channel ranges unavailable, no device is started: /data/channels.json:
unexpected content; the file is not overwritten (expected format_version 2
or version 1)`. Obraz U1 też odrzuca ten plik. Plik nie jest wtedy
zmieniany, więc da się wrócić jednym z dwóch sposobów niżej.

**Powrót do starszego obrazu bez `make`.**

1. `docker compose stop`.
2. Pewniejszy sposób: przywróć całą kopię sprzed aktualizacji jak w
   punkcie 6, obrazem `gateway:<stary sha>`.
3. Bez całej kopii: przywróć sam plik kanałów z kopii zrobionej przez
   migrację. Najpierw sprawdź, jakie kopie są na wolumenie:

   ```bash
   docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/data":/data gateway:<stary sha> \
     -c "ls -l /data/channels.json*"
   ```

   Powrót do obrazu U4 (kopia `.v2.bak`):

   ```bash
   docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/data":/data gateway:<stary sha> \
     -c "cp /data/channels.json.v2.bak /data/channels.json \
         && chown 10001:10001 /data/channels.json && chmod 0600 /data/channels.json"
   ```

   Powrót do obrazu U1 (szkielet): to samo polecenie z
   `/data/channels.json.v1.bak`. Gdy są kopie z przyrostkiem czasu, wybierz
   najnowszą kopię: tę z najpóźniejszym przyrostkiem (ostatnia migracja), a
   gdy przyrostków nie ma, plik bez przyrostka; w poleceniu `cp` podaj jej
   pełną nazwę. Kopia z przyrostkiem powstaje dopiero przy kolejnej migracji
   po wcześniejszym powrocie, więc tylko najnowsza zawiera urządzenia dodane
   w starszym obrazie razem z ich zakresami i `SubDeviceId`; najstarsza
   pasuje tylko wtedy, gdy po pierwszym powrocie nie dodano urządzeń.
4. W `.env` ustaw poprzedni `GATEWAY_IMAGE_TAG` i `docker compose up -d`.
5. Sprawdzenie jak w punkcie 4: urządzenia znowu mają `online` albo
   `connecting`.

**Co przepada.** Kopia `.v2.bak` albo `.v1.bak` nie zawiera przydziałów
kanałów dodatkowych zrobionych przez obraz z U5. Zakresy kanałów i
`SubDeviceId` są w niej te same, bo migracja ich nie zmienia. Urządzenia
dodane w panelu po aktualizacji nie mają w tej kopii przydziału. Po
ponownej aktualizacji do obrazu z U5 migracja przydziela kanały dodatkowe od
nowa: przy tym samym profilu wychodzą te same przesunięcia (stała reguła:
2 `fan_speed`, 3 `swing`, `features.*` od 4 alfabetycznie), a przy zmienionym
profilu mogą być inne (`HYPOTHESIS`: SUPLA Cloud może wtedy zgłosić konflikt
kanałów utworzonych w U6).

Na komputerze z repozytorium całą kopię przywraca
`make restore-data BACKUP=<plik>`.

## Ograniczenia

- `network_mode: host` w Docker Desktop na Windows działa inaczej niż na
  Linuksie (`UNVERIFIED`). Szkielet nie potrzebuje ruchu do klimatyzatora ani
  portów przychodzących; na NAS i w Docker Engine w WSL sieć hosta działa w
  pełni.
- Powiadomienia UGOS Pro o kontenerze `unhealthy` nie zostały sprawdzone
  (`UNVERIFIED`); stan widać w `docker compose ps`.
- Compose nie ma polityki `restart:` (decyzja w U8). Po restarcie NAS uruchom
  `docker compose up -d` ręcznie.
- Obraz jest zbudowany dla amd64 (DXP2800 to x86_64). Obraz arm64 powstanie
  później.
