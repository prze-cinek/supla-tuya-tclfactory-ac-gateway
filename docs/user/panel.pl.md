# Panel lokalny (instrukcja użytkownika)

Panel lokalny to strona internetowa bramki dla Twojej sieci domowej. Działa w
tym samym kontenerze i startuje razem z nim. To instrukcja użytkownika; opis
techniczny to `docs/panel.pl.md`. Wersja angielska to `docs/user/panel.md` i
ma te same sekcje.

<!-- section: password -->
## 1. Najpierw ustaw hasło

Bez hasła panel działa w trybie „open”: każdy, kto dosięgnie portu, może
sterować klimatyzatorami. Dodawanie i usuwanie urządzeń, diagnostyka i
capture są wtedy odrzucane, a każdy ekran pokazuje pasek z ostrzeżeniem. Dla
bezpieczeństwa otwarty panel nasłuchuje tylko na samym NAS (`127.0.0.1`),
chyba że ustawisz `GATEWAY_PANEL_BIND`: ustaw hasło, żeby korzystać z panelu
w swojej sieci.

Lepszy sposób to plik z hasłem (sekret Dockera), bo hasło w `.env` widzi
każdy, kto może uruchomić `docker inspect` na hoście:

1. Utwórz plik poza katalogiem `data` bramki, np.
   `../gateway-secrets/panel_password`, z jedną linią: hasłem (8 znaków albo
   więcej; im dłuższe, tym lepiej).
2. Nadaj go użytkownikowi 10001:

   ```bash
   sudo chown 10001:10001 ../gateway-secrets/panel_password
   sudo chmod 0400 ../gateway-secrets/panel_password
   ```

3. W swoim `docker-compose.yml` odkomentuj linie `panel_password` (w
   `secrets:` usługi i na końcu pliku) oraz linię
   `GATEWAY_PANEL_PASSWORD_FILE: /run/secrets/panel_password`.
4. `docker compose up -d`.

Prostszy sposób: `GATEWAY_PANEL_PASSWORD=<hasło>` w `.env`, potem
`docker compose up -d`. Hasło krótsze niż 8 znaków działa, ale panel i
`gateway status` ostrzegają o nim (`password_short`).

Sesja trwa 2 godziny. Nowe hasło wylogowuje wszystkich.

<!-- section: open -->
## 2. Otwarcie panelu

W przeglądarce w tej samej sieci otwórz:

```text
http://<host>:9040
```

np. `http://192.0.2.20:9040`. Gdy host ma kilka sieci (LAN, VPN, Docker),
ustaw w `.env` `GATEWAY_PANEL_BIND=<adres LAN hosta>`. Żeby wyłączyć panel,
ustaw `GATEWAY_PANEL_ENABLED=false`; reszta bramki działa dalej. Windows z
WSL: zob. punkt 8 w `docs/user/install.pl.md`.

<!-- section: screens -->
## 3. Ekrany

