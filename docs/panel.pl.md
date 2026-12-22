# Panel lokalny

Panel lokalny to strona bramki dla sieci lokalnej: kafelki urządzeń,
sterowanie (zasilanie, tryb, temperatura zadana), dodawanie i usuwanie
urządzeń, diagnostyka i kreator capture. Działa w procesie bramki
(`gateway run`) w tym samym kontenerze, nie potrzebuje osobnej usługi ani
kroku budowania i ten projekt nigdy nie wystawia go do internetu. Wersja
angielska to `docs/panel.md` i ma te same sekcje w tej samej kolejności.
Każda zmienna z tego dokumentu jest też w `.env.example`.

<!-- section: start -->
## Uruchomienie i adres

Panel startuje razem z bramką i nasłuchuje na
`GATEWAY_PANEL_BIND:GATEWAY_PANEL_PORT`, domyślnie `0.0.0.0:9040`. Kontener
używa `network_mode: host`, więc to adres samego NAS: otwórz
`http://<adres NAS>:9040` w przeglądarce w tej samej sieci. Bez hasła i bez
`GATEWAY_PANEL_BIND` panel nasłuchuje tylko na `127.0.0.1` (log: `panel
without password listens on 127.0.0.1 only`), więc niechroniony panel nigdy
nie jest przypadkiem dostępny z sieci. Ustaw hasło albo świadomie adres, żeby
go otworzyć.

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `GATEWAY_PANEL_ENABLED` | `true` | `false` wyłącza panel; reszta bramki działa dalej |
| `GATEWAY_PANEL_BIND` | `0.0.0.0` (`127.0.0.1` bez hasła) | Adres nasłuchu. Zalecany: adres LAN NAS, np. `192.168.1.10` |
| `GATEWAY_PANEL_PORT` | `9040` | Port nasłuchu |

Pusta wartość w `.env` znaczy „nieustawione”. Domyślne `0.0.0.0` nasłuchuje
na każdym interfejsie NAS (LAN, VPN, mosty Dockera); gdy NAS ma więcej niż
jedną sieć, ustaw adres LAN. Przed pierwszym startem sprawdź, czy port jest
wolny: `ss -ltnp | grep 9040` na NAS.

Panel nigdy nie zatrzymuje bramki: gdy nie może wystartować (zajęty port,
adres, którego NAS nie ma, start dłuższy niż 10 s), log pokazuje
`panel start_failed kind=<powód>`, `gateway status` pokazuje
`panel: start_failed kind=<powód>` w `problems`, a kontener zostaje
`healthy`. Healthcheck nie zależy od panelu. Linia startowa w logu to
`panel started mode=<open|protected|misconfigured> tls=<on|off> ...`.

<!-- section: password -->
## Hasło

Bez hasła panel działa w trybie `open`: każdy, kto dotrze do portu, może
sterować urządzeniami; każdy ekran pokazuje o tym pasek, a dodawanie i
usuwanie urządzeń, diagnostyka i capture są odrzucane
(`password_required`). Z hasłem (tryb `protected`) każde wywołanie API
wymaga sesji.

W trybie `open` panel odrzuca też publiczną nazwę DNS w adresie (403
`forbidden_origin`), bo obca strona mogłaby przez taką nazwę dostać się do
panelu za pośrednictwem przeglądarki (DNS rebinding). Działają adresy IP,
nazwy bez kropki, `localhost`, `.local`, `.lan`, `.home`, `.internal`,
`.home.arpa` oraz hosty z `GATEWAY_PANEL_PUBLIC_ORIGIN`.

| Zmienna | Znaczenie |
|---|---|
| `GATEWAY_PANEL_PASSWORD` | Hasło w `.env` (nigdy w `docker-compose.yml`) |
| `GATEWAY_PANEL_PASSWORD_FILE` | Ścieżka pliku z hasłem, np. `/run/secrets/panel_password` (zalecane) |

Zalecane: `GATEWAY_PANEL_PASSWORD_FILE` z sekretem Docker (przykład
`panel_password` w `docker-compose.yml`; plik na hoście z właścicielem
10001 i prawami 0400). Hasło z `.env` trafia do środowiska kontenera, które
`docker inspect` pokazuje każdemu, kto może uruchamiać polecenia Dockera na
NAS, i zostaje w środowisku PID 1 (`tini`). Bramka usuwa hasło z własnego
środowiska przy starcie, więc proces SUPLA i inne procesy potomne nigdy go
nie dostają, i oznacza proces jako niezrzucalny (`dumpable`).

- Hasło krótsze niż 8 znaków działa, z ostrzeżeniem `password_short` w
  logu, w `gateway status` i w panelu.
- Nieczytelny albo pusty plik hasła daje tryb `misconfigured`: API odpowiada
  503, dopóki plik nie zostanie poprawiony, a kontener uruchomiony ponownie.
