# Termometr z pokoju i SupLAN: klimatyzator dogrzewa pomieszczenie

Stan na 2026-12-28 (bramka 0.1.38, `supla-device` v26.12). Bramka umie
czytać termometr i pokazać, co by zrobiła (etap A w rozdziale 7), a po
włączeniu „Steruj klimatyzatorem” sama włącza i wyłącza klimatyzator (etap B,
pierwsza próba autora udana). Jest też osobny program do próby odczytu (rozdział 6).

**Cel autora:** inny termometr mówi klimatyzatorowi „grzej” albo „nie grzej”,
zależnie od swoich odczytów. Czujnik klimatyzatora o tym nie decyduje.

**W skrócie:**

- **Dziś, bez zmian w bramce:** dwie reakcje w SUPLA Cloud (rozdział 2).
  Wymagają internetu.
- **Od 0.1.38:** termostat w bramce z osobnym wyborem czujnika (rozdział 3).
- **SupLAN** (rozdział 5) nie jest do tego konieczny. Potrzebny jest dopiero po
  to, żeby odczyt termometru SUPLI działał bez internetu.

Etykiety: `FACT` (ze źródłem), `HYPOTHESIS`, `UNVERIFIED`.

## 1. Jak ma działać dogrzewanie

Użytkownik ustawia dwa progi na termometrze, np. 19 i 22 °C:

| Odczyt termometru | Polecenie dla klimatyzatora |
|---|---|
| poniżej 19 °C | **grzej** |
| między 19 a 22 °C | bez zmian: obowiązuje ostatnie polecenie |
| 22 °C lub więcej | **nie grzej** |

Odstęp między progami to histereza, tu 3 °C. Jest potrzebny, żeby klimatyzator
nie włączał się i nie wyłączał przy każdej drobnej zmianie. Dwa progi są
czytelniejsze niż „temperatura i histereza”: SUPLA włącza grzanie
swoich termostatów o połowę histerezy poniżej nastawy (`FACT`: `proto.h`, opis
`TEMPERATURE_HISTERESIS`), więc te same „3 °C” mogłyby znaczyć co innego.

Dlaczego decyduje bramka albo SUPLA, a nie klimatyzator:

- `FACT`: I FEEL działa tylko w pilocie. Lokalnie nie ma DP, do którego
  dałoby się wpisać temperaturę z pokoju
  (`docs/research/dps-evidence-table.md`); najbliższe modele w tuya-local też
  go nie mają.
- `FACT`: wskazanie innego termometru głównego w SUPLA Cloud nic by nie dało.
  Nasz kanał termostatu przekazuje nastawę, a reguluje sam klimatyzator.
- Własny czujnik klimatyzatora wisi pod sufitem, gdzie przy grzaniu jest
  najcieplej. Dlatego „grzej” musi oznaczać też **wysoką nastawę** (np.
  26 °C przy górnym progu 22 °C). Inaczej klimatyzator sam zwolni za wcześnie.
  O końcu grzania decyduje termometr w pokoju.

Odstęp 3 °C oznacza wyraźne wahania temperatury. Klimatyzator inwerterowy
zwykle zużywa mniej prądu, gdy pracuje długo i słabo, niż gdy startuje na
pełnej mocy (`HYPOTHESIS` dla tych modeli). Dlatego oba progi mają
być ustawieniami.

## 2. Wersja na dziś: dwie reakcje w SUPLA Cloud

Termometr musi być w SUPLI. W SUPLA Cloud, na stronie termometru, w reakcjach:

| Reakcja | Warunek | Działanie na kanale klimatyzatora |
|---|---|---|
| Start | temperatura poniżej 19 °C | ustaw tryb grzania i temperaturę 26 °C |
| Koniec | temperatura co najmniej 22 °C | wyłącz |

- `FACT` (kod `supla-cloud` v26.11.02 i `supla-core` v26.11.01): reakcja na
  termometrze może mieć próg i próg wznowienia, a termostat przyjmuje
  „włącz”, „wyłącz” oraz tryb z temperaturą.