| Ekran | Co tam robisz |
|---|---|
| S1 Logowanie | wpisujesz hasło panelu |
| S2 Sterowanie | jeden kafel na klimatyzator: nazwa i stan połączenia, okrągły przycisk zasilania (pod nim „włączone”/„wyłączone”), temperatura w pomieszczeniu, tryb jako kolorowa plakietka i −/+ dla temperatury zadanej; włączony kafel ma kolor swojego trybu, wyłączony jest szary; gdy działa harmonogram SUPLA, linijka z jego następną zmianą („o 22:00 → Chłodzenie 26,0 °C”, kropka w kolorze programu) |
| Tryb TV | kafle sterowania w dużym rozmiarze, na telewizor i jego pilota: zasilanie, −/+ i tryby, które profil może zapisać, bez diagnostyki; „Tryb TV” w S2 albo adres `#/tv` (zob. sekcja 6) |
| S3 Urządzenie | ostrzeżenie „Klimatyzator zmienił zestaw danych”, gdy zgłasza inne DP albo inny protokół niż wcześniej (opis niżej); pełne sterowanie: karta główna z temperaturą w pomieszczeniu, trybem, temperaturą zadaną (−/+ i suwak) i przyciskiem zasilania; karta „Ustawienia” z trybem, wentylatorem, wachlowaniem, położeniem żaluzji (tylko w panelu, bez kanału SUPLA) i funkcjami z kilkoma wartościami do wyboru, z podświetloną wybraną; karta „Funkcje” z przełącznikami i stanami funkcji tylko do odczytu (dźwięk, tryb snu); pod nią karta „Odczyty” z liczbami i tekstami tylko do odczytu (wilgotność, czujniki) w kolumnach (etykietę „niepotwierdzona” ma tylko wartość, dla której profil nie ma dowodu poziomu 1-3); ta sama funkcja jest w tej samej karcie dla każdego klimatyzatora; karta „Historia temperatury” (opis niżej); karta „Harmonogram SUPLA” z podglądem harmonogramu tygodniowego tylko do odczytu (działa albo tryb ręczny, program teraz, tydzień) |
| S4 Status | bezpieczeństwo panelu, połączenie z SUPLA Cloud, wersja bramki i czy jest nowsza (wtedy też kropka w menu), urządzenia z uwagami, ostatnie błędy |
| S5 Diagnostyka | u góry „Nowe urządzenie” (S8); dalej dwie sekcje. „Cała bramka”: paczka dla zgłoszenia i „Kopia zapasowa bramki” (zaszyfrowana kopia `data/`, zob. [eksploatacja](operations.pl.md)). „Urządzenie”: urządzenia jako małe kafle ze stanem połączenia (urządzenie bez profilu mówi o tym i prowadzi do swojego kreatora); narzędzia dla wybranego urządzenia: stan urządzenia (S9) i kreator capture jako odkrywanie funkcji, weryfikacja odczytu, weryfikacja zapisu albo pomiar energii; jego surowe punkty danych na żywo, tylko odczyt |
| S6 Kreator diagnostyczny | kreator capture, ten sam co `gateway capture`, z trybami; na końcu „Porównaj z profilem” (zob. `docs/user/device-discovery-and-capture.pl.md`) |
| S7 Urządzenia | lista urządzeń, dodanie urządzenia (adres, profil, protokół, `device_id`, `local_key`), usunięcie urządzenia dodanego w panelu; „Nowy model” otwiera S8; „Ustawienia” otwiera pod urządzeniem wiersz z jego nazwą, zdjęciem i kanałami w SUPLA (zob. niżej) |
| S9 Stan urządzenia | jakość połączenia (czasy odpowiedzi, błędy, ponowne połączenia, pasek dostępności), sprawdzenie połączenia, nowy `local_key` albo adres urządzenia z panelu, porównanie urządzenia, bramki i SUPLI oraz dziennik urządzenia (zob. niżej) |
| S8 Nowe urządzenie | prowadzona ścieżka dla modelu bez profilu: wyszukanie w sieci, dodanie jako nieznany model, porównanie ze znanymi profilami, lista funkcji, zapis profilu i przełączenie, raport do udostępnienia (zob. niżej) |

Paski na górze informują o braku hasła, utracie połączenia z bramką albo o
ostrzeżeniu. Panel ma strony pomocy (hasło, klucze, YAML, rejestracja w
SUPLI), które działają bez internetu, przełącznik polski/angielski, °C/°F
oraz motyw jasny i ciemny (w nagłówku; na telefonie pod „Więcej”). Wersja
bramki (np. `v0.1.20`) jest w nagłówku obok jej nazwy, na wąskim ekranie pod
nią; panel z hasłem pokazuje ją po zalogowaniu.

Warto wiedzieć:

- Przyciski temperatury wysyłają komendę 600 ms po ostatnim stuknięciu, więc
  kilka stuknięć daje jedną komendę.
- Ustawienie zmienione przy wyłączonym klimatyzatorze nie jest do niego
  wysyłane. Bramka je zapamiętuje (także po restarcie), panel pokazuje je z
  dopiskiem „zastosuję po włączeniu”, a zapis następuje około 2 sekundy po
  tym, jak klimatyzator zgłosi, że jest włączony: z panelu, z SUPLI albo z
  pilota. „Anuluj zmiany” na ekranie urządzenia kasuje wszystko, co czeka.
  Od razu działa tylko wyłączenie świeżego powietrza, które pracuje przy
  wyłączonym klimatyzatorze.