- Sesja trwa 2 godziny i jest w ciasteczku `gw_session` (`HttpOnly`,
  `SameSite=Strict`). Sesje przetrwają restart z tym samym hasłem (klucz to
  `/data/panel/jwt.key`, także w `make backup-data`). Nowe hasło kończy
  wszystkie sesje; usunięcie `jwt.key` też.
- Na błędne hasło panel odpowiada po 1 sekundzie, a naraz trwają najwyżej
  2 sprawdzenia (kolejne dostają `429 busy`). Nie ma blokady po wielu
  próbach; log pokazuje ostrzeżenie z adresem i liczbą prób.

<!-- section: https -->
## HTTPS i powrót do HTTP

HTTPS jest opcjonalne i korzysta z plików PEM zamontowanych w kontenerze:

1. Umieść `panel.crt` i niezaszyfrowany `panel.key` w `./config/tls` obok
   `docker-compose.yml`; plik klucza z właścicielem 10001 i prawami 0400
   (`chown 10001:10001 panel.key && chmod 0400 panel.key`).
2. Odkomentuj linię `- ./config/tls:/config/tls:ro` w `docker-compose.yml`.
3. Ustaw w `.env`: `GATEWAY_PANEL_TLS_CERT_FILE=/config/tls/panel.crt` i
   `GATEWAY_PANEL_TLS_KEY_FILE=/config/tls/panel.key`, potem
   `docker compose up -d`.

Panel odpowiada wtedy tylko przez HTTPS na tym samym porcie; obok nie ma
HTTP. Gdy plików nie da się użyć, panel wraca do HTTP i o tym mówi
(`panel: tls_fallback_http kind=<powód>` w logu, w `gateway status` i jako
pasek w panelu):

| `kind` | Przyczyna |
|---|---|
| `missing_variable` | ustawiona jest tylko jedna z dwóch zmiennych |
| `unreadable_file` | plik nie istnieje albo nie da się go odczytać |
| `mismatched_pair` | klucz nie pasuje do certyfikatu |
| `encrypted_key` | klucz ma hasło (nieobsługiwane) |
| `invalid_file` | inny błąd TLS |

Plik klucza czytelny dla grupy albo innych działa dalej, z ostrzeżeniem w
logu. `*.key` i `*.pem` są w `.gitignore` i `.dockerignore`, a kontrola
obrazu odrzuca każdy plik `*.key`, więc klucze są tylko na hoście.

<!-- section: reverse-proxy -->
## Reverse proxy

Reverse proxy autora (nginx, Caddy) może dać panelowi nazwę hosta i TLS.
Panel przyjmuje zmianę (`POST`, `DELETE`) tylko z nagłówkiem
`X-Requested-With: gateway-panel` i `Origin` równym własnemu adresowi, więc
adres, którego używa przeglądarka, trzeba wpisać:

- `GATEWAY_PANEL_PUBLIC_ORIGIN=https://panel.lan` (kilka originów po
  przecinku). Jeden błędny wpis odrzuca całą zmienną
  (`panel: public_origin_invalid` w `gateway status`), a zmiany przez proxy
  dostają 403, dopóki wpis nie zostanie poprawiony.
- Przy publicznym originie `https://` ciasteczko sesji dostaje `Secure`.
- Proxy musi przekazywać `Host`, `Origin` i `X-Requested-With`, nie może
  buforować `/events` (panel wysyła `X-Accel-Buffering: no` dla nginx) i
  potrzebuje limitu czasu odczytu dłuższego niż 15 s.

Minimalny przykład dla nginx:

```nginx
location / {
    proxy_pass http://192.168.1.10:9040;
    proxy_set_header Host $host;
    proxy_http_version 1.1;
    proxy_read_timeout 60s;
}
```

<!-- section: live-updates -->
## Odświeżanie na żywo

Strona dostaje stany urządzeń ze strumienia `GET /events` (Server-Sent
Events). Pierwsza ramka to migawka wszystkich urządzeń, potem jedna ramka na
zmianę. Po 15 sekundach bez ramki panel wysyła komentarz `: ping` razem ze
zdarzeniem `ping` (dane `{}`): przeglądarka nigdy nie pokazuje stronie
komentarzy, więc strona pilnuje zdarzenia `ping` i po 35 s ciszy łączy się
ponownie i pokazuje pasek „Brak połączenia z bramką”. Naraz otwartych jest najwyżej 16 strumieni; strumień
zamyka się, gdy wygasa jego sesja albo po wylogowaniu.

<!-- section: limits -->
## Limity komend

