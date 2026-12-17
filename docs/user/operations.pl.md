# Codzienna obsługa

Stan, logi, aktualizacje, powrót do starszej wersji i kopie zapasowe. Każde
polecenie uruchamiaj w katalogu bramki na hoście. Wersja angielska to
`docs/user/operations.md` i ma te same sekcje.

<!-- section: status -->
## Stan

```bash
docker compose ps
docker exec supla-tuya-gateway gateway status --lang pl
```

- `docker compose ps`: kontener powinien mieć stan `healthy`. Przechodzi w
  `unhealthy`, gdy proces SUPLA nie działa albo jest zablokowany; odrzucona
  rejestracja w SUPLI ani awaria panelu tego nie zmieniają.
- `gateway status`: proces SUPLA (`running`, `restarting`, `paused`,
  `blocked`, `down`), rejestracja w SUPLI (`registered`, `rejected_*`, ...),
  każde urządzenie (`online`, `connecting`, `offline`, `auth_error`,
  `config_error`) i lista `problems` ze wskazówkami. `--json` daje to samo w
  JSON.
- `docker exec supla-tuya-gateway gateway list-devices --lang pl`:
  skonfigurowane urządzenia.
- Zawieszone urządzenie dostanie nowe połączenie bez restartu kontenera:
  `docker exec supla-tuya-gateway gateway reset-device --device test-ac-1`.

<!-- section: logs -->
## Logi

```bash
docker compose logs --tail 100
docker compose logs -f
docker logs --tail 100 supla-tuya-gateway
```

Bramka zapisuje też `data/logs/gateway.log` z rotacją. Klucze, GUID,
AUTHKEY i hasła nigdy nie trafiają do logów. Docker trzyma dla kontenera
najwyżej trzy pliki logu po 10 MB. Więcej szczegółów:
`GATEWAY_LOG_LEVEL=DEBUG` w `.env`, potem `docker compose up -d`; później
wróć do `INFO`.

<!-- section: backup -->
## Kopia zapasowa i przywracanie

Kopia `data/` zawiera tożsamość SUPLA (GUID i AUTHKEY), zaszyfrowany magazyn
kluczy razem z kluczem, który go otwiera (`secrets/store.key`, jeśli nie
ustawisz hasła magazynu), i klucz sesji panelu. Trzymaj ją prywatnie i nikomu
jej nie wysyłaj. Jest w niej też historia temperatury (`history.sqlite3`);
przed kopią zatrzymaj kontener, jak niżej, żeby plik skopiował się w całości.

Na komputerze z repozytorium, gdy jest tam katalog danych:

```bash
docker compose stop
make backup-data
docker compose start
```

`make backup-data` zapisuje `build/backups/data-backup-<czas>-<tag>.tar.gz`
(prawa 0600; git go ignoruje). Opcje: `GATEWAY_DATA_HOST_DIR=<katalog
danych>`, `BACKUP_DIR=<katalog docelowy>`, `GATEWAY_IMAGE_TAG=<tag
istniejącego obrazu>` albo `GATEWAY_IMAGE=<pełna nazwa obrazu>`.

Przywracanie (kontener musi być zatrzymany):

```bash
docker compose stop
make restore-data BACKUP=<plik kopii>
docker compose start
```

Na NAS bez `make` to samo robi kontener pomocniczy (`<sha>` to tag obrazu):

```bash
docker compose stop
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data:ro -v "$PWD":/backup gateway:<sha> \
  -c "tar -C /data --numeric-owner -cpzf /backup/data-backup-$(date +%Y%m%d-%H%M%S)-<sha>.tar.gz . && chmod 0600 /backup/data-backup-*.tar.gz"
docker compose start
```

Przywracanie na NAS:

```bash
docker compose stop
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data -v "$PWD":/backup:ro gateway:<sha> \
  -c "find /data -mindepth 1 -delete && tar -C /data --numeric-owner -xpzf /backup/<plik kopii>"
docker compose start
```

<!-- section: update -->
## Aktualizacja do nowego obrazu

Naraz może działać tylko jeden kontener bramki (jedno urządzenie SUPLA).

1. Zdobądź nowy obraz: `make image` na tej samej maszynie albo
   `make image-export` i `docker load -i gateway-<nowy sha>.tar.gz` na NAS
   (zob. `docs/user/install.pl.md`).
2. `docker compose stop`.
3. Zrób kopię (sekcja „Kopia zapasowa i przywracanie”) i zachowaj ją razem z
   plikiem starego obrazu.
4. W `.env` ustaw `GATEWAY_IMAGE_TAG=<nowy sha>` (albo zostaw `dev` po
   lokalnym `make image`). `GATEWAY_IMAGE=<pełna nazwa obrazu>`, jeśli jest
   ustawione, ma pierwszeństwo przed tagiem.
5. `docker compose up -d`, potem sprawdzenie przez `docker compose ps` i
   `gateway status`. Etykiety obrazu pokazują wersję i commit (zob.
   `docs/user/install.pl.md`, sekcja 7).

Zmiany w każdej wersji: `CHANGELOG.md`. Kroki dla starszych obrazów są w
`docs/next-steps/nas-deployment.md`.

<!-- section: rollback -->
## Powrót do starszej wersji

1. `docker compose stop`.
2. Przywróć kopię zrobioną **przed** aktualizacją (nowszy obraz mógł zmienić
   pliki w `data/`).
3. W `.env` ustaw poprzedni `GATEWAY_IMAGE_TAG=<stary sha>` (albo
   `GATEWAY_IMAGE=gateway:<stary sha>`).
4. `docker compose up -d` i sprawdzenie jak wyżej.

Trzymaj na hoście co najmniej bieżący i poprzedni obraz
(`docker image ls gateway`).

<!-- section: resources -->
## Oczekiwane zasoby

Pomiar na WSL z 8 symulowanymi klimatyzatorami i panelem z 2 otwartymi
kartami przeglądarki (liczby z NAS nie są jeszcze zmierzone, `UNVERIFIED`):

| Co | Zmierzono |
|---|---|
| pamięć kontenera | do ok. 70 MB |
| CPU | ok. 2 % jednego rdzenia |
| rozmiar obrazu | ok. 250 MB |
| logi | Docker: do 3 × 10 MB; `data/logs/`: pliki z rotacją |
| historia | `data/history.sqlite3`: około 6–7 MB na klimatyzator przez 90 dni, najwyżej `GATEWAY_HISTORY_MAX_MB` (100 MB) |

Sprawdzenie na Twoim hoście: `docker stats --no-stream supla-tuya-gateway`.
Compose celowo nie ustawia limitu pamięci: zabicie z braku pamięci
zatrzymałoby też proces SUPLA.

Bramka nigdy nie usuwa plików z `data/diagnostics/`. Usuń stare, gdy nie są
już potrzebne:

```bash
docker run --rm --user 0 --entrypoint /bin/sh -v "$PWD/data":/data gateway:<sha> -c "rm -f /data/diagnostics/*.json"
```