- Każde urządzenie przyjmuje najwyżej 10 komend w 10 sekund i jedną zmianę
  zasilania co 3 sekundy; potem panel wraca do potwierdzonej wartości.
- Klucze wpisane w S7 są zapisywane w zaszyfrowanym magazynie w
  `data/secrets/`. Dla lepszej ochrony ustaw w `.env`
  `GATEWAY_SECRET_STORE_PASSWORD` (albo `_FILE`); bez tego plik klucza leży
  obok magazynu.
- Panel nigdy nie zapisuje funkcji, na którą nie pozwala profil.
- **Historia temperatury** (S3): temperatura w pomieszczeniu z zakresem
  min–maks, temperatura zadana (przerywana), czas pracy (pasy w kolorze
  trybu) i pod spodem wilgotność. Zakresy 24 h / 7 dni / 30 dni / 90 dni;
  przybliżanie kółkiem myszy, dwoma palcami albo +/−, przeciąganie
  przesuwa, Shift i przeciąganie (albo narzędzie zaznaczania) przybliża
  fragment, dwuklik wraca. Po przybliżeniu wykres pokazuje dokładniejsze
  dane (aż do odczytu co minutę). Nad wykresem: minimum, średnia, maksimum,
  czas pracy i ile ostatnio trwało dojście do zadanej. „Pobierz CSV” zapisuje
  odczyty z widocznego zakresu (czas lokalny bramki) do arkusza.
- Bramka zapisuje jeden odczyt na klimatyzator na minutę, gdy jest
  połączony, w `data/history.sqlite3`, przez 90 dni (około 6–7 MB na
  urządzenie). Zmienisz to w `.env`: `GATEWAY_HISTORY_DAYS` (0 wyłącza,
  najwyżej 365) i `GATEWAY_HISTORY_MAX_MB` (domyślnie 100). Usunięcie
  urządzenia usuwa jego historię.
- **Nazwa i zdjęcie** (S7 „Ustawienia”, wymaga hasła panelu). *Nazwa*: do
  64 znaków, widoczna w panelu od razu. Urządzenie dodane w panelu dostaje
  nową nazwę w `devices.panel.yaml`; `gateway.yaml` jest w kontenerze tylko
  do odczytu, więc dla jego urządzeń bramka zapisuje nową nazwę w
  `data/device-settings.json`, a „Przywróć nazwę z pliku” wraca do nazwy z
  `gateway.yaml`. Nazwy kanałów w SUPLA Cloud się nie zmieniają: zmień je
  tam. *Zdjęcie*: JPG albo PNG (do 2 MB; większe zdjęcia przeglądarka
  pomniejsza), SVG (do 1 MB; odrzucany ze skryptami, osadzonymi dokumentami
  i odnośnikami do innych plików) albo rysunek DXF (do 5 MB), który bramka
  zamienia na jednokolorowy obrys SVG: linie, polilinie, okręgi, łuki,
  elipsy, splajny, bloki i zwykły tekst; kreskowania i rodzaje linii są
  pomijane. Plik DWG trzeba najpierw zapisać jako DXF (tekstowy, nie
  binarny), np. w LibreCAD albo w darmowym ODA File Converter. Drugie,
  niewymagane zdjęcie widać, gdy klimatyzator jest wyłączony; jeśli jest
  tylko jedno, widać je zawsze. Zdjęcie jest
  widoczne w S3 jako kafel na lewo od głównej karty (na węższych ekranach nad
  nią) i w S5 obok „Narzędzia dla”; leży w
  `data/device-images/` i znika razem z urządzeniem.
- **Zmienione dane klimatyzatora** (S3). Z pierwszych dziesięciu odczytów
  bramka uczy się dla każdego urządzenia protokołu i wszystkich numerów DP,
  które wysyła (`data/device-dps.json`); późniejsze nowe DP same dołączają do
  zestawu. Gdy DP z zestawu nie ma w żadnym odczycie przez około godzinę pracy
  (60 odczytów; odczyty wyłączonego klimatyzatora się nie liczą, bo po zaniku
  prądu może on nie podawać danych jednostki zewnętrznej aż do włączenia) albo protokół różni się przez trzy odczyty z rzędu, często po
  aktualizacji oprogramowania, S3 pokazuje ostrzeżenie z brakującymi DP,
  funkcjami, które straciły swój DP, i nowymi DP; w logu jest
  `device DP set changed`. „Sprawdź w kreatorze” otwiera kreator capture w
  trybie weryfikacji; „Przyjmij zmianę” (wymaga hasła panelu) robi z nowego
  zestawu punkt odniesienia. Urządzenie, które wróci do starego zestawu,
  samo kasuje ostrzeżenie.
