# ADR 0006: Synchronizacja stanu

- **Status:** zaakceptowany (opisuje rozwiązanie zbudowane w U4, spisane w U5)
- **Data:** 2026-12-11
- **Wymagania:** FR4.1–FR4.8, FR6.2, NFR1, NFR8, BR4 (U4)
- **Źródła:** `gateway/state/statesync.py`, `gateway/state/supervisor.py`,
  `gateway/state/batches.py`, `gateway/state/watchdog.py`,
  (lokalny zapis AI-DLC, poza repozytorium) `aidlc/spaces/default/intents/261210-supla-tuya-gateway/inception/domain-design/decisions.md`
  (ADR-005), `docs/ipc-protocol.pl.md`

Etykiety: `FACT`, `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

Uwaga o numeracji: `decisions.md` z Domain Design zapowiadał, że ADR 0006
ustali wielkość zakresu kanałów. Tę wartość (16) ustalił już ADR 0001 pkt 4,
więc 0006 opisuje synchronizację stanu, jak w planie U5 (BR5.3).

## Kontekst

Stan klimatyzatora zmienia się z trzech stron: z SUPLI (komenda), z pilota
i z aplikacji w telefonie. Urządzenie Tuya nie zawsze odpowiada od razu, może
zgubić polecenie albo zmienić kilka DP naraz, a połączenie lokalne bywa
zrywane (`UNVERIFIED` dla rodzin z tego projektu). SUPLA i panel nie mogą
pokazywać wartości, której urządzenie nie przyjęło (FR4.2), a zmiana z
pilota nie może wrócić do urządzenia jako komenda (FR4.5). Jedno zawieszone
urządzenie nie może blokować innych (NFR1).

## Decyzja

1. **Stan potwierdzony jest jedyną prawdą.** StateSync trzyma dla każdego
   urządzenia stan potwierdzony odczytem albo raportem urządzenia; tylko on
   trafia do SUPLI (`state_update`), panelu i statusu.
2. **Komendy w paczkach.** Przyjęta komenda trafia do zbieranej paczki
   urządzenia; paczka zamyka się po 300 ms ciszy, najpóźniej 1 s po pierwszej
   komendzie, a jej pola są zapisywane jednym wywołaniem. Po zapisie
   nadzorca robi odczyt potwierdzający.
3. **Wynik komendy wynika z potwierdzenia:** `confirmed`, `superseded` (inna
   wartość potwierdzona w trakcie, wygrywa stan urządzenia), `timeout` po
   `command_confirm_s` (domyślnie 10 s), `duplicate` dla znanego
   `command_id`, statusy odrzucenia (`rejected_unconfirmed_function`,
   `invalid`, `device_offline`).
4. **Jeden nadzorca na urządzenie:** własny wątek dla wywołań transportu,
   kolejka z priorytetami (zapis paczki, odczyt potwierdzający, polecenie
   administracyjne, odczyt okresowy), odstęp `min_interval_ms` między
   wywołaniami, odczyt pełnego stanu co `poll_interval_s` i strażnik
   zawieszeń, który zastępuje zawieszonego nadzorcę.
5. **Zdarzenia zamiast wywołań.** StateSync publikuje zdarzenia
   (`Snapshot`, `StateUpdate`, `DeviceAdded`, `DeviceRemoved`, połączenie);
   most, panel i status je subskrybują. Każdy subskrybent ma ograniczoną
   kolejkę (1000); przepełnienie odłącza go, a most wysyła wtedy nowy
   `snapshot`.
6. **Brak pętli:** zmiany z raportów i odczytów nigdy nie stają się
   komendami; `StateUpdate` powstaje tylko, gdy stan potwierdzony różni się
   od ostatnio opublikowanego (po ponownym połączeniu zawsze).

## Rozważone alternatywy

### A. Stan potwierdzony, paczki i zdarzenia (wybrane)

- Plusy: SUPLA i panel nigdy nie pokazują wartości, której urządzenie nie
  przyjęło; kilka szybkich zmian z SUPLI to jeden zapis; brak cykli
  zależności (ADR-005 z Domain Design); izolacja urządzeń.
- Minusy: opóźnienie widoczne w SUPLI (paczka, odczyt potwierdzający); więcej
  kodu (paczki, liczniki czasu, strażnik); wolny subskrybent musi umieć
  przyjąć nowy `snapshot`.

### B. Stan optymistyczny (od razu wartość zażądana)

- Plusy: natychmiastowa reakcja w SUPLI.
- Minusy: przy zgubionym poleceniu albo odmowie urządzenia SUPLA pokazuje
  nieprawdę, a cofnięcie wartości wygląda jak zmiana z zewnątrz; sprzeczne z
  FR4.2. Odrzucone.

### C. Każda komenda zapisywana osobno, od razu

- Plusy: prostszy kod.
- Minusy: SUPLA wysyła kilka zmian naraz (tryb, temperatura), a kolejne
  zapisy jednego urządzenia mogą się nadpisywać albo przekroczyć tempo, które
  urządzenie przyjmuje (`UNVERIFIED`); trudniej ustalić wynik każdej
  komendy. Odrzucone.

### D. Bezpośrednie wywołania klientów ze StateSync

- Plusy: mniej warstw.
- Minusy: cykle zależności (StateSync zna most i panel), awaria albo wolny
  klient blokuje StateSync. Odrzucone (ADR-005 z Domain Design).

## Konsekwencje

- Kontrakt C3 przenosi tylko stan potwierdzony, a `command_result` zawsze
  przychodzi najpóźniej po `command_confirm_s` (plus margines w bramce).
- Komendy w toku przy zerwaniu mostu dokańcza rdzeń; nowy `snapshot` pokazuje
  stan potwierdzony, a proces SUPLA traktuje komendę bez wyniku jako
  `timeout`.
- Uzupełnienie po audycie z 2026-12-17: zapis paczki, której wszystkie
  komendy mają już status końcowy (`timeout`, `device_offline`, zatrzymanie),
  jest usuwany z kolejki nadzorcy, zanim trafi do urządzenia (B2). Proces
  SUPLA po wyniku komendy nie nadpisuje kanału, który użytkownik w tym
  czasie znowu zmienił; ta zmiana idzie jako następna komenda (B1).
- Testy rdzenia używają wstrzykiwanego zegara (`FakeClock`), więc liczniki
  czasu da się sprawdzić bez czekania.
- Zachowanie prawdziwych urządzeń przy szybkich zmianach i przy zerwanym
  połączeniu jest `REQUIRES_PHYSICAL_DEVICE` (sesje P1 i P2 autora).
