# ADR 0004: Protokół IPC między rdzeniem a procesem SUPLA

- **Status:** zaakceptowany (jednostka U5, decyzje [Q2] i [Q3] z Functional Design)
- **Data:** 2026-12-11
- **Wymagania:** FR6.1–FR6.5, US7.4 (AC7.4.1–AC7.4.3), NFR3.22–NFR3.28,
  NFR4.7–NFR4.9, NFR5.9, NFR5.10
- **Źródła:** `contracts/bridge-v2.schema.json`, `docs/ipc-protocol.pl.md`,
  (lokalny zapis AI-DLC, poza repozytorium) `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u5-bridge-contract/functional-design/rules.md`
  (BR1, BR5), ADR 0003

Etykiety: `FACT`, `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

## Kontekst

Proces rdzenia i proces SUPLA działają w jednym kontenerze i rozmawiają
przez Unix socket (ADR 0003). Szkielet U1 wprowadził wersję 1 protokołu
(podzbiór C3), a U4 i U3 ją rozszerzyły. U5 dodaje kanały dodatkowe
(`extra_channels`, ADR 0007), więc wpis urządzenia zmienia kształt. Obie
strony są zawsze w tym samym obrazie i zmieniają się razem (ADR 0003).
Protokół musi być odporny na złe dane (każda strona może mieć błąd), nie
może przenosić sekretów i musi dać się sprawdzić po obu stronach tymi samymi
przypadkami.

## Decyzja

1. **Transport:** Unix domain socket `/run/gateway/bridge.sock` (0600),
   JSON Lines w UTF-8, najwyżej 64 KiB na linię, nieznane pola ignorowane.
2. **Tylko wersja 2.** `hello` bez 2 w `supported_versions` dostaje `error`
   `unsupported_version` i zamknięcie połączenia. Każda wiadomość po
   handshake ma `v: 2`; inna wartość dostaje `unsupported_version`, a
   połączenie trwa. Schemat `bridge-v1.schema.json` usunięty, atrapy testowe
   mówią wersją 2.
3. **Przed `hello` tylko `hello`.** Inna wiadomość dostaje `unknown_type`,
   brak `hello` przez `heartbeat_timeout_s` zamyka połączenie.
4. **Stała kolejność sprawdzania linii:** rozmiar (`message_too_large`),
   JSON (`malformed_json`), `type` (`unknown_type`), `v`
   (`unsupported_version`), schemat (`malformed_json`). Do rdzenia trafia
   tylko poprawna wiadomość; zła linia nie zrywa połączenia.
5. **Heartbeat** co 5 s, zerwane połączenie po 15 s; po każdym połączeniu
   `welcome` i pełny `snapshot`.
6. **Schemat JSON** `contracts/bridge-v2.schema.json` (draft 2020-12) jest
   źródłem prawdy; opis dla ludzi w `docs/ipc-protocol.md` (EN) i
   `docs/ipc-protocol.pl.md` (PL) z tymi samymi znacznikami sekcji,
   sprawdzanymi w kroku 1 `make check`.
7. **Wspólne przypadki kontraktowe** w `contracts/bridge-cases/*.jsonl`:
   runner pytest odtwarza je na `BridgeServer`, runner C++ (`u5_tests`) na
   `BridgeClient`. Każdy typ wiadomości ze schematu ma przypadek i sekcję w
   dokumencie.

## Rozważone alternatywy

### A. JSON Lines przez Unix socket, tylko wersja 2 (wybrane)

- Plusy: czytelne dla człowieka (łatwa diagnostyka); gotowe parsery po obu
  stronach (`json` w Pythonie, `nlohmann/json` w C++, już w obrazie);
  schemat JSON sprawdzalny w testach; jedna wersja to mniej kodu i mniej
  przypadków.
- Minusy: tekst jest większy niż format binarny, stąd limit 64 KiB i budżet
  rozmiaru `snapshot`; brak zgodności ze starszym procesem SUPLA (nie jest
  potrzebna, bo obie strony są w jednym obrazie).

### B. Wersja 2 z zachowaniem wersji 1 (negocjacja w `hello`)

- Plusy: starszy proces SUPLA działałby z nowym rdzeniem.
- Minusy: taka para nigdy nie występuje (jeden obraz); dwa kształty
  `DeviceEntry` do utrzymania i testowania po obu stronach. Odrzucone [Q2].

### C. Protocol Buffers albo gRPC

- Plusy: zwięzły format i generowany kod.
- Minusy: nowe zależności i generator w obu łańcuchach budowy; trudniejsza
  ręczna diagnostyka; korzyść z rozmiaru niepotrzebna przy kilku
  urządzeniach. Odrzucone.

### D. MQTT (lokalny broker)

- Plusy: znany wzorzec w automatyce domowej.
- Minusy: opis projektu nie pozwala wymagać MQTT w normalnej pracy; dodatkowy
  proces brokera i jego konfiguracja; trudniejsze odróżnienie sesji i
  potwierdzeń. Odrzucone.

## Konsekwencje

- Zmiana wiadomości wymaga zmiany schematu, dokumentów EN i PL oraz
  przypadków kontraktowych; `tools/check_doc_sections.py` i testy pilnują,
  żeby żadnego z tych miejsc nie pominąć.
- Proces SUPLA w C++ wysyła `supported_versions: [2]` (`kVersion = 2`) i
  ignoruje nieznane pola, więc `extra_channels` nie wymaga zmian w U5;
  tworzenie kanałów dodatkowych należy do U6.
- Wiadomości przychodzące są sprawdzane schematem w czasie pracy (walidator
  kompilowany raz na typ), wychodzące tylko w testach.
- Przypadki kontraktowe nie trafiają do obrazu (`.dockerignore`,
  `tools/check_image_files.py`).
- Następna niezgodna zmiana kształtu oznacza wersję 3 i znowu tylko jedną
  wersję po obu stronach.