- **Tabela surowych DP** (S5): „Znaczenie w profilu” nazywa też DP, które nie
  są funkcjami, na przykład DP 113 i 114 rodziny A: granice temperatury zadanej
  × 100 (3100 = 31 °C, 1600 = 16 °C). „Nieznany” znaczy, że nikt jeszcze nie
  ustalił, co ten DP robi.
- **Wykres energii** (S3, rodzina A): przełącznik „Temperatura | Energia”
  w karcie historii zmienia wykres. U góry średnia moc w watach, co najmniej
  10 minut na krok (urządzenie liczy co 0,01 kWh, więc 2 minuty pokazałyby
  tylko wielokrotności 300 W). Niżej zużycie na godzinę, a w zakresie dłuższym
  niż 60 godzin na dzień. „Moc teraz” to średnia z ostatnich 2 minut; znika,
  gdy urządzenie nic nie podało przez 5 minut. CSV zawiera wtedy pomiary
  energii. Wykres zaczyna się od wersji, która go ma.
- **Zużycie energii** (S3 „Odczyty”, rodzina A). Dzisiaj, wczoraj i ostatnie
  30 dni w kWh. Klimatyzator podaje zużycie co 2 minuty z krokiem 0,01 kWh, a
  bramka je sumuje, więc liczenie zaczyna się od wersji z tą funkcją i nie
  obejmuje czasu, gdy bramka stoi albo nie ma połączenia. `poll_interval_s`
  musi być mniejsze niż 120. Porównanie z licznikiem energii (2026-12-23,
  jedna jednostka) było zgodne.
- **„Brudny filtr” zostaje po czyszczeniu.** Bramka tylko odczytuje ten
  komunikat i nie może go skasować. Na jednostce z rodziny A skasowało go
  odcięcie zasilania na chwilę (sprawdzone raz, na jednej jednostce).
- **Kanały w SUPLA** (S7 „Ustawienia”, wymaga hasła panelu). Po jednym
  polu wyboru na każdą funkcję dodatkową profilu (`features.*`, np. eco,
  tryb cichy, podświetlenie, sygnał dźwiękowy): zaznaczona dostaje własny
  kanał w SUPLA, niezaznaczona działa tylko w panelu. Domyślny wybór
  wynika z `local_only` w profilu („(w profilu: tylko panel)” widać, gdy
  wybór jest inny); wybór dotyczy jednego urządzenia, leży w
  `data/device-settings.json` i działa od razu, bez restartu bramki. Nowy
  kanał uruchamia ponownie proces SUPLA, żeby go zarejestrować: najpierw
  włącz rejestrację nowych urządzeń w SUPLA Cloud (zob. [SUPLA](supla.pl.md)).
  Wyłączony kanał zostaje w SUPLI jako nieaktywny i wraca pod tym samym
  numerem po ponownym włączeniu. Nad listą „Wolne miejsca na kanały:
  11 z 12” liczy miejsca w zakresie kanałów urządzenia
  (`channels.range_size` minus cztery stałe kanały). Raz dane miejsce
  zostaje na stałe, także dla kanału wyłączonego albo funkcji, której nie
  ma już w profilu. Gdy miejsc brak, funkcji, która nigdy nie miała kanału,
  nie da się zaznaczyć („(brak wolnego miejsca)”);
  pozostałe dalej się włącza i wyłącza. Funkcja, którą profil chce mieć z
  kanałem, a dla której zabrakło miejsca, trafia do „Ostatnich błędów” w S1
  (`extra_channel_range_full`).