- `UNVERIFIED`: cały zestaw na prawdziwym koncie, w tym to, czy reakcja ruszy,
  gdy w chwili jej utworzenia w pokoju jest już poniżej progu. Kod porównuje
  poprzedni i nowy odczyt, więc może czekać na przejście przez próg.

Ograniczenia: bez internetu nie działa. Awaria termometru w trakcie grzania
zostawia klimatyzator włączony (wtedy trzyma własną nastawę 26 °C). Reakcja
włączy też klimatyzator, który ktoś celowo wyłączył; na lato trzeba ją
wyłączyć. Reakcje ustawia się osobno dla każdego klimatyzatora.

To także najtańsza próba: kilka dni pokaże, czy progi i nastawa 26 °C
są wygodne, zanim powstanie kod.

## 3. Wersja docelowa: termostat w bramce

### Zasady

Wartości są propozycją na start, do sprawdzenia na urządzeniu.

| Zasada | Propozycja | Powód |
|---|---|---|
| Włączenie funkcji | osobno dla urządzenia, domyślnie wyłączone | zmienia sposób sterowania |
| Tryb | grzanie albo chłodzenie (lustrzane odbicie), wybierane w ustawieniach; osuszanie, wentylator i auto bez termostatu | podgląd zna oba |
| Progi | „grzej poniżej” i „nie grzej od”, odstęp co najmniej 0,5 °C, u autora 3 °C | decyduje termometr |
| Nastawa w czasie grzania | górny próg + 4 °C (chłodzenie: − 4 °C), w zakresie profilu 16–31 °C; gdy klimatyzator mimo to sam przerwie, bramka podnosi nastawę (chłodzenie: obniża) | czujnik klimatyzatora jest pod sufitem i bywa cieplejszy o więcej niż 4 °C |
| Koniec grzania | wyłączenie zasilania | niska nastawa zamiast wyłączenia zostawia pracujący wentylator |
| Najkrótszy czas grzania i postoju | po 10 minut | ochrona sprężarki |
| Najdłuższe grzanie bez efektu | ostrzeżenie po 3 godzinach | otwarte okno, zły pokój |
| Brak świeżego odczytu | po 15 minutach ostrzeżenie; trwające grzanie dostaje nastawę równą górnemu progowi i czujnik klimatyzatora, nowe się nie zaczyna | awaria nie przegrzewa pokoju |
| Niemożliwy odczyt | poza 0–45 °C pomijany | uszkodzony czujnik |
| Restart bramki | stan (czeka, grzeje, wyłączony) z dysku | bez podwójnego startu |

Termometr z jednym odczytem na kilka minut wystarcza: pokój zmienia
temperaturę wolno.

### Najtrudniejsza część: „czeka” to nie „wyłączony”

Dziś bramka zna jeden stan: ten potwierdzony przez klimatyzator. Z termostatem
są dwa i nie wolno ich pomylić:

- **żądany**: człowiek chce dogrzewania między 19 a 22 °C;
- **wysłany**: klimatyzator jest teraz wyłączony albo grzeje z nastawą 26 °C.

Bez tego rozdziału SUPLA pokazałaby „wyłączony” albo 26 °C zamiast progów, a
bramka nie wiedziałaby, czy wolno jej znowu włączyć grzanie.

| Zdarzenie | Co ma się stać |
|---|---|
| człowiek wyłącza klimatyzator (panel, SUPLA, pilot, Smart Life) | termostat też się wyłącza i sam nie wraca |
| człowiek zmienia temperaturę w panelu lub SUPLI | nowy górny próg; dolny przesuwa się razem z nim |
| człowiek zmienia tryb albo temperaturę pilotem | termostat się wstrzymuje i mówi o tym w panelu |
| harmonogram tygodniowy albo odliczanie w SUPLI | zmienia górny próg; koniec odliczania wyłącza termostat |
| bramka kończy grzanie | „czeka”: panel pokazuje progi i odczyt termometru |

`UNVERIFIED`: jak pokazać „czeka” w SUPLI. Termostat SUPLI ma osobny tryb i
flagę „grzeje”, więc tryb „grzanie” bez tej flagi powinien pasować.

### Miejsca do zmiany

- `gateway/state/`: żądany stan obok potwierdzonego, zapis na dysk i
  odróżnienie zapisów termostatu od zmian pilotem;
