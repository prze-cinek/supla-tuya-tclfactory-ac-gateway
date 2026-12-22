# Szybki start: Twój klimatyzator w SUPLI

Ta instrukcja prowadzi krok po kroku od zera do klimatyzatora w aplikacji
SUPLA. Jest dla użytkownika SUPLI, który nie jest programistą. Każde
polecenie możesz skopiować i wkleić tak, jak jest; miejsca do zmiany są
oznaczone `<w nawiasach>`. Wersja angielska to `docs/user/quickstart.md`.

Zarezerwuj około 1–2 godzin. Najdłużej trwa jednorazowe założenie konta
deweloperskiego Tuya (część B).

> **To projekt hobbystyczny i eksperymentalny.** Bramka nie jest produktem
> SUPLI ani producenta klimatyzatora. Sterowanie z SUPLI działa tylko dla
> funkcji, które zostały sprawdzone na prawdziwym urządzeniu; nowy model
> najpierw tylko odczytujesz, a dopiero potem włączasz sterowanie.

<!-- section: steps -->
## Spis kroków

- A. Czy Twój klimatyzator się nadaje (5 minut)
- B. Konto deweloperskie Tuya i klucze klimatyzatora
- C. Komputer, na którym będzie działać bramka
- D. Pobranie plików i konfiguracja
- E. Pierwsze uruchomienie
- F. Dodanie klimatyzatora w panelu
- G. Połączenie z SUPLĄ
- H. Gdy coś nie działa
- I. Bezpieczeństwo: czego nigdy nie udostępniać

---

<!-- section: fit -->
## A. Czy Twój klimatyzator się nadaje

Bramka rozmawia z klimatyzatorem **lokalnie, w Twojej sieci domowej**, przez
protokół Tuya. Działa więc tylko z klimatyzatorami, które mają moduł Wi-Fi
oparty na Tuya.

**Bardzo ważne: klimatyzator musi być dodany w aplikacji Smart Life albo
Tuya Smart**, a nie tylko w aplikacji marki producenta. Wielu producentów
ma własne aplikacje zbudowane na Tuya (inna nazwa i logo, w środku Tuya).
Klucze potrzebne bramce da się pobrać tylko dla urządzeń z kont **Smart
Life** albo **Tuya Smart**; konta z aplikacji producenta nie da się
podłączyć do platformy deweloperskiej Tuya.

Sprawdź po kolei:

1. Zainstaluj na telefonie aplikację **Smart Life** (albo **Tuya Smart**;
   obie są równoważne, wybierz jedną i używaj jej do końca).
2. Jeśli klimatyzator jest teraz w aplikacji producenta, **usuń go z tej
   aplikacji** (opcja w rodzaju „Usuń urządzenie”). Moduł Wi-Fi może być
   połączony tylko z jednym kontem naraz.
3. W Smart Life dodaj klimatyzator: „+” w prawym górnym rogu, „Dodaj
   urządzenie”, kategoria klimatyzatora, dalej według instrukcji
   (zazwyczaj kilka naciśnięć przycisku na pilocie lub panelu, aż
   kontrolka Wi-Fi zacznie migać). Telefon musi być w sieci Wi-Fi 2,4 GHz.
4. Sprawdź, że w Smart Life możesz włączyć i wyłączyć klimatyzator i
   zmienić temperaturę.

Jeżeli Smart Life **nie potrafi** dodać klimatyzatora, to najpewniej nie ma
on modułu Tuya i bramka z nim nie zadziała.

Zapamiętaj też:

- region konta Smart Life: dla Polski to Europa (centrum danych „Central
  Europe”). Konto deweloperskie musi używać tego samego regionu;
- nie usuwaj i nie paruj klimatyzatora ponownie po wykonaniu części B: przy
  każdym parowaniu zmienia się klucz lokalny i trzeba go pobrać od nowa.

---

<!-- section: tuya -->
## B. Konto deweloperskie Tuya i klucze klimatyzatora

Bramka potrzebuje dla każdego klimatyzatora dwóch wartości:

