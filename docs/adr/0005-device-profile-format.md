# ADR 0005: Format profilu urządzenia

- **Status:** zaakceptowany (opisuje rozwiązanie zbudowane w U1, U3 i U4, spisane w U5)
- **Data:** 2026-12-11
- **Wymagania:** FR3.1–FR3.5, BR3.1–BR3.7 (U4), BR8.1, BR8.3 (U3), BR2.4 (U5)
- **Źródła:** `contracts/device-profile.schema.json` (C2),
  `gateway/profiles/library.py`, `profiles/`,
  `docs/research/dps-evidence-table.md`

Etykiety: `FACT`, `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

## Kontekst

Klimatyzatory z fabryk jednego producenta, sprzedawane pod różnymi markami,
mają różne mapy punktów danych Tuya (DPS). Znaczenie wielu DP nie jest
opisane w żadnym źródle i da się je potwierdzić tylko na urządzeniu
(`REQUIRES_PHYSICAL_DEVICE`). Opis projektu wymaga oddzielenia transportu od
profilu: transport nie interpretuje DPS (FR2.2), a profil nie implementuje
protokołu. Zapis do urządzenia na podstawie zgadywania może zmienić
ustawienia, których nie znamy, więc musi być zablokowany bez dowodu.
Nowe modele mają dać się dodać bez zmiany kodu.

## Decyzja

1. **Profil to plik YAML** zgodny ze schematem C2
   (`contracts/device-profile.schema.json`, `schema_version: 1`), w
   `profiles/` w obrazie albo w `/data/profiles` na wolumenie.
2. **Klucz to funkcja modelu HVAC** (`power`, `mode`, `target_temperature`,
   `current_temperature`, `fan_speed`, `swing`, `features.<nazwa>`), a
   wartość opisuje DP: `dp` (albo `dps` dla `composite`), `type`
   (`boolean`, `integer`, `enum`, `string`, `composite`), `values`, `scale`
   (potęga dziesięciu), `minimum`, `maximum`, `step`, `writable`.
3. **Każda funkcja ma poziom pewności** `confidence` (od `unverified` do
   `device_read`) i `physical_confirmation`. Funkcja jest `writable` tylko
   przy poziomach 1–3: `device_read`, `device_schema`,
   `device_confirmed_change`. Inaczej `read_only`, a przy `dp: null`,
   `unsupported` albo `hidden: true` `hidden`. Pola `hidden` i `unit`
   (`W`, `Wh`, `kWh`) dodano addytywnie 2026-12-17: zapisują znany DP (np.
   licznik energii z trybu `capture --mode energy`) bez stanu, kanału SUPLA
   i kafelka panelu.
4. **Identyfikator profilu bez nazw marek** (np. `AC-like-Fresh`); marki
   mogą być tylko w opisach.
5. **Typ funkcji przechodzi dalej** w `Capabilities.type` (U5), bo od niego
   zależy rodzaj kanału dodatkowego (ADR 0007).
6. **Profil `diagnostic-only`** bez funkcji pozwala podłączyć urządzenie
   tylko do diagnostyki, bez kanałów SUPLA.
7. Profile powstają z wyników diagnostyki (`gateway capture`,
   `gateway propose-profile`) i są sprawdzane przez
   `gateway validate-profile` oraz `tools/check_research_docs.py`.

## Rozważone alternatywy

### A. Deklaratywny YAML z poziomami pewności (wybrane)

- Plusy: nowy model bez zmiany kodu; czytelne do przeglądu przez autora;
  schemat sprawdzany przy starcie i w CI; poziom pewności przy każdej
  funkcji blokuje zapis bez dowodu.
- Minusy: zachowania niedające się opisać deklaratywnie wymagają rozszerzenia
  schematu (tak powstał `composite` w U3).

### B. Profil jako kod Pythona (klasa na model)

- Plusy: dowolna logika mapowania.
- Minusy: każdy model to zmiana kodu i przegląd; trudniej sprawdzić, że
  profil nie zapisuje bez dowodu; miesza profil z protokołem, czego opis
  projektu zabrania. Odrzucone.

### C. Schemat funkcji z Tuya Cloud jako profil

- Plusy: gotowa lista DP dla urządzenia.
- Minusy: wymaga konta i chmury, a bramka ma działać lokalnie; schemat
  dotyczy jednego `device_id` i zawiera dane, których nie wolno trzymać w
  repozytorium; nie mówi, co DP naprawdę robi. Schemat zostaje tylko
  wejściem dla `propose-profile` na hoście autora. Odrzucone jako format.

### D. JSON zamiast YAML

- Plusy: brak parsera YAML.
- Minusy: brak komentarzy, w których profile opisują źródła i niepewności;
  YAML jest już w `gateway.yaml`. Odrzucone.

## Konsekwencje

- Biblioteka profili (`gateway/profiles/library.py`) liczy `Capabilities`
  z `access` i `type`; rdzeń, most i CLI korzystają tylko z nich.
- Profil o identyfikatorze w dwóch plikach albo z nazwą marki jest odrzucany.
- Funkcje bez dowodu są widoczne, ale tylko do odczytu; komenda dla nich
  dostaje `rejected_unconfirmed_function`.
- Zmiana profilu (np. po sesjach P1 i P2 autora) nie zmienia numerów
  kanałów: kanały dodatkowe zależą od przydziału w `channels.json`
  (ADR 0007), a `access` może się zmienić bez zmiany kanału.
- Profile `AC-like-Fresh` i `AC-like-Teta` mają dziś tylko część funkcji
  potwierdzoną; reszta jest `UNVERIFIED` do sesji P1 i P2.