- **Ciche komendy** (S7 „Ustawienia”, wymaga hasła panelu; tylko dla
  profilu z `quiet_command`: `AC-like-Fresh` i `AC-like-Teta`). „Wysyłaj
  komendy bez sygnału dźwiękowego” sprawia, że każdy zapis bramki (panel i
  SUPLA) wyłącza też sygnał, w tym samym pakiecie (Fresh: bit w DP 123,
  Teta: DP 16). Domyślnie
  wyłączone; wybór jest zapisany w `data/device-settings.json`, a
  urządzenie raz łączy się ponownie. Sprawdzone na
  Freshu i na Tecie. API: `POST
  /api/v1/devices/{id}/quiet-commands` z `{"enabled": true}` albo `false`.
- **Termometr w pokoju** (S7 „Ustawienia”, wymaga hasła panelu; domyślnie
  wyłączony). Bramka czyta termometr z innego urządzenia SUPLI, a karta
  „Termometr w pokoju” w S3 pokazuje odczyt, czujnik klimatyzatora i nastawę.
  Grzanie: włączane poniżej jednego progu, wyłączane przy drugim; chłodzenie
  to lustrzane odbicie. Bez „Steruj klimatyzatorem” widać tylko, co bramka by
  zrobiła. Z nim działa **termostat**:
  - włącza klimatyzator z nastawą co najmniej 4 °C za drugim progiem (dalej,
    gdy czujnik klimatyzatora się do niej zbliża) i wyłącza go, gdy pokój
    osiągnie próg; praca i postój trwają co najmniej po 10 minut;
  - zmiana zasilania, trybu albo temperatury inną drogą (panel, aplikacja
    SUPLA, harmonogram tygodniowy, odliczanie, pilot) **wstrzymuje** go,
    dopóki nie naciśniesz „Wznów sterowanie” na karcie albo nie zapiszesz
    formularza; pozostałe funkcje go nie wstrzymują;
  - bez dobrego odczytu przez 15 minut (albo z tym samym przez godzinę) nic
    nie włącza, a pracujący klimatyzator dostaje nastawę równą drugiemu
    progowi i sam kończy pracę;
  - odznaczenie sterowania albo usunięcie termometru wyłącza pracujący
    klimatyzator;
  - SUPLA pokazuje to, co klimatyzator naprawdę robi: gdy termostat czeka,
    jest wyłączony;
  - gdy zatrzyma się sama bramka, pracujący klimatyzator zostaje z ostatnią
    nastawą. Przed dłuższym zatrzymaniem bramki wyłącz klimatyzator.

  Żeby to ustawić, podaj ID
  kanału z SUPLA Cloud, drogę („Przez serwer SUPLI” działa z każdym
  termometrem, „Z sieci domowej” wymaga urządzenia z SupLAN) i progi
  (5-35 °C, odstęp co najmniej 0,5 °C). Potem zatwierdź dostęp w SUPLA
  Cloud. Zapisanie innego kanału albo drogi łączy bramkę z SUPLĄ od nowa
  (kilka sekund offline). Każda zmiana decyzji trafia do dziennika
  urządzenia (S9). SupLAN wymaga protokołu 30 i działa tylko wtedy, gdy
  któreś urządzenie ma termometr; jego klucze są w `data/supla/`. API: `POST
  /api/v1/devices/{id}/room-sensor` z `{"sensor": {"channel_id": 1234,
  "via": "server", "mode": "heat", "start_at": 19,
  "stop_at": 22, "control": false}}` albo `{"sensor":
  null}`.
- **Wstrzymanie połączenia** (S7 „Ustawienia”, wymaga hasła panelu).
  Klimatyzator Tuya przyjmuje jedno połączenie lokalne naraz; „Wstrzymaj
  na” 15 min, 30 min, 1 h albo 2 h zwalnia je dla innego programu (bramki
  testowej, sesji capture na innym komputerze). Urządzenie zachowuje
  konfigurację i kanały SUPLA, które w tym czasie są niedostępne (stan
  „wyłączone”); „Wstrzymane do 14:35” pokazuje koniec, a „Połącz teraz”
  kończy wcześniej. Po czasie bramka łączy się sama; restart bramki też
  kończy wstrzymanie (nie jest zapisywane). API: `POST
  /api/v1/devices/{id}/pause` z `{"minutes": 1-720}` albo `{"minutes":
  null}`. Z komputera robi to `tools/dev-takeover.sh` (zob.
  `docs/dev/development.pl.md`).