| Wartość | Jak wygląda | Do czego |
|---|---|---|
| **Device ID** (`device_id`) | ok. 20–22 liter i cyfr | identyfikator urządzenia w Tuya |
| **Local key** (`local_key`) | 16 znaków | klucz szyfrujący połączenie w Twojej sieci |

Odczytujesz je **raz**, z bezpłatnego konta deweloperskiego Tuya. Później
bramka nie korzysta z chmury Tuya wcale.

> Strona Tuya co jakiś czas zmienia wygląd i nazwy przycisków. Jeśli coś
> wygląda inaczej, szukaj podobnie nazwanej opcji; aktualny opis jest też
> w README projektu tinytuya (<https://github.com/jasonacox/tinytuya>,
> sekcja „Setup Wizard”). Strona jest po angielsku.

### B1. Załóż konto

1. Wejdź na <https://platform.tuya.com> i kliknij **Sign Up** (Zarejestruj).
2. Podaj e-mail i hasło, potwierdź kod z e-maila. Rodzaj konta: osoba
   prywatna (Individual) wystarczy.
3. Zaloguj się.

### B2. Utwórz projekt chmurowy

1. W menu wybierz **Cloud**, potem **Development** (albo „Project
   Management”), i kliknij **Create Cloud Project**.
2. Wypełnij:
   - **Project Name**: dowolna, np. `dom-klimatyzacja`;
   - **Industry**: `Smart Home`;
   - **Development Method**: `Smart Home`;
   - **Data Center**: **Central Europe Data Center** (dla konta z Polski;
     musi być ten sam region co konto Smart Life).
3. Kliknij **Create**. Na następnym ekranie (wybór usług API) zostaw
   zaznaczone domyślne usługi (m.in. „IoT Core” i „Authorization Token
   Management”) i kliknij **Authorize**.

Usługa „IoT Core” jest w darmowym okresie próbnym, który można przedłużyć.
Bramka potrzebuje jej tylko na czas odczytu kluczy.

### B3. Połącz projekt z aplikacją Smart Life

1. Otwórz utworzony projekt i przejdź do zakładki **Devices**.
2. Wybierz **Link App Account** (albo „Link Tuya App Account”), potem
   **Add App Account**. Na ekranie pojawi się kod QR.
3. Na telefonie w Smart Life: zakładka **Ja** (Me), ikona skanera w
   prawym górnym rogu, zeskanuj kod QR i potwierdź.
4. Wybierz tryb połączenia domyślny (np. „Automatic”) i potwierdź.
5. Na liście urządzeń projektu powinien pojawić się Twój klimatyzator.
   Jeśli lista jest pusta: sprawdź, czy w B2 wybrałeś ten sam region co
   konto Smart Life, i czy skanowałeś kod aplikacją **Smart Life** (nie
   aplikacją producenta).

### B4. Odczytaj Device ID i Local key

**Device ID** widać od razu na liście urządzeń projektu (kolumna „Device
ID”). Skopiuj go do notatnika.

**Local key** odczytasz w przeglądarce:

1. W menu **Cloud** wybierz **API Explorer**.
2. Po lewej znajdź grupę **Device Management** i pozycję w rodzaju
   **Query Device Details** („Get device information”).
3. W polu `device_id` wklej swój Device ID, kliknij **Submit Request**.
4. W odpowiedzi znajdź pole **`local_key`** i skopiuj jego wartość
   (16 znaków) do notatnika.

Sposób zapasowy (dla osób, które mają Pythona): kreator tinytuya w
prywatnym katalogu, opisany w `docs/user/tuya-keys.pl.md`.

> Notatnik z kluczami trzymaj prywatnie. Kto zna `local_key`, może
> sterować klimatyzatorem w Twojej sieci.

### B5. Adres IP klimatyzatora i stały adres

Bramka łączy się z klimatyzatorem po adresie IP w sieci domowej.

1. Znajdź adres: w routerze (lista „Urządzenia”, „Klienci DHCP”), w
   Smart Life (urządzenie, ikona ołówka lub „…”, „Informacje o
   urządzeniu”, pole „IP”) albo później w panelu bramki („Szukaj w
   sieci”, część F).
