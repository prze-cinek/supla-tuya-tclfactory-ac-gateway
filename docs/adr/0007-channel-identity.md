# ADR 0007: Tożsamość kanałów dodatkowych

- **Status:** zaakceptowany (jednostka U5, decyzja [Q1] z Functional Design)
- **Data:** 2026-12-11
- **Wymagania:** FR5.3, US2.5 (AC2.5.3), US7.4 (AC7.4.1), NFR8.15–NFR8.17,
  NFR3.26
- **Źródła:** ADR 0001 (pkt 2 i 4; `FACT` SDA 5.3),
  (lokalny zapis AI-DLC, poza repozytorium) `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u5-bridge-contract/functional-design/rules.md`
  (BR2), `gateway/registry/channels.py`, `docs/ipc-protocol.pl.md`

Etykiety: `FACT`, `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

## Kontekst

ADR 0001 dał każdemu urządzeniu stały zakres kanałów (domyślnie 16): kanał
HVAC na przesunięciu 0, termometr na 1, dalej kanały dodatkowe „w stałej
kolejności”. Funkcje dodatkowe (prędkość wentylatora, swing, świeże
powietrze, wilgotność i kolejne) pojawiają się w profilu stopniowo, po
sesjach diagnostycznych autora, i mogą zmienić dostęp albo zniknąć.

Fakty i ograniczenia:

- SUPLA Server przyjmuje dodanie kanałów, a usunięcie, zmiana typu albo
  przenumerowanie kanału daje konflikt kanałów (`FACT`, SDA 5.3 w ADR 0001).
- Kolejność funkcji w pliku profilu nie jest stała: autor może przestawić
  wpisy albo dodać funkcję w środku.
- U5 nie tworzy kanałów w procesie SUPLA; robi to U6 na podstawie listy z
  mostu.

## Decyzja

1. **Przydział liczy rdzeń** (`DeviceRegistry.assign_extra_channels`) po
   rozwiązaniu profilu urządzenia, przy starcie i przy dodaniu urządzenia.
   Most tylko przepisuje wynik do `DeviceEntry.extra_channels`.
2. **Stałe przesunięcia:** 0 kanał HVAC, 1 termometr, 2 `fan_speed`,
   3 `swing`. 2 i 3 są zarezerwowane zawsze, także gdy profil nie ma tych
   funkcji. Funkcje `features.*` dostają najmniejsze przesunięcie od 4, które
   nigdy nie było użyte w tym przydziale i jest mniejsze od `range_size`;
   nowe funkcje z jednego przeliczenia idą w kolejności alfabetycznej.
3. **Rodzaj zależy tylko od typu funkcji** z profilu, nigdy od dostępu:
   `boolean` → `switch`, `enum` i `composite` → `level`, `integer` →
   `measurement`, `string` → bez kanału.
4. **Kanał nigdy nie zmienia numeru ani rodzaju i nigdy nie znika.**
   Funkcja, która zniknęła z profilu albo stała się `hidden`, zostaje z
   `active: false`. Wraca do `active: true` z tym samym rodzajem. Funkcja,
   która wraca z innym typem, zostawia stary wpis nieaktywny, nie dostaje
   nowego kanału, a rdzeń raz na start zapisuje ostrzeżenie
   `extra_channel_kind_conflict`. Odzyskać ją można tylko przez zwolnienie
   zakresu urządzenia.
5. **Zapis w `channels.json` w formacie 3:** przydział urządzenia ma mapę
   `extra_channels` (`funkcja -> {offset, kind}`), zapisywaną atomowo tylko
   przy zmianie. Błąd zapisu daje `extra_channel_store_failed`, urządzenie
   działa z kanałami już zapisanymi, a rdzeń próbuje ponownie przy następnym
   przeliczeniu. Brak wolnego przesunięcia daje `extra_channel_range_full`.
6. **Migracja:** plik w formacie 1 albo 2 jest migrowany raz przy starcie,
   w pamięci i jednym atomowym zapisem, po kopii oryginału
   `channels.json.v1.bak` albo `channels.json.v2.bak` (0600; istniejąca kopia
   nie jest nadpisywana, nowa dostaje przyrostek z czasem). Nieznany format
   kończy się błędem bez nadpisania pliku.

## Rozważone alternatywy

### A. Trwały przydział w `channels.json`, przesunięcia od 4 alfabetycznie, bez usuwania (wybrane)

- Plusy: numer i rodzaj kanału są stałe niezależnie od kolejności w profilu
  i od kolejnych sesji diagnostycznych; brak konfliktów kanałów w SUPLA
  Cloud; zasada w jednym miejscu, testowana w Pythonie (także testem
  property-based).
- Minusy: kanały funkcji, które zniknęły, zajmują numery na zawsze; zmiana typu
  funkcji wymaga zwolnienia zakresu urządzenia; nowy format pliku i
  migracja, a starsze obrazy nie czytają formatu 3.

### B. Przesunięcie z pozycji funkcji w profilu (bez zapisu)

- Plusy: nic nie trzeba zapisywać.
- Minusy: dodanie funkcji w środku albo przestawienie wpisów w profilu
  zmienia numery kanałów i daje konflikt kanałów w SUPLA Cloud. Odrzucone.

### C. Stała tabela przesunięć dla wszystkich znanych funkcji

- Plusy: ten sam numer funkcji na każdym urządzeniu, bez zapisu.
- Minusy: lista funkcji nie jest znana z góry (rośnie po sesjach P1 i P2);
  przy zakresie 16 tabela szybko by się skończyła, a każda nowa funkcja
  wymagałaby zmiany kodu. Odrzucone.

### D. Przydział w procesie SUPLA (C++)

- Plusy: bliżej `supla-device`.
- Minusy: stabilności nie da się sprawdzić testami Pythona, panel nie
  widziałby przydziału, a zasada stabilności byłaby w dwóch miejscach
  (zakresy w rdzeniu, kanały w C++). Odrzucone, jak przydział zakresów w
  ADR-003 z Domain Design.

## Konsekwencje

- Kontrakt C3 v2 ma pole `extra_channels` w `DeviceEntry` (ADR 0004); numer
  kanału SUPLA to `channel_range.first + offset`.
- `Capabilities` ma opcjonalne pole `type` (ADR 0005).
- Powrót do obrazu sprzed U5 wymaga przywrócenia kopii `.v2.bak` (albo
  `.v1.bak` dla obrazu U1); przydziały kanałów dodatkowych zrobione po
  aktualizacji przepadają. Instrukcja bez `make`:
  `docs/next-steps/nas-deployment.md`, punkt 11.
- U6 tworzy kanały z listy i nigdy ich nie usuwa; kanał z `active: false`
  pokazuje jako niedostępny. Wybór natywnego kanału HVAC albo kanału
  dodatkowego dla `fan_speed` i `swing` należy do U6; nieużyte przesunięcie
  zostaje zarezerwowane.
- Przy zakresie 16 zostaje 12 przesunięć dla `features.*` (4–15). Profil z
  większą liczbą funkcji dostaje `extra_channel_range_full` dla nadmiaru.