- **Nowe urządzenie** (S8, wymaga hasła panelu; z S7 „Nowy model” albo z
  karty „Nowe urządzenie” w S5). Sześć ponumerowanych kroków, bieżący jest
  wyróżniony:
  1. *Znajdź i dodaj*: „Szukaj w sieci” nasłuchuje 6 s urządzeń Tuya i
     pokazuje adres, protokół i to, czy bramka już je zna; „Dodaj” otwiera
     formularz z wpisanym adresem, protokołem i profilem `diagnostic-only`
     (jeszcze bez kanałów SUPLA). „Dodaj ręcznie” działa bez wyszukiwania.
  2. *Połączenie*: połączono z wersją protokołu i liczbą DP albo stan
     (błąd klucza: zły `local_key`/`device_id`; brak połączenia: sprawdź
     adres i wersję protokołu).
  3. *Rozpoznanie*: trzy znane profile najlepiej pasujące do bieżących DP
     („8 z 8 funkcji pasuje”), co się różni i DP spoza profilu. „Użyj
     profilu …” przełącza na niego urządzenie. To podpowiedź, nie dowód:
     potem sprawdź odczyt i zapis.
  4. *Funkcje*: każda funkcja jako potwierdzona, zaobserwowana, w profilu,
     prawdopodobna albo nieznana, z jej DP; „Odkryj funkcje” otwiera
     kreator capture.
  5. *Profil*: po sesji odkrywania nadaj profilowi nazwę (bez nazw marek) i
     „Zapisz profil i przełącz”. Profil trafia do
     `data/profiles/<nazwa>.yaml` i działa od razu, bez nowego obrazu;
     „Pobierz propozycję” daje YAML do przejrzenia. Funkcja jest
     zapisywalna tylko z dowodem poziomu 1–3.
  6. *Udostępnij*: „Pobierz raport” zapisuje plik JSON z wersją protokołu,
     DP, dopasowaniami, listą funkcji i propozycją profilu, bez
     identyfikatorów, kluczy i adresów, do dołączenia do zgłoszenia nowego
     modelu.

  Przełączyć można tylko urządzenie dodane w panelu, które wciąż działa z
  `diagnostic-only`; dostaje wtedy kanały SUPLA w swoim zakresie kanałów.
  Urządzenie z `gateway.yaml` zmienia profil w pliku (restart). Wyszukiwanie
  i kreator nigdy nie zapisują niczego do klimatyzatora.
- **Stan i dziennik urządzenia** (S9, wymaga hasła panelu; karta „Stan i
  dziennik urządzenia” w S5 dla wybranego urządzenia):
  - *Połączenie*: stan, protokół, typowy i najdłuższy czas odpowiedzi,
    zapytania, połączenia i błędy od startu oraz dostępność z ostatniej
    godziny do 7 dni jako pasek (zielony połączony, czerwony brak połączenia
    albo błąd klucza, żółty łączenie). „Sprawdź połączenie” odczytuje
    urządzenie i podaje czas; rozłączone urządzenie łączy ponownie.
    „Zmień klucz lub adres” (urządzenie dodane w panelu) przyjmuje nowy
    `local_key` po ponownym parowaniu w Smart Life, nowy adres IP albo nowy
    identyfikator Tuya. Kanały w SUPLI zostają. Rozłączone urządzenie jest
    najpierw testowane z nowymi danymi i nic nie jest zapisywane, gdy test
    się nie uda.
  - *Urządzenie, bramka i SUPLA*: dla każdej funkcji wartość potwierdzona
    przez klimatyzator, wartość, którą chce ustawić bramka, i wysłana do
    SUPLI oraz to, czy planowane kanały SUPLA są zarejestrowane.
  - *Dziennik*: komendy z SUPLI i panelu z wynikiem i czasem do
    potwierdzenia przez urządzenie, zmiany stanu ze źródłem (SUPLA, panel,
    poza bramką: pilot albo Smart Life), zmiany surowych DP i połączenia.
    Trzymany 7 dni w `data/history.sqlite3` (wyłączony przez
    `GATEWAY_HISTORY_DAYS=0`), filtr rodzajów, pobieranie CSV.
