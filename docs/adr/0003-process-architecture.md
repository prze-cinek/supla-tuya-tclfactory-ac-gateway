# ADR 0003: Architektura procesów

- **Status:** zaakceptowany (opisuje rozwiązanie zbudowane w U1 i U4, spisane w U5)
- **Data:** 2026-12-11
- **Wymagania:** FR5.1, FR6.1, FR6.4, NFR3, NFR8, BR7.1, BR7.2
- **Źródła:** ADR 0002 (język integracji), `docs/research/licensing.md`
  („LIC”), `gateway/runtime.py`, `Dockerfile`, `docker-compose.yml`,
  (lokalny zapis AI-DLC, poza repozytorium) `aidlc/spaces/default/intents/261210-supla-tuya-gateway/inception/domain-design/decisions.md`
  (ADR-001, ADR-002)

Etykiety: `FACT`, `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

Uwaga o numeracji: opis projektu planował `0002-process-architecture.md`.
Numer 0002 dostała decyzja o języku (ADR 0002), więc ten ADR ma numer 0003.

## Kontekst

Bramka ma dwie części w dwóch językach: logikę w Pythonie (TinyTuya,
profile, stan, sekrety) i proces SUPLA w C++ na `supla-device` (ADR 0002).
Opis projektu wymaga jednego kontenera Docker uruchamianego przez Compose na
NAS autora, bez MQTT w normalnej pracy. Awaria jednej części nie może
zatrzymać drugiej (NFR8), a sekrety nie mogą przechodzić tam, gdzie nie są
potrzebne (NFR3).

Fakty:

- `supla-device` sam obsługuje sieć, TLS i ponowne łączenie z serwerem SUPLA
  i ma własną pętlę (`FACT`, ADR 0002, SDA 3.3).
- TinyTuya jest biblioteką Pythona z wywołaniami blokującymi; rdzeń U4
  wywołuje ją w osobnym wątku dla każdego urządzenia (`FACT`,
  `gateway/state/supervisor.py`).
- Binarka łącząca kod z biblioteką GPL podlega przy rozpowszechnianiu GPL;
  proces komunikujący się tylko przez socket może zostać na MIT
  (`HYPOTHESIS`, LIC 3.1–3.3, 5.4).

## Decyzja

Jeden kontener z dwoma procesami:

1. `tini` jest procesem PID 1 i uruchamia `gateway run` (proces rdzenia,
   Python).
2. Proces rdzenia uruchamia `supla-gateway` (proces SUPLA, C++) jako proces
   potomny (`SuplaSupervisor`): przekazuje jego wyjście przez redagowanie do
   własnego logu, podaje mu tylko dozwoloną listę zmiennych środowiskowych i
   uruchamia go ponownie z rosnącym odstępem, gdy się zakończy. Przy
   zatrzymaniu wysyła `SIGTERM`, a po czasie łaski `SIGKILL`; dotyczy to też
   procesu, który jeszcze startuje.
3. Procesy rozmawiają tylko przez Unix socket `/run/gateway/bridge.sock`
   (kontrakt C3, ADR 0004). Proces SUPLA nie zna sekretów Tuya, a proces
   rdzenia nie zna GUID ani AUTHKEY (poza listą redagowania).
4. CLI w tym samym kontenerze (`docker exec`) rozmawia z rdzeniem przez
   `/run/gateway/admin.sock` (C5). Lokalny panel (U7) korzysta z API rdzenia
   bezpośrednio.
5. Kontener działa jako UID 10001, sockety mają tryb 0600 w tmpfs
   `/run/gateway` z trybem 0700, dane są na wolumenie `/data`.

## Rozważone alternatywy

### A. Dwa procesy w jednym kontenerze, rdzeń nadzoruje proces SUPLA (wybrane)

- Plusy: jeden obraz i jeden wpis w Compose; awaria procesu SUPLA nie
  zatrzymuje rdzenia ani panelu; rozdzielenie licencji przez socket
  (`HYPOTHESIS`, LIC 5.4); stan zdrowia obu procesów w jednym healthchecku.
- Minusy: własny kod nadzorcy procesu (restart, sygnały, przekazywanie
  logów); oba procesy dzielą limity zasobów kontenera.

### B. Dwa kontenery (rdzeń i SUPLA) ze wspólnym wolumenem na socket

- Plusy: osobne restarty przez Docker; osobne obrazy.
- Minusy: dwa obrazy do budowania i przenoszenia na NAS; socket we wspólnym
  wolumenie wymaga zgodnych UID i trybów w obu kontenerach; kolejność startu
  i healthcheck trzeba uzgadniać w Compose; więcej pracy dla użytkownika
  bez korzyści przy jednym urządzeniu SUPLA. Odrzucone.

### C. Jeden proces (Python osadzony w C++ albo C++ jako moduł Pythona)

- Plusy: brak IPC i protokołu.
- Minusy: awaria biblioteki C++ zatrzymuje też logikę Tuya; kod Pythona w
  jednym procesie z kodem GPL utrudnia rozdzielenie licencji (`HYPOTHESIS`,
  LIC 5.4); dwie pętle zdarzeń (asyncio i `supla-device`) w jednym procesie.
  Odrzucone.

### D. Nadzorca procesów w kontenerze (np. s6 albo supervisord)

- Plusy: gotowe restarty i sygnały.
- Minusy: kolejna zależność w obrazie; rdzeń i tak musi wiedzieć, czy proces
  SUPLA działa (healthcheck, status), i przekazywać jego logi przez
  redagowanie. Odrzucone.

## Konsekwencje

- `gateway/runtime.py` zawiera nadzorcę procesu SUPLA z testami restartów,
  `SIGTERM` i `SIGKILL` (`tests/test_runtime.py`).
- Healthcheck (`gateway health`) zgłasza błąd, gdy proces SUPLA nie działa
  albo gdy po starcie przez ponad 30 s nie było sesji mostu.
- Kontrakt mostu jest jedyną granicą między procesami, więc musi być
  wersjonowany i testowany po obu stronach (ADR 0004).
- Zmiana na dwa kontenery w przyszłości wymaga tylko przeniesienia socketu
  do wspólnego wolumenu; protokół się nie zmienia.
- Przy aktualizacji obrazu oba procesy zmieniają się razem, więc obie strony
  mostu mówią zawsze tą samą wersją protokołu.