- `CommandSource` i `ChangeSource` w `gateway/state/model.py`: nowe źródło,
  widoczne w dzienniku zdarzeń;
- `gateway/bridge.py` i `supla/src/hvac_channel.cc`: SUPLA dostaje żądany stan
  i flagę grzania;
- nowy moduł termostatu z samą logiką (bez sieci), testowany zegarem testowym;
- nowy moduł źródeł temperatury ze wspólnym interfejsem: wartość i czas;
- panel: termometr, dwa progi i stan „grzeje / czeka” na ekranie urządzenia
  (najpierw `.kiro/steering/panel-ui.md` i `panel-design.md`).

### Wariant łagodniejszy: korekta nastawy

Zamiast włączać i wyłączać, bramka może stale poprawiać nastawę:

```text
nastawa wysłana = temperatura żądana + (czujnik klimatyzatora − czujnik w pokoju)
```

Przykład: żądana 22, klimatyzator czyta 25, w pokoju 21, więc wysłana to 26.
Temperatura jest wtedy równiejsza, ale termometr nie mówi już wprost „grzej”
albo „nie grzej”. To najbliższy odpowiednik I FEEL, nie główny cel autora. Używa tego samego czujnika i tego samego rozdziału stanów,
więc może być drugim trybem do wyboru. Fresh podaje własną temperaturę w
pełnych stopniach, więc dokładność to około 1 °C.

## 4. Skąd wziąć temperaturę

| Źródło | Kiedy | Bez internetu | Ocena |
|---|---|---|---|
| **Link bezpośredni SUPLA Cloud** z samym prawem odczytu | dziś | nie | najprostszy start; bez logowania do konta w bramce |
| MQTT z serwera SUPLA | dziś | nie | odczyt od razu po zmianie, ale wymaga klienta MQTT i danych dostępu |
| REST API SUPLA Cloud | dziś | nie | token daje szerszy dostęp niż potrzeba |
| Lokalny MQTT (np. Zigbee2MQTT) | dziś | tak | dobre, jeśli w domu jest już broker |
| Czujnik drugiego klimatyzatora w tej bramce | dziś | tak | gotowe dane, ale sensowne tylko w tym samym pomieszczeniu |
| Server Stream (protokół 30) | serwer wydany, do próby | nie | działa też z czujnikiem bez SupLAN |
| **SupLAN D2D** (protokół 30) | serwer wydany, do próby | tak | docelowo; termometr też musi mieć SupLAN |

### Link bezpośredni (propozycja na pierwszy etap)

Sprawdzone w kodzie `supla-cloud` v26.11.02, nie na prawdziwym koncie:

- `FACT`: `GET /direct/<id>/<kod>/read?format=json` zwraca stan kanału, a dla
  termometru pole `temperature`
  (`src/Controller/ExecuteDirectLinkController.php`,
  `src/Model/ChannelStateGetter/TemperatureChannelStateGetter.php`).
- `FACT`: Cloud przyjmuje też `PATCH /direct/<id>` z `code` i `action` w
  treści. Wtedy kod nie trafia do adresu ani do logów serwerów po drodze.
- `FACT`: każdy odczyt dopisuje wpis do dziennika w Cloud. Pytanie co 5 minut
  to 288 wpisów na dobę, więc nie pytać częściej.
- Kod linku to sekret: trzymać go jak klucze urządzeń (`gateway/secrets/`),
  nigdy w logach, kopiach bez hasła ani przykładach.
- `UNVERIFIED`: co zwraca Cloud, gdy termometr jest offline. Bramka musi to
  rozpoznać, bo stara wartość wyglądałaby na świeżą.

## 5. SupLAN: stan i warunki

SupLAN pozwala urządzeniom SUPLA czytać i sterować sobie nawzajem w sieci
lokalnej, także bez internetu, po jednorazowym nadaniu uprawnień przez serwer.