2. **W routerze ustaw rezerwację DHCP** dla tego adresu (menu „DHCP”,
   „LAN” albo „Rezerwacja adresów”), żeby klimatyzator zawsze dostawał
   ten sam adres. Bez tego po restarcie routera bramka może stracić
   połączenie.

---

<!-- section: host -->
## C. Komputer, na którym będzie działać bramka

Bramka działa w kontenerze Docker, cały czas, na komputerze w Twojej sieci
domowej. Potrzebujesz:

- **NAS z obsługą Dockera** (np. UGREEN, Synology, QNAP z procesorem Intel,
  AMD albo 64-bitowym ARM) albo **komputer / mini-PC z Linuksem** (np. Ubuntu);
- procesor **x86_64 (Intel lub AMD)** albo **64-bitowy ARM**, np. Raspberry
  Pi 4 lub 5 z systemem **64-bitowym** (`uname -m` wypisuje `x86_64` lub
  `aarch64`). ARM działa od pierwszej wersji po 0.1.26;
- komputer w **tej samej sieci** co klimatyzator (ta sama sieć domowa, nie
  sieć gości);
- około 300 MB miejsca na obraz i kilkadziesiąt MB na dane.

Windows nadaje się do prób (przez WSL 2, zob. `docs/user/install.pl.md`,
sekcja 8), ale do stałej pracy lepszy jest NAS albo Linux.

### C1. Docker

Sprawdź, czy Docker jest zainstalowany. Na NAS włącz aplikację Docker
(„Container Manager” / „Docker”) w centrum aplikacji. Na Ubuntu instrukcja
jest na <https://docs.docker.com/engine/install/ubuntu/>.

### C2. Terminal (SSH)

Wszystkie polecenia wpisujesz w terminalu tego komputera:

- na NAS włącz SSH w ustawieniach (np. „Terminal i SNMP” albo „SSH”), a
  potem połącz się z komputera: w Windows otwórz PowerShell i wpisz
  `ssh <użytkownik>@<adres NAS>`;
- na Linuksie otwórz aplikację „Terminal”.

Sprawdź Dockera:

```bash
docker compose version
```

Polecenie powinno wypisać numer wersji (np. `Docker Compose version
v2.x`). Jeśli pojawi się „permission denied”, poprzedzaj polecenia `docker`
słowem `sudo` (np. `sudo docker compose version`).

---

<!-- section: files -->
## D. Pobranie plików i konfiguracja

### D1. Katalog bramki

Utwórz katalog na bramkę i przejdź do niego. Na NAS wybierz udział, np.
`/volume1/docker`:

```bash
mkdir -p /volume1/docker/supla-gateway/config
cd /volume1/docker/supla-gateway
```

Na zwykłym Linuksie może to być np. `~/supla-gateway`
(`mkdir -p ~/supla-gateway/config && cd ~/supla-gateway`). **Wszystkie
kolejne polecenia wykonuj w tym katalogu.**

### D2. Pobranie plików z GitHuba

Sprawdź numer najnowszej wersji na
<https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/releases>
albo w `CHANGELOG.md` (w przykładach `0.1.26`). Potem:

```bash
V=0.1.26
BASE=https://raw.githubusercontent.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/v$V
curl -fsSLo docker-compose.yml "$BASE/docker-compose.yml"
curl -fsSLo .env "$BASE/.env.example"
chmod 600 .env
```

### D3. Plik `config/gateway.yaml`

Utwórz plik konfiguracji bramki. Klimatyzatory dodasz później w panelu,
więc lista urządzeń jest na razie pusta. Skopiuj całe polecenie (od `cat`
do `EOF` włącznie):

```bash
cat > config/gateway.yaml <<'EOF'
gateway:
  id: home-gateway
  name: Bramka klimatyzatorow
  supla_server: ${SUPLA_SERVER}
  channels:
    range_size: 16
  shutdown_grace_s: 10
  timeouts:
    command_confirm_s: 10
devices: []
EOF
```

Sprawdź, że powstał **plik** (a nie katalog):

```bash
ls -l config/gateway.yaml
```

Linia powinna zaczynać się od `-rw`.

### D4. Ustawienia w `.env`

