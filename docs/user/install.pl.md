# Instalacja

Ta instrukcja instaluje bramkę na hoście z Dockerem: na NAS UGREEN DXP2800
(x86_64) albo na komputerze z Linuksem. Wersja angielska to
`docs/user/install.md` i ma te same sekcje.

Wykonuj kroki po kolei. Dwa kroki muszą być zrobione **przed** pierwszym
`docker compose up`: utworzenie `config/gateway.yaml` (krok 4) i
przygotowanie katalogu `data` (krok 6). Jeśli je pominiesz, Docker sam
utworzy te ścieżki z właścicielem root i bramka nie wystartuje.

<!-- section: requirements -->
## 1. Wymagania

Na hoście, na którym działa bramka:

- komputer x86_64 (amd64) albo 64-bitowy ARM (arm64); `uname -m` wypisuje
  `x86_64` lub `aarch64`. Obraz arm64 jest od wersji 0.1.27;
- Docker Engine z wtyczką Compose (działa `docker compose version`);
- host w tej samej sieci co klimatyzatory (kontener używa
  `network_mode: host`);
- dostęp SSH do hosta (w UGOS Pro SSH włącza się w ustawieniach).

Na komputerze, na którym budujesz obraz (może to być ta sama maszyna albo
Windows z WSL 2):

