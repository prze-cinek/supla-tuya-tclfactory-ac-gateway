# Bramka SUPLA dla klimatyzatorów Tuya

Mała bramka w Dockerze, która łączy klimatyzatory obsługujące lokalny
protokół Tuya (LAN) z [SUPLĄ](https://www.supla.org/). Rozmawia z
klimatyzatorami tylko w Twojej sieci domowej, pokazuje każdy z nich w
aplikacji SUPLA jako termostat z kanałami dodatkowymi i ma własny lokalny
panel webowy. Wersja angielska tego pliku to [README.md](README.md).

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
  w `profiles/`. Funkcją da się sterować tylko wtedy, gdy jej znaczenie
  potwierdzono na prawdziwym urządzeniu.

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
| Wilgotność | wilgotność w pomieszczeniu, tak jak podaje ją urządzenie (tylko odczyt) |

Lokalny panel (`http://<host>:9040`) pokazuje kafelek każdego klimatyzatora,
pozwala nim sterować, dodawać i usuwać urządzenia, oglądać surowe dane i
uruchomić kreator capture, który pomaga opisać nowy model.

<!-- section: models -->
## Jakie klimatyzatory

Bramka powinna działać z klimatyzatorami, które da się dodać do aplikacji
Tuya (Smart Life) i które obsługują lokalny protokół Tuya, np. z tymi
modelami Rotenso: Roni, Elis, Teta, Luve, Fresh, Konsi i Kasai Pro Heat+.

Każdy model może wymagać osobnego profilu urządzenia, bo ta sama funkcja
może siedzieć w innym punkcie danych. Dziś działający profil ma tylko
**Fresh** (`AC-like-Fresh`); Teta ma szkic tylko do odczytu. Każdy inny
model startuje z profilem `diagnostic-only`; kreator capture w panelu pomaga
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
- **Eco** ma status `UNVERIFIED`: jego punkt danych nie jest jeszcze
  zrozumiany, więc bramka go nie oferuje.
- **I Feel** nie jest obsługiwany: działa tylko w pilocie.
- **Opóźnienie.** Zmiana zwykle dociera do klimatyzatora ok. 0,9 s po
  ostatnim stuknięciu. Gdy urządzenie było właśnie odczytywane, trwa to ok.
  1,15–1,4 s.
- Na razie tylko jedna rodzina klimatyzatorów ma działający profil. Inne
  startują z profilem `diagnostic-only` i najpierw potrzebują sesji capture.
- Obraz jest budowany tylko dla amd64 (x86_64).

<!-- section: disclaimer -->
## Zastrzeżenie

To nieoficjalny projekt hobbystyczny. Nie jest tworzony, popierany ani
wspierany przez SUPLĘ, Tuya ani żadnego producenta klimatyzatorów. Nazwy
marek pojawiają się tylko do opisu zgodności. Bramka zapisuje ustawienia do
Twojego klimatyzatora przez sieć lokalną. Używasz jej na własne ryzyko;
oprogramowanie jest bez żadnej gwarancji (zob. `LICENSE`). Nigdy nie
udostępniaj kluczy lokalnych, pliku `.env` ani kopii katalogu danych.

<!-- section: guides -->
## Instrukcje

Instrukcje dla użytkownika (krok po kroku):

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