Otwórz `.env` w edytorze:

```bash
nano .env
```

(Strzałki przesuwają kursor; zapis: `Ctrl+O`, Enter; wyjście: `Ctrl+X`.)

Zmień te linie (pozostałe zostaw bez zmian):

```bash
# obraz bramki z GitHuba (ta sama wersja co w D2)
GATEWAY_IMAGE=ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:0.1.26
# hasło panelu: co najmniej 8 znaków, wymyśl własne
GATEWAY_PANEL_PASSWORD=<hasło panelu>
# hasło magazynu kluczy klimatyzatorów: co najmniej 8 znaków, inne niż panelu
GATEWAY_SECRET_STORE_PASSWORD=<hasło magazynu>
# strefa czasowa
TZ=Europe/Warsaw
# konto SUPLA uzupełnisz w części G; na razie zostaw puste
SUPLA_EMAIL=
SUPLA_SERVER=
```

- Hasło panelu jest potrzebne, żeby panel był dostępny z innych komputerów
  i żeby działało dodawanie urządzeń.
- Hasło magazynu szyfruje klucze klimatyzatorów zapisane przez panel.
  **Zapisz oba hasła** w menedżerze haseł; bez hasła magazynu klucze trzeba
  będzie wpisać ponownie.
- Linia `GATEWAY_TRANSPORT=tinytuya` ma zostać taka, jaka jest.

### D5. Katalog `data` (przed pierwszym startem)

Bramka działa jako użytkownik o numerze 10001 i musi móc pisać do katalogu
`data`. Wykonaj **przed** pierwszym uruchomieniem:

```bash
mkdir -p data
sudo chown -R 10001:10001 data
sudo chmod 0700 data
```

(`sudo` zapyta o hasło Twojego użytkownika na tym komputerze.)

---

<!-- section: start -->
## E. Pierwsze uruchomienie

```bash
docker compose pull
docker compose up -d
```

Pierwsze polecenie pobiera obraz (ok. 250 MB). Po 10–60 sekundach sprawdź:

```bash
docker compose ps
```

W kolumnie stanu ma być `healthy` (zdrowy). Stan i dziennik:

```bash
docker exec supla-tuya-gateway gateway status --lang pl
docker compose logs --tail 50
```

Na tym etapie brak rejestracji w SUPLI (w logu `supla cloud not configured`) jest w porządku.

Teraz otwórz panel w przeglądarce na komputerze lub telefonie w tej samej
sieci:

```text
http://<adres komputera z bramką>:9040
```

Zaloguj się hasłem panelu z D4. Panel ma przełącznik PL/EN, °C/°F i motyw
w nagłówku (na telefonie pod „Więcej”).

---

<!-- section: panel -->
## F. Dodanie klimatyzatora w panelu

Panel prowadzi nowy klimatyzator kreatorem **„Nowe urządzenie”**. Kreator
niczego nie zapisuje do klimatyzatora: tylko czyta.

1. W panelu wejdź w **Urządzenia** i kliknij **Nowy model** (albo
   **Diagnostyka**, karta **Nowe urządzenie**).
2. **Krok 1 „Znajdź i dodaj”**: kliknij **Szukaj w sieci (6 s)**. Po chwili
   zobaczysz listę adresów z wersją protokołu. Przy adresie klimatyzatora
   (z B5) kliknij **Dodaj**. Jeśli lista jest pusta, kliknij **Dodaj
   ręcznie** i wpisz adres sam.
3. W oknie dodawania:
   - **Identyfikator**: krótka nazwa techniczna z małych liter, cyfr i
     myślników, np. `salon`. Nie zmieniaj jej później (od niej zależą
     numery kanałów w SUPLI);
   - **Nazwa**: nazwa widoczna w panelu i w SUPLI, np. `Klimatyzator salon`;
   - **Adres IP** i **Wersja protokołu**: wypełnione z wyszukiwania (albo
     wpisz adres i zostaw „automatycznie”);
   - **Profil**: zostaw **diagnostic-only** (urządzenie najpierw jest tylko
     odczytywane, bez kanałów SUPLA);
   - **Dalej**, potem wklej **Device ID** i **Local key** z B4;
   - **Dalej**, kliknij **Testuj połączenie**. Ma pojawić się „Połączono,
     wersja 3.x. Odczytano N DP”. Potem **Zapisz**.