- `git`, `make`, Docker z `buildx` i [uv](https://docs.astral.sh/uv/);
- kopia tego repozytorium z submodułami:

```bash
git clone --recurse-submodules <adres repozytorium> TCLFactoryACToSupla
cd TCLFactoryACToSupla
```

Jeśli sklonujesz bez submodułów, uruchom `git submodule update --init --recursive`.

Dla każdego klimatyzatora potrzebujesz też jego adresu IP, `device_id` i
`local_key` (zob. `docs/user/tuya-keys.pl.md`).

<!-- section: image -->
## 2. Obraz

### 2a. Budowa na tej samej maszynie

W katalogu repozytorium:

```bash
make image
```

To polecenie buduje obraz, sprawdza listę jego plików i szuka w nim
sekretów. Obraz dostaje tagi `gateway:dev` i `gateway:<sha commita>`. Przy
`GATEWAY_IMAGE_TAG=dev` w `.env` (domyślnie) Compose uruchamia `gateway:dev`.

### 2b. Budowa na komputerze i przeniesienie na NAS

Na komputerze z repozytorium:

```bash
make image
make image-export
```

`make image-export` zapisuje `dist/gateway-<sha>.tar.gz` (`<sha>` to krótki
identyfikator commita wypisany przez `make image`). Skopiuj ten plik na NAS
(udział SMB albo `scp`), a potem na NAS:

```bash
docker load -i gateway-<sha>.tar.gz
```

Na NAS ustaw w `.env` `GATEWAY_IMAGE_TAG=<sha>` (krok 5), żeby zawsze było
wiadomo, która wersja działa. Zachowaj co najmniej bieżący i poprzedni plik
`gateway-<sha>.tar.gz` na wypadek powrotu do starszej wersji.

### 2c. Pobranie opublikowanej wersji (najprościej)

Cztery najnowsze wersje są w GitHub Container Registry (linux/amd64 i
linux/arm64; Docker sam wybiera właściwy obraz). Na NAS ustaw w `.env`
(krok 5) wybraną wersję, z numerem z `CHANGELOG.md` zamiast `X.Y.Z`:

```bash
GATEWAY_IMAGE=ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:X.Y.Z
```

a `docker compose pull` pobierze ją przed startem. Starsze wersje są
usuwane po wydaniu; działający już kontener działa dalej. Starszą wersję
można zbudować z jej tagu w git (krok 2a). Lepiej podać konkretną wersję niż `latest`, wtedy
aktualizacja nastąpi tylko po zmianie `.env`.

<!-- section: layout -->
## 3. Układ katalogów

Utwórz na hoście jeden katalog bramki, np. `/volume1/docker/supla-gateway`
na NAS. Na końcu zawiera:

```text
supla-gateway/
├── docker-compose.yml        skopiowany z repozytorium
├── .env                      Twoje sekrety i ustawienia (nigdy ich nie udostępniaj)
├── config/
│   └── gateway.yaml          bramka i lista urządzeń
└── data/                     dane bramki (właściciel 10001)
```

```bash
mkdir -p /volume1/docker/supla-gateway/config
cd /volume1/docker/supla-gateway
```

Skopiuj do tego katalogu z repozytorium `docker-compose.yml`, `.env.example`
i `config/gateway.example.yaml` (ten ostatni do `config/`). Każde kolejne
polecenie uruchamiaj w tym katalogu.

<!-- section: config -->
## 4. Utworzenie `config/gateway.yaml`

```bash
cp config/gateway.example.yaml config/gateway.yaml
```

Potem popraw `config/gateway.yaml`. Pełny przykład z jednym klimatyzatorem:

```yaml
gateway:
  id: home-gateway
  name: Home gateway
  supla_server: ${SUPLA_SERVER}
  channels:
    range_size: 16
  shutdown_grace_s: 10
  timeouts:
    command_confirm_s: 10
devices:
  - id: test-ac-1
    name: Klimatyzator salon
    profile: diagnostic-only
    enabled: true
    connection:
      address: 192.0.2.10
      protocol_version: "3.3"
      device_id_env: TEST_AC_1_DEVICE_ID
      local_key_env: TEST_AC_1_LOCAL_KEY
```

Co zmienić, a co zostawić:

- Wcięcie to dwie spacje na poziom; `devices:` jest listą, każde urządzenie
  zaczyna się od `- id:`. Nie używaj tabulatorów.
- `gateway.name` to nazwa, którą wpiszesz później w `gateway supla-identity
  reset --confirm`.
- `id` urządzenia: tylko małe litery, cyfry i `-`. Nie zmieniaj go później:
  numery kanałów SUPLA są z nim związane.
- `name` urządzenia: dowolny tekst; od niego zaczynają się nazwy kanałów w
  SUPLI.
- `profile`: dla modelu bez profilu zacznij od `diagnostic-only` (bez kanałów
  SUPLA, tylko diagnostyka). Klimatyzatory rodziny B używają `AC-like-Fresh`
  (zob. `docs/user/supla.pl.md`).
- `address`: adres IPv4 klimatyzatora. Nadaj mu stały adres w routerze
  (rezerwacja DHCP).
- `protocol_version`: zostaw cudzysłów (`"3.3"`), inaczej YAML odczyta
  liczbę. Dozwolone: `auto`, `"3.1"`, `"3.3"`, `"3.4"`, `"3.5"`.
- `device_id_env` i `local_key_env` to **nazwy** zmiennych w `.env`, nigdy
  same wartości.
- `supla_server: ${SUPLA_SERVER}` bierze serwer z `.env`; zostaw tak.
- `channels.range_size`: liczba kanałów SUPLA zarezerwowanych na jeden
  klimatyzator. Jedno urządzenie SUPLA ma najwyżej 128 kanałów, więc 16
  wystarcza na 8 klimatyzatorów. Fresh używa 6; przy `range_size: 6`
  zmieści się do 21, ale wtedy żadna funkcja dodatkowa nie dostanie potem
  kanału (każda zajmuje miejsce w zakresie na stałe; S7 pokazuje, ile
  zostało). Dotyczy tylko urządzeń dodanych później, więc ustaw to przed
  pierwszym startem.

Kolejne urządzenia: powtórz blok od `- id:` z innymi nazwami i zmiennymi.

<!-- section: env -->
## 5. Utworzenie `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Popraw `.env` i ustaw co najmniej:

```bash
# prawdziwy transport Tuya LAN (domyślny w .env.example)
GATEWAY_TRANSPORT=tinytuya
# zmienne, które nazywa Twój gateway.yaml
TEST_AC_1_DEVICE_ID=<device_id>
TEST_AC_1_LOCAL_KEY=<local_key>
# zostaw puste do docs/user/supla.pl.md
SUPLA_EMAIL=
SUPLA_SERVER=
# obraz do uruchomienia: dev po kroku 2a, <sha> po kroku 2b
GATEWAY_IMAGE_TAG=dev
TZ=Europe/Warsaw
```

Wymagane, żeby korzystać z panelu w swojej sieci: hasło panelu (8 lub więcej
znaków, zob. `docs/user/panel.pl.md`, sekcja 1). Bez niego panel nasłuchuje
tylko na samym NAS. `.env` zawiera sekrety: nigdy go nie commituj, nie
wysyłaj i nie wklejaj do czatu ani zgłoszenia.

<!-- section: data -->
## 6. Przygotowanie katalogu `data` (przed pierwszym startem)

Kontener działa jako użytkownik i grupa 10001. Katalog `data` musi należeć do
tego użytkownika. Zrób to **przed** pierwszym `docker compose up`:

```bash
mkdir -p data
sudo chown -R 10001:10001 data
sudo chmod 0700 data
```

Jeśli wystartujesz bez tego kroku, Docker utworzy `data` jako root, bramka
nie może do niego pisać i kontener kończy się kodem 78 (w logu jest
`on the host run: chown -R 10001:10001 <data directory>`). Wykonaj trzy
polecenia wyżej i uruchom ponownie.

Przed pierwszym startem sprawdź też, że `config/gateway.yaml` jest
**plikiem** (`ls -l config/gateway.yaml`). Gdy go brakuje, Docker tworzy
katalog o tej nazwie i bramka nie może przeczytać konfiguracji.

<!-- section: start -->
## 7. Start i sprawdzenie

```bash
docker compose up -d
docker compose ps
```

Po 5–10 sekundach (najwyżej ok. 60 s) `docker compose ps` pokazuje kontener
`supla-tuya-gateway` jako `healthy`. Potem:

```bash
docker exec supla-tuya-gateway gateway status --lang pl
docker compose logs --tail 50
```

`gateway status` pokazuje proces SUPLA, rejestrację w SUPLI i każde
urządzenie (`online`, `connecting`, `offline`, `auth_error`,
`config_error`). Bez `SUPLA_EMAIL` i `SUPLA_SERVER` rejestracja w SUPLI nie
jest skonfigurowana; na tym etapie to w porządku.

Kontener sam uruchamia się ponownie po awarii i po restarcie hosta
(`restart: unless-stopped`); po `docker compose stop` pozostaje zatrzymany.
Która wersja działa:

```bash
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.version"}} {{index .Config.Labels "org.opencontainers.image.revision"}}' gateway:dev
```

Dalej: `docs/user/device-discovery-and-capture.pl.md` dla nowego modelu albo
`docs/user/supla.pl.md`, gdy klimatyzator ma już profil.

<!-- section: wsl -->
## 8. Uwaga dla Windows z WSL 2

Bramka działa w Docker Engine w WSL 2 tak samo jak na Linuksie, a panel
otwiera się na komputerze z Windows pod `http://localhost:9040`. Inne
urządzenie w sieci (np. tablet) nie dosięgnie WSL w domyślnym trybie NAT.
Dwa sposoby (ogólne ustawienia Windows, nie testowane w tym projekcie):

- **Sieć lustrzana (mirrored).** W `%UserProfile%\.wslconfig` wpisz:

  ```ini
  [wsl2]
  networkingMode=mirrored
  ```

  potem `wsl --shutdown` i ponowne uruchomienie WSL. Zezwól na port 9040 w
  zaporze Windows.
- **Przekierowanie portu.** W PowerShell jako administrator (adres WSL daje
  `wsl hostname -I` i może się zmienić po restarcie WSL):

  ```powershell
  netsh interface portproxy add v4tov4 listenaddress=<adres LAN Windows> listenport=9040 connectaddress=<adres WSL> connectport=9040
  New-NetFirewallRule -DisplayName "gateway panel" -Direction Inbound -Protocol TCP -LocalPort 9040 -Action Allow
  ```

Do stałej instalacji lepszym hostem jest NAS albo komputer z Linuksem.