Dla ochrony klimatyzatorów panel przyjmuje najwyżej 10 komend na urządzenie
w 10 sekund i najwyżej jedną zmianę zasilania urządzenia co 3 sekundy;
kolejne dostają `429` z `Retry-After`, a strona wraca do wartości
potwierdzonej. Przyciski temperatury wysyłają komendę 600 ms po ostatnim
stuknięciu. Przy wolnej kolejce urządzenia zapis zaczyna się około 0,9 s po
ostatnim stuknięciu; gdy urządzenie było właśnie czytane (np. odczyt
potwierdzający poprzedniej komendy), bramka czeka dodatkowo do
`rate_limit.min_interval_ms` (500 ms), więc zapis może się zacząć około 1,15
do 1,4 s po stuknięciu. Panel nigdy nie zapisuje punktu danych bez
potwierdzenia na urządzeniu (`422 unconfirmed_function`).

<!-- section: monitoring -->
## Sprawdzanie panelu na NAS

| Pytanie | Polecenie |
|---|---|
| Czy panel wystartował i w jakim trybie | `docker compose logs gateway \| grep 'panel started'` |
| Problemy panelu | `docker exec supla-tuya-gateway gateway status` (`problems`, wpisy `panel: ...`) |
| Czy port nasłuchuje | `ss -ltnp \| grep 9040` na NAS |
| Stan kontenera | `docker inspect --format '{{.State.Health.Status}}' supla-tuya-gateway` |
| Pamięć i CPU | `docker stats --no-stream supla-tuya-gateway` |

Gdy panel sprawia problem, ustaw `GATEWAY_PANEL_ENABLED=false` w `.env` i
uruchom `docker compose up -d`; `/data/panel/` zostaje i nic innego się nie
zmienia.

<!-- section: risks -->
## Ryzyka szczątkowe

- **DNS rebinding.** Bez hasła panel odrzuca nieznane publiczne nazwy DNS
  (zobacz Hasło). Zostaje nazwa w domenie lokalnej, którą zarządza ktoś
  wewnątrz sieci. Z hasłem działa każda nazwa, ale taka strona nie ma sesji:
  ciasteczko sesji należy do adresu, którego używa autor, a nie do nazwy
  atakującego.
- **Brak blokady logowania.** Logowanie ma stałe opóźnienie 1 s po błędnym
  haśle i najwyżej 2 sprawdzenia naraz, ale nie ma blokady. Używaj długiego
  hasła.
- **Ciasteczko na hoście NAS.** Ciasteczko należy do adresu NAS, a nie do
  portu, więc inne aplikacje webowe na tym samym hoście NAS mogą je zobaczyć
  w przeglądarce (ciasteczka nie rozdzielają portów). Gdy na NAS działają
  inne aplikacje webowe, lepiej użyć osobnej nazwy hosta przez reverse proxy.
- **Hasło w konfiguracji kontenera.** `GATEWAY_PANEL_PASSWORD` w `.env` widać
  przez `docker inspect`; używaj pliku hasła.
- **Domyślnie bez HTTPS.** Bez plików TLS hasło i sesja idą przez sieć
  lokalną otwartym tekstem.
- **Tryb `open`.** Bez hasła każdy w sieci może sterować urządzeniami.
- **Wyszukiwanie w sieci i zapisane profile.** Z hasłem zalogowany
  użytkownik może uruchomić wyszukiwanie UDP (S8; tylko nasłuch, jedno
  naraz) i zapisać profil w `data/profiles/`. Zapisany profil przechodzi tę
  samą walidację co profile z obrazu, nigdy go nie zastępuje (istniejący
  identyfikator jest odrzucany) i podlega zasadzie zapisu (tylko poziomy
  1–3).
- **Zdjęcia urządzeń.** Z hasłem zalogowany użytkownik może wysłać zdjęcie
  urządzenia (S7). Bramka sprawdza JPG i PNG po pierwszych bajtach i
  odrzuca SVG z DOCTYPE, skryptami, atrybutami zdarzeń, osadzonymi
  dokumentami, animacjami albo odnośnikami poza plik; rysunek DXF zamienia
  na SVG własny konwerter bramki, z limitami rozmiaru (5 MB), liczby
  obiektów, punktów i zagnieżdżeń. Każde zdjęcie jest wysyłane z
  `Content-Security-Policy: sandbox; default-src 'none'` i `nosniff`, a
  panel pokazuje je tylko w `img`, gdzie SVG niczego nie uruchamia.
  Wysyłany plik jest czytany w kawałkach, do 5 MB i w ciągu 15 s.
- **Nowy klucz z panelu, dziennik i paczka dla zgłoszenia.** Z hasłem
  zalogowany użytkownik może wymienić `local_key`, identyfikator Tuya albo
  adres urządzenia z panelu (S9); klucz trafia tylko do zaszyfrowanego
  magazynu i nigdy nie wraca w odpowiedzi. Dziennik trzyma wartości DP i
  komendy przez 7 dni w `data/history.sqlite3` (tylko identyfikator
  urządzenia z panelu). Paczka dla zgłoszenia jest zanonimizowana (bez
  identyfikatorów Tuya, kluczy, adresów MAC i IP) i przepuszczona przez
  redakcję, ale zawiera nazwy i stany urządzeń: użytkownik decyduje, komu ją
  wyśle.