4. Panel otworzy stronę urządzenia w kreatorze. **Krok 2 „Połączenie”**
   ma zielony znacznik „Połączono”.
5. **Krok 3 „Rozpoznanie”** porównuje dane klimatyzatora ze znanymi
   profilami:
   - jeśli któryś profil pasuje w całości (np. „8 z 8 funkcji pasuje
     (100%)”), Twój model jest najpewniej taki sam jak sprawdzony. Na razie
     **nie przełączaj**: najpierw połącz bramkę z SUPLĄ (część G);
   - jeśli nic nie pasuje dobrze, przejdź do kroku 4.
6. **Krok 4 „Funkcje”** (gdy profil nie pasuje): kliknij **Odkryj
   funkcje**. Kreator poprosi Cię o zmianę po kolei każdego ustawienia
   (z pilota albo Smart Life) i zapamięta, co się zmieniło. Trwa to ok.
   20–40 minut. Na końcu wróć do **Nowe urządzenie**.
7. **Krok 5 „Profil”**: wpisz nazwę profilu (litery, cyfry i myślniki, bez
   nazw marek, np. `ac-like-salon`) i kliknij **Zapisz profil i
   przełącz** dopiero po części G.
8. **Krok 6 „Udostępnij”**: **Pobierz raport** zapisuje plik bez kluczy,
   identyfikatorów i adresów. Jeśli Twój model jest nowy, dołącz go do
   zgłoszenia na GitHubie
   (<https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/issues>);
   pomożesz dodać profil dla innych.

---

<!-- section: supla -->
## G. Połączenie z SUPLĄ

### G1. Konto i serwer SUPLA

1. Zaloguj się na <https://cloud.supla.org>.
2. Odczytaj adres serwera swojego konta, w postaci `svrNN.supla.org`
   (widać go w SUPLA Cloud, np. w adresie strony lub w informacjach o
   koncie).
3. **Włącz rejestrację nowych urządzeń** (przełącznik na stronie „Moje
   urządzenia”). Przełącznik sam wyłącza się po pewnym czasie, więc włącz
   go tuż przed następnym krokiem.

### G2. Dane SUPLI w `.env`

```bash
nano .env
```

```bash
SUPLA_EMAIL=<e-mail konta SUPLA>
SUPLA_SERVER=<svrNN.supla.org>
```

Zapisz i uruchom bramkę z nowymi ustawieniami:

```bash
docker compose up -d
docker exec supla-tuya-gateway gateway status --lang pl
```

Po kilkunastu sekundach status pokazuje rejestrację w SUPLI jako
zarejestrowaną, a w aplikacji SUPLA pojawia się urządzenie **„SUPLA Tuya AC
gateway”**. To bramka; klimatyzatory będą jej podurządzeniami.

### G3. Przełączenie klimatyzatora na profil

1. Włącz ponownie rejestrację nowych urządzeń w SUPLA Cloud (G1, punkt 3).
2. W panelu otwórz **Nowe urządzenie** dla swojego klimatyzatora (lista
   „W trakcie rozpoznawania”).
3. Kliknij **Użyj profilu …** przy pasującym profilu (krok 3) albo **Zapisz
   profil i przełącz** (krok 5) i potwierdź **Przełącz**.
4. W aplikacji SUPLA pod bramką pojawią się kanały klimatyzatora:
   termostat, termometr, wentylator i inne, zależnie od profilu. Jeśli nie
   pojawią się w ciągu minuty, uruchom bramkę ponownie:
   `docker compose restart`.

Co znaczą kanały, jak działa harmonogram i tryby: `docs/user/supla.pl.md`.

**Sprawdź sterowanie.** Funkcje, które dla Twojego modelu nie zostały
potwierdzone zapisem, są tylko do odczytu. W panelu na stronie kreatora
kliknij **Sprawdź zapis**: kreator wyśle po kolei każdą komendę i zapyta,
czy klimatyzator ją wykonał.