| Element | Stan na 2026-12-28 |
|---|---|
| `supla-device` v26.12 | jest, też na Linuksie; domyślnie wyłączony, eksperymentalny, format może się zmienić |
| Nasza bramka | od 0.1.37 protokół 30 (`kSuplaProtocolVersion`), z powrotem do 27 dla starszych serwerów; SupLAN od 0.1.38, tylko gdy urządzenie ma termometr w pokoju |
| `supla-core` (serwer) | v26.12 z 2026-12-24 ma protokół 30 i SupLAN; serwer autora zgłasza już protokół 30 |
| `supla-cloud` | v26.12 z 2026-12-27 ma ekran zgód na dostęp do kanałów; `UNVERIFIED`, czy konto autora już go ma |
| Aplikacja na Androida | w kodzie nie ma śladu SupLAN, więc telefon nadal potrzebuje serwera |

Co dałby bramce:

- **bramka czyta czujnik**: termometr do rozdziału 3 albo czujnik
  okna, który wyłącza klimatyzator (`Supla::RemoteChannel`, prawo READ);
- **inne urządzenie steruje klimatyzatorem**: np. przycisk albo sterownik na
  ESP (prawo CONTROL).

Do sprawdzenia przy wdrożeniu:

1. `enableSupLan()` na Linuksie. `FACT`: domyślna fabryka w
   `src/supla/suplan/platform_bootstrap.cpp` jest tylko dla ESP; Linux ma własną
   w `extras/porting/linux`, a my nie używamy konfiguracji YAML z przykładu.
2. Gdzie zapisują się klucze i uprawnienia oraz czy obejmuje je nasza kopia
   zapasowa. To sekrety.
3. Czy polecenie z sieci lokalnej przechodzi przez `GatewayHvac` i te same
   kontrole w rdzeniu co polecenie z chmury (zakres, potwierdzenie zapisu).
4. Wpływ protokołu 28–30 na istniejące kanały. `FACT` (kod biblioteki i
   serwera v26.12): dla naszych rodzajów kanałów nie ma osobnych gałęzi, a bez
   stosu SupLAN serwer nie nadaje tożsamości. `UNVERIFIED` na prawdziwym koncie:
   rejestracja, harmonogram, odliczanie.
5. Sieć: UDP 2016 i multicast. Kontener ma już `network_mode: host`; zapora
   NAS-a i osobne sieci Wi-Fi mogą blokować wykrywanie.
6. Drugie urządzenie z SupLAN do testów, np. ESP32 z przykładem
   `examples/esp/SupLanRemoteThermometer`.

## 6. Próba odczytu bez zmian w bramce

`supla/probe/` to osobny program próbny. Rejestruje się w SUPLI jako
**osobne urządzenie** z własną tożsamością, więc próba nie dotyka kanałów
bramki. Nie ma go w obrazie Dockera.

| Rola | Co robi |
|---|---|
| `reader` | prosi o prawo odczytu termometru, wypisuje zgodę i odczyty, a wartość pokazuje też na swoim kanale |
| `source` | termometr ze zmyśloną temperaturą od 20 do 22 °C; do próby bez drugiego urządzenia z SupLAN |

Przed próbą włącz w SUPLA Cloud dodawanie nowych urządzeń. Numer kanału
(`CHANNEL`) to identyfikator termometru z Cloud, nie numer kanału w urządzeniu.
E-mail i serwer program bierze z pliku `ENV_FILE` (domyślnie `.env`).

1. **Przez serwer**, działa z każdym termometrem i z dowolnego komputera:
   `make suplan-probe ROLE=reader CHANNEL=12345 VIA=server`
2. Gdy program napisze „czeka na zgodę”, zatwierdź ją w Cloud.
3. **W sieci lokalnej**, termometr musi mieć SupLAN:
   `make suplan-probe ROLE=reader CHANNEL=12345`
4. Gdy takiego termometru nie ma: w drugim terminalu
   `make suplan-probe ROLE=source`, a w `CHANNEL` numer jego kanału.

Ograniczenia: WSL w trybie NAT jest odcięty od multicastu z sieci domowej.
Punkt 3 z prawdziwym termometrem trzeba uruchomić na komputerze z Linuksem albo
na NAS-ie. Punkt 4 mieści się na jednym komputerze.

