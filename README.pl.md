# Bramka SUPLA dla klimatyzatorów Tuya

Mała bramka w Dockerze, która łączy klimatyzatory obsługujące lokalny
protokół Tuya (LAN) z [SUPLĄ](https://www.supla.org/). Rozmawia z
klimatyzatorami tylko w Twojej sieci domowej, pokazuje każdy z nich w
aplikacji SUPLA jako termostat z kanałami dodatkowymi i ma własny lokalny
panel webowy. Wersja angielska tego pliku to [README.md](README.md).

![Panel bramki: cztery klimatyzatory z temperaturą w pokoju, trybem i temperaturą zadaną](docs/img/control.pl.png)

<!-- section: what -->
## Co to jest

- Jeden kontener Docker na Twoim komputerze (np. NAS UGREEN DXP2800 albo
  mały komputer z Linuksem).
- W środku rdzeń w Pythonie rozmawia z każdym klimatyzatorem przez lokalny
  protokół Tuya, a proces w C++ na oficjalnej bibliotece `supla-device`
  rozmawia z SUPLA Cloud. W tym samym kontenerze działa lokalny panel
  webowy.
- W normalnej pracy chmura Tuya nie jest używana. Identyfikator urządzenia
  (`device_id`) i klucz lokalny (`local_key`) każdego klimatyzatora są
  potrzebne raz, do konfiguracji.
- Znaczenie punktów danych (DP) klimatyzatora pochodzi z profilu urządzenia
  w `profiles/`. Funkcja jest zapisywalna tylko z dowodem z prawdziwego
  urządzenia tej rodziny: odczytem lokalnym, schematem urządzenia albo
  potwierdzoną zmianą. Które funkcje naprawdę zapisano na prawdziwym
  urządzeniu, pokazuje tabela
  [Sprawdzone na prawdziwym urządzeniu](#sprawdzone-na-prawdziwym-urządzeniu).

<!-- section: works -->
## Co działa

Z profilem `AC-like-Fresh` (klimatyzatory „rodziny B”, protokół 3.3) każdy
klimatyzator jest w SUPLI podurządzeniem z tymi kanałami:

| Kanał SUPLA | Co możesz zrobić |
|---|---|
| Termostat (HVAC) | włącz/wyłącz, tryb chłodzenie, grzanie albo auto, temperatura zadana 16–31 °C co 0,5 °C, harmonogram tygodniowy |
| Termometr | temperatura w pomieszczeniu |
| Wentylator (suwak) | auto, cichy, niski, średnio-niski, średni, średnio-wysoki, wysoki, turbo |
| Nawiew, swing (suwak) | wyłączony, poziomy, pionowy |
| Świeże powietrze (suwak) | wyłączony, niski, średni, wysoki, auto |
| Wilgotność | wilgotność w pomieszczeniu, tak jak podaje ją urządzenie (tylko odczyt; testowane urządzenie zawsze podawało 0) |

Lokalny panel (`http://<host>:9040`) pokazuje kafelek każdego klimatyzatora,
pozwala nim sterować, dodawać i usuwać urządzenia, oglądać surowe dane i
uruchomić kreator capture, który pomaga opisać nowy model.

<!-- section: pictures -->
## Panel na zrzutach ekranu

Pokoje, temperatury i historia na zrzutach są wymyślone; panel działa tu na
symulowanych urządzeniach. Ma motyw ciemny i jasny, po polsku i po angielsku.

**Jeden klimatyzator:** tryb, wentylator, wachlowanie, świeże powietrze i
przełączniki, które ma dane urządzenie.

![Ekran jednego klimatyzatora z ustawieniami i funkcjami](docs/img/device.pl.png)

**Historia i harmonogram:** temperatura i czas pracy z ostatnich 24 godzin do
90 dni oraz harmonogram tygodniowy ustawiony w aplikacji SUPLA.

![Wykres historii temperatury i tygodniowy harmonogram SUPLA](docs/img/history.pl.png)

**Zużycie energii** (Teta): moc i kWh na godzinę albo dzień. Mierzy je sam
klimatyzator; w jednym porównaniu zgadzały się z licznikiem energii.

![Wykres mocy i zużycia energii z ostatniej doby](docs/img/energy.pl.png)

**Na telefonie:**

<p>
  <img src="docs/img/phone-control.pl.png" alt="Kafelki klimatyzatorów na telefonie" width="300">
  <img src="docs/img/phone-device.pl.png" alt="Jeden klimatyzator na telefonie" width="300">
</p>

<!-- section: verification -->
## Sprawdzone na prawdziwym urządzeniu

Poziomy dowodów profilu `AC-like-Fresh`, tak jak w
`profiles/AC-like-Fresh.yaml` (test pilnuje zgodności tej tabeli z
profilem). `device_confirmed_change` z `write`: bramka zapisała wartość i
klimatyzator się zmienił. `device_read` z `read`: znaczenie widać było w
odczytach lokalnych, gdy zmieniał je pilot i Smart Life, ale zapisu bramki
nie sprawdzono na urządzeniu. `device_schema`: ze schematu samego urządzenia, tylko odczyt.

| Funkcja | Poziom dowodu | Sprawdzone na urządzeniu |
|---|---|---|
| `power` | `device_confirmed_change` | `write` |
| `target_temperature` | `device_confirmed_change` | `write` |
| `current_temperature` | `device_schema` | `read` |
| `mode` | `device_confirmed_change` | `write` |
| `fan_speed` | `device_confirmed_change` | `write` |
| `swing` | `device_confirmed_change` | `write` |
| `features.fresh_fan` | `device_confirmed_change` | `write` |
| `features.humidity_current` | `device_schema` | `read` |
| `features.sleep` | `device_read` | `read` |
| `features.eco` | `device_read` | `read` |
| `features.light` | `device_read` | `read` |
| `features.beep` | `device_read` | `read` |
| `features.uv` | `device_read` | `read` |
| `features.gentle_wind` | `device_read` | `read` |
| `features.louver_vertical` | `device_confirmed_change` | `write` |
| `features.louver_horizontal` | `device_confirmed_change` | `write` |
| `features.fault_code` | `hypothesis` | `none` |
| `features.filter_dirty` | `hypothesis` | `none` |
| `features.fresh_filter_dirty` | `hypothesis` | `none` |
| `features.air_quality` | `hypothesis` | `none` |
| `features.pm25` | `hypothesis` | `none` |
| `features.eco_temperature` | `hypothesis` | `none` |

Każdą zapisywalną funkcję `AC-like-Fresh` poza bitami DP 123 bramka
zapisała i sprawdzono ją na urządzeniu (2026-12-19, położenie żaluzji 2026-12-23). Eco, podświetlenie, UV
i łagodny nawiew (bity DP 123 widziane w sesjach capture) czekają na takie
sprawdzenie; łagodny nawiew działa tylko w chłodzeniu. To samo sprawdzono dla `AC-like-Teta`:
zasilanie, temperaturę zadaną, tryb, wentylator, wachlowanie, położenie
żaluzji, eco i tryb cichy. Na innym egzemplarzu tej samej rodziny i tak sprawdź raz każdą
funkcję i porównaj źródło ostatniej zmiany w panelu z samym
klimatyzatorem.

<!-- section: models -->
## Jakie klimatyzatory

Bramka powinna działać z klimatyzatorami, które da się dodać do aplikacji
Tuya (Smart Life) i które obsługują lokalny protokół Tuya, np. z tymi
modelami Rotenso: Roni, Elis, Teta, Luve, Fresh, Konsi i Kasai Pro Heat+.

Każdy model może wymagać osobnego profilu urządzenia, bo ta sama funkcja
może siedzieć w innym punkcie danych. Działający profil, z głównymi zapisami
sprawdzonymi na urządzeniu, mają dwa modele:

- **Fresh** (`AC-like-Fresh`, protokół 3.3): kanały z tabeli wyżej. Eco,
  podświetlenie, UV, łagodny nawiew, sygnał dźwiękowy i tryb snu są tylko w
  panelu (każdy przełącznik może dostać kanał SUPLA w S7); „ciche komendy”
  w S7 wysyłają każdą komendę bez sygnału dźwiękowego (sprawdzone na
  urządzeniu).
- **Teta** (`AC-like-Teta`, protokół 3.5): termostat (włącz/wyłącz, tryb,
  temperatura zadana 16–31 °C co 1 °C, harmonogram tygodniowy), termometr,
  suwaki wentylatora i wachlowania, przełącznik eco i suwak trybu cichego.
  Ochrona przed pleśnią i łagodny nawiew są przełącznikami w panelu (każdy
  może dostać kanał SUPLA w S7). Podświetlenie, sygnał dźwiękowy, Health i
  samoczyszczenie są widoczne tylko w panelu, tak samo odczyty: zużycie
  energii oraz, z etykietą „niepotwierdzona”, brudny filtr i temperatura na
  zewnątrz. „Ciche komendy” działają i tutaj (sprawdzone na urządzeniu).

Każdy inny model startuje z profilem `diagnostic-only`; kreator capture w panelu pomaga
go opisać (zob. `docs/user/device-discovery-and-capture.pl.md`).

Nazwy marek i modeli mówią tylko, z czym projekt ma działać. Nikt nie rości
sobie do nich żadnych praw, a projekt nie jest związany z ich właścicielami.
Korzysta wyłącznie z tego, na co już dziś pozwala lokalny protokół Tuya, i
używasz go na własną odpowiedzialność (zob. zastrzeżenie niżej).

<!-- section: limits -->
## Znane ograniczenia

- **Tryby osuszania i wentylatora.** Biblioteka `supla-device` jeszcze ich
  nie obsługuje. Ustawisz je pilotem albo w panelu; gdy urządzenie w nich
  pracuje, SUPLA pokazuje termostat jako `OFF`. Żeby wyłączyć klimatyzator z
  SUPLI, wybierz najpierw inny tryb (np. chłodzenie), a potem `OFF`.
- **Eco, podświetlenie, UV i łagodny nawiew na Freshu** to przełączniki w
  panelu (bity DP 123); ich zapisu przez bramkę nie sprawdzono jeszcze na
  urządzeniu. Łagodny nawiew działa tylko w chłodzeniu.
- **Położenie żaluzji** (Fresh i Teta) ustawisz tylko w panelu. Na Tecie
  wachlowanie i położenie to jedno ustawienie: włączenie albo wyłączenie
  wachlowania kasuje wybrane położenia.
- **Suwak wentylatora na 0 %.** Prędkość wentylatora nie ma wartości `off`;
  suwak ustawiony na 0 % wybiera najbliższy krok, czyli `auto`.
- **Ile klimatyzatorów.** Jedno urządzenie SUPLA ma najwyżej 128 kanałów.
  Przy domyślnym `gateway.channels.range_size: 16` to 8 klimatyzatorów;
  Fresh potrzebuje 6 kanałów, więc `range_size: 6` mieści 21. Rozmiar
  zakresu dotyczy urządzeń dodanych później, więc wybierz go przed pierwszym
  startem.
- **I Feel** nie jest obsługiwany: działa tylko w pilocie.
- **Opóźnienie.** Zmiana zwykle dociera do klimatyzatora ok. 0,9 s po
  ostatnim stuknięciu. Gdy urządzenie było właśnie odczytywane, trwa to ok.
  1,15–1,4 s.
- **Zużycie energii** (Teta) nie obejmuje czasu, gdy bramka nie działa.
- Na razie działający profil mają tylko dwa modele (Fresh i Teta). Inne
  startują z profilem `diagnostic-only` i najpierw potrzebują sesji capture.
- Obraz jest budowany dla amd64 (x86_64) i arm64 (64-bitowy ARM, np.
  Raspberry Pi 4 lub 5 z systemem 64-bitowym). Wersja arm64 jest testowana
  tylko na serwerze GitHuba, jeszcze nie na takiej płytce. Systemy 32-bitowe
  nie są obsługiwane.

<!-- section: disclaimer -->
## Zastrzeżenie

To nieoficjalny projekt hobbystyczny. Nie jest tworzony, popierany ani
wspierany przez SUPLĘ, Tuya ani żadnego producenta klimatyzatorów. Nazwy
marek pojawiają się tylko do opisu zgodności. Bramka zapisuje ustawienia do
Twojego klimatyzatora przez sieć lokalną. Używasz jej na własne ryzyko;
oprogramowanie jest bez żadnej gwarancji (zob. `LICENSE`). Nigdy nie
udostępniaj kluczy lokalnych, pliku `.env` ani kopii katalogu danych.

<!-- section: license -->
## Licencja

| Część | Licencja |
|---|---|
| Kod tego repozytorium: Python, panel, źródła C++ w `supla/` | MIT (`LICENSE`) |
| Biblioteka `supla-device` (`third_party/supla-device`) | GPL-2.0-or-later |
| Skompilowany program `supla-gateway`, także w obrazie | w całości GPL-3.0-or-later |

`supla-gateway` jest połączony z `supla-device`, więc GPL obejmuje cały ten
program. Jest to wersja 3, bo program używa też OpenSSL 3 (Apache-2.0), a tej
licencji nie da się połączyć z wersją 2. Część w Pythonie to osobny program,
który rozmawia z nim przez lokalne gniazdo, i pozostaje na licencji MIT.

Kod źródłowy każdego wydanego obrazu to to repozytorium pod tagiem `vX.Y.Z`,
z submodułami w przypiętych tam commitach. Od 0.1.36 jest też w
[wydaniu](https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/releases)
jako jeden plik, `supla-tuya-gateway-X.Y.Z-source.tar.gz` (pliki „Source code”
tworzone przez GitHuba nie zawierają submodułów). Pozostałe składniki:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); teksty licencji: `LICENSES/`.

<!-- section: guides -->
## Instrukcje

Instrukcje dla użytkownika (krok po kroku):

- **[Szybki start: klimatyzator w SUPLI krok po kroku](docs/user/quickstart.pl.md)**
- [Spis instrukcji](docs/user/index.pl.md)
- [Instalacja](docs/user/install.pl.md)
- [Identyfikator urządzenia i klucz lokalny](docs/user/tuya-keys.pl.md)
- [Wyszukanie i opisanie urządzenia](docs/user/device-discovery-and-capture.pl.md)
- [SUPLA](docs/user/supla.pl.md)
- [Panel lokalny](docs/user/panel.pl.md)
- [Codzienna obsługa](docs/user/operations.pl.md)
- [Rozwiązywanie problemów](docs/user/troubleshooting.pl.md)

Dla programistów:

- [Dokumentacja programisty](docs/dev/index.pl.md)
- [Architektura](docs/architecture.pl.md), [protokół mostu](docs/ipc-protocol.pl.md),
  [panel (opis techniczny)](docs/panel.pl.md), [decyzje (ADR)](docs/adr/index.md)
- Zasady bezpieczeństwa: [SECURITY.md](SECURITY.md); stan projektu:
  [PROJECT_STATUS.md](PROJECT_STATUS.md)