---

<!-- section: problems -->
## H. Gdy coś nie działa

| Objaw | Co zrobić |
|---|---|
| `docker compose ps` nie pokazuje `healthy`, kontener się restartuje | `docker compose logs --tail 50`. Kod 78 i słowo `chown`: wykonaj ponownie D5 i `docker compose up -d`. Błąd `gateway.yaml`: porównaj plik z D3 (wcięcia to spacje) |
| Panel się nie otwiera | Sprawdź adres i port `9040`, czy komputer jest w tej samej sieci i czy w `.env` jest `GATEWAY_PANEL_PASSWORD` (bez hasła panel działa tylko na samym komputerze z bramką) |
| „Szukaj w sieci” nic nie znajduje | Klimatyzator musi być włączony do prądu i w tej samej sieci (nie w sieci gości). Zapora komputera musi przepuszczać UDP 6666, 6667 i 7000. Dodaj urządzenie ręcznie z adresem z routera |
| Test połączenia: „Błędny klucz lokalny” | Klucz zmienił się po ponownym parowaniu albo jest przepisany z błędem. Pobierz go jeszcze raz (B4). Dla działającego już urządzenia: Diagnostyka → **Stan i dziennik urządzenia** → **Zmień klucz lub adres** (kanały w SUPLI zostają) |
| Test połączenia: „Brak odpowiedzi pod adresem…” | Zły adres IP albo klimatyzator zmienił adres. Sprawdź adres w routerze i ustaw rezerwację DHCP (B5) |
| „Nie udało się ustalić wersji protokołu” | Wróć do kroku 1 okna dodawania i wybierz wersję ręcznie: kolejno `3.3`, `3.4`, `3.5` |
| Urządzenie raz działa, raz nie, gdy Smart Life jest otwarte | Zamknij Smart Life na telefonach w domu; aplikacja może zajmować połączenie lokalne |
| Klimatyzatora nie ma na liście urządzeń projektu Tuya (B3) | Inny region w projekcie niż w koncie Smart Life albo klimatyzator jest w aplikacji producenta (część A) |
| Komenda z SUPLI „wraca” albo klimatyzator czasem nie reaguje | Diagnostyka → **Stan i dziennik urządzenia**: dziennik pokazuje każdą komendę z wynikiem i czasem potwierdzenia, a pasek dostępności przerwy w połączeniu. Do zgłoszenia problemu dołącz **Paczkę dla zgłoszenia** |
| Bramka nie pojawia się w SUPLI | Włącz rejestrację nowych urządzeń w SUPLA Cloud i uruchom `docker compose restart`; sprawdź `SUPLA_EMAIL` i `SUPLA_SERVER` |

Więcej przypadków: `docs/user/troubleshooting.pl.md`.

---

<!-- section: security -->
## I. Bezpieczeństwo: czego nigdy nie udostępniać

- **Nigdy** nie wysyłaj nikomu (czat, forum, zgłoszenie na GitHubie, zrzut
  ekranu): pliku `.env`, `local_key`, Device ID, haseł panelu i magazynu,
  Access ID i Access Secret projektu Tuya.
- Udostępniać możesz raport z panelu (krok 6) i pliki diagnostyki, które
  zapisuje bramka: są zanonimizowane.
- Panel z hasłem jest przeznaczony do sieci domowej. Nie wystawiaj portu
  `9040` do internetu.
- Kopia zapasowa: katalog bramki z `.env`, `config/` i `data/` (zob.
  `docs/user/operations.pl.md`). Kopię trzymaj prywatnie, bo zawiera klucze.

<!-- section: next -->
## Co dalej

- [Panel lokalny](panel.pl.md): każdy ekran, historia temperatury,
  harmonogram.
- [Codzienna obsługa](operations.pl.md): aktualizacja do nowej wersji
  (zmień numer w `GATEWAY_IMAGE`, potem `docker compose pull && docker
  compose up -d`), logi, kopie zapasowe.
- [Pełna instalacja](install.pl.md) i [klucze Tuya](tuya-keys.pl.md):
  więcej szczegółów i inne sposoby.