Wynik do zapisania: czy zgoda pojawia się w Cloud, po jakim czasie przychodzi
odczyt i czy trwa po odłączeniu internetu.
Po próbie usuń oba urządzenia „SupLAN probe” w Cloud i katalog
`build/suplan-probe/` (są w nim tożsamość i klucze, czyli sekrety).

`FACT` (sprawdzone 2026-12-28 bez konta): program buduje się, uruchamia stos
SupLAN na Linuksie z protokołem 30 i otwiera UDP z multicastem.
`UNVERIFIED`: rejestracja, zgoda i odczyt na prawdziwym koncie.

## 7. Kolejność prac

| Etap | Zakres | Warunek startu |
|---|---|---|
| **0. Reakcje w SUPLI** | rozdział 2, bez kodu | termometr w SUPLI |
| **A. Pomiar** (wydanie 0.1.38) | bez zapisu: panel pokazuje temperaturę z pokoju i to, co termostat by zrobił; źródło to od razu SupLAN albo serwer SUPLI (`gateway/room.py`, `supla/src/room_thermometer.cc`) | — |
| **B. Termostat w bramce** (wydanie 0.1.38, wersja ostrożna) | grzanie i chłodzenie, `gateway/thermostat.py` | kilka dni etapu A z sensownymi decyzjami |
| **B2. Żądany stan w SUPLI** | SUPLA pokazuje progi i „czeka”; harmonogram i zmiana temperatury przesuwają progi | pierwsza próba etapu B udana (2026-12-28) |
| **C. SupLAN jako źródło** | protokół 30, odczyt termometru w sieci lokalnej | udana próba z rozdziału 6 |
| **D. SupLAN: sterowanie** | klimatyzator udostępniony innym urządzeniom | etap C działa stabilnie |

Wersja ostrożna etapu B: SUPLA pokazuje stan klimatyzatora, a nie progi. Każda
zmiana zasilania, trybu albo temperatury spoza termostatu (także z harmonogramu
i odliczania) wstrzymuje go do ręcznego wznowienia. Etapy B i B2 są gotowe, gdy:

- panel i SUPLA pokazują górny próg i „czeka” zamiast „wyłączony”;
- wyłączenie pilotem zostaje wyłączeniem: bramka nie włącza grzania sama;
- harmonogram SUPLI i odliczanie działają jak przed zmianą;
- po odłączeniu termometru pokój się nie przegrzewa;
- po restarcie w trakcie grzania i w trakcie czekania stan jest ten sam;
- na prawdziwym urządzeniu zachowany jest najkrótszy czas grzania i postoju.

W etapie A trzeba sprawdzić na prawdziwym koncie:

- gdzie w SUPLA Cloud pojawia się zgoda i po jakim czasie przychodzi odczyt;
- jak często przychodzą odczyty przy stałej temperaturze. Panel pokazuje
  godzinę odczytu. Termostat liczy 15 minut od chwili, gdy termometr przestał
  być dostępny, a ten sam odczyt przestaje mu wystarczać po godzinie;
- co widać po wyłączeniu termometru.

## 8. Jak wrócić do tematu

Najpierw zrób próbę z rozdziału 6. Potem przejrzyj wydania [supla-core](https://github.com/SUPLA/supla-core/releases)
i [supla-cloud](https://github.com/SUPLA/supla-cloud/releases) oraz listę zmian
[supla-device](https://github.com/SUPLA/supla-device/blob/main/CHANGELOG.md):
czy SupLAN nadal jest oznaczony jako eksperymentalny.

Decyzje dla autora przed startem:

1. Jaki to termometr, w którym pokoju i czy jest już w SUPLI?
2. Jakie progi na start? Przykład w tej notatce: grzej poniżej 19 °C, nie grzej
   od 22 °C.
3. Czy klimatyzator ma sam włączać grzanie, gdy nikogo nie ma w domu?
4. Czy wystarczy działanie z internetem, czy czekać na SupLAN?
5. Który klimatyzator pierwszy? Propozycja: Fresh, bo ma ciche komendy.

Źródła w submodule: `third_party/supla-device/docs/howto/remote-channels.md`,
`third_party/supla-device/extras/examples/linux/README.md` (rozdział SupLAN),
`third_party/supla-device/CHANGELOG.md` (26.12).