- **Paczka dla zgłoszenia** (karta w S5): ZIP ze stanem bramki, ostatnimi
  błędami i dla każdego urządzenia jakością połączenia, porównaniem i
  dziennikiem z 24 godzin. Identyfikatory urządzeń, klucze, adresy MAC i IP
  są usunięte; przejrzyj ją przed udostępnieniem. Logu kontenera w niej nie
  ma.

<!-- section: https -->
## 4. HTTPS (opcjonalnie)

1. Włóż certyfikat `panel.crt` i niezaszyfrowany klucz `panel.key` do
   `config/tls/` w katalogu bramki, potem
   `sudo chown 10001:10001 config/tls/panel.key && sudo chmod 0400 config/tls/panel.key`.
2. Odkomentuj `- ./config/tls:/config/tls:ro` w `docker-compose.yml`.
3. W `.env`: `GATEWAY_PANEL_TLS_CERT_FILE=/config/tls/panel.crt` i
   `GATEWAY_PANEL_TLS_KEY_FILE=/config/tls/panel.key`, potem
   `docker compose up -d`.

Panel odpowiada wtedy tylko pod `https://<host>:9040`. Gdy plików nie da się
użyć (brak, zła para, klucz z hasłem), panel wraca do zwykłego HTTP i mówi o
tym: pasek w panelu, `tls_fallback_http` w `gateway status` i w logu.

<!-- section: proxy -->
## 5. Za reverse proxy

Jeśli nginx albo Caddy daje panelowi nazwę (np. `https://panel.lan`), dopisz
ten adres do `.env`:

```bash
GATEWAY_PANEL_PUBLIC_ORIGIN=https://panel.lan
```

Najpierw ustaw hasło panelu: proxy przekierowujące na `127.0.0.1:9040`
wystawiłoby inaczej otwarty panel do sieci. Bez ustawienia adresu każda
zmiana przez proxy jest odrzucana (403). Proxy musi
przekazywać nagłówki `Host`, `Origin` i `X-Requested-With` i nie może
buforować `/events`. Przykład dla nginx jest w `docs/panel.pl.md`.

<!-- section: tablet -->
## 6. Tablet na ścianie

- Używaj stałego adresu hosta (rezerwacja DHCP) i zapisz go w zakładkach
  albo dodaj do ekranu głównego.
- Ustaw hasło; tablet zostaje zalogowany przez 2 godziny na sesję, potem
  pyta ponownie.
- Po 35 sekundach bez danych panel pokazuje „Brak połączenia z bramką” i sam
  łączy się ponownie.
- Wyłącz automatyczne tłumaczenie stron w tablecie; język zmieniaj w
  panelu.

**Tryb TV.** Otwórz adres panelu z `#/tv` na końcu (na przykład
`http://192.0.2.20:9040/#/tv`) albo naciśnij „Tryb TV” w S2. Ekran pokazuje
jedną dużą kartę na klimatyzator i obsługuje się go samym pilotem: strzałki
przesuwają ramkę do następnego przycisku, OK go naciska, + i − (albo kanał
w górę i w dół) zmieniają temperaturę klimatyzatora, na którym jest ramka,
Wstecz (Escape albo Backspace na klawiaturze) wraca do S2. Nie ma tam
diagnostyki; do niej wyjdź z trybu TV. Z hasłem zaloguj się raz na
telewizorze; sesja trwa 2 godziny, tak jak na tablecie.

<!-- section: risks -->
## 7. Pozostałe ryzyka prostymi słowami

- Bez hasła każdy w Twojej sieci (i złośliwa strona, która oszuka Twoją
  przeglądarkę) może sterować klimatyzatorami. Ustaw hasło.
- Bez HTTPS hasło przechodzi przez sieć niezaszyfrowane.
- Nie ma blokady po wielu błędnych hasłach, jest tylko 1 sekunda
  opóźnienia. Używaj długiego hasła.
- Ciasteczko sesji należy do adresu hosta, więc inne aplikacje webowe na tym
  samym hoście mogą je zobaczyć. Osobna nazwa przez reverse proxy tego
  unika.
- Hasło w `.env` widać w `docker inspect`. Wybieraj plik z hasłem.
