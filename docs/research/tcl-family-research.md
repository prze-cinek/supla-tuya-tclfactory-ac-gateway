# Rodziny klimatyzatorów Tuya autora (Fazy 2 i 4)

Ten dokument opisuje dwie rodziny klimatyzatorów, które autor ma w domu, i
profile, które bramka dla nich przygotowuje. Marki pojawiają się tylko w
opisie; identyfikatory profili ich nie zawierają (FR3.7). Etykiety: `FACT`
(ze źródłem), `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.
Dokument nie zawiera identyfikatorów urządzeń, kluczy, adresów IP, adresów
MAC ani danych konta (BR9.1).

Źródła:
- schematy DP z Tuya Cloud dla czterech urządzeń autora, z których bierzemy
  tylko numery DP, kody, typy i zakresy (pliki źródłowe zostają poza
  repozytorium);
- odczyt lokalny `status()` z 2026-12-11 (rodzina B);
- test wyłączenia z 2026-12-11: zapis DP 1 = `false` i potwierdzenie autora
  „tak wyłączył się”;
- odpowiedzi autora Q0–Q7 w rekordzie U3.

Szczegóły każdego DP są w `docs/research/dps-evidence-table.md`.

## 1. Urządzenia autora

| Urządzenie | Rodzina | Opis autora | Etykieta |
|---|---|---|---|
| #0, #1 | A | dwa klimatyzatory z trybem jako zestawem flag; model potwierdzi autor | FACT (schemat chmury); model UNVERIFIED |
| #2 | B | klimatyzator „Fresh”: Rotenso Fresh, odpowiednik TCL FreshIn 2.0 | FACT (odpowiedź Q0, test wyłączenia) |
| #3 | brak | urządzenie z baterią, nie klimatyzator | FACT (schemat chmury); pomijamy |

Wszystkie trzy klimatyzatory mają w chmurze kategorię `kt` (klimatyzator):
`FACT` (schemat chmury).

## 2. Rodzina B: tryb jako enum (profil `AC-like-Fresh`)

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| B.1 | Tryb pracy to jeden DP 4 `mode` typu enum z wartościami `cold`, `hot`, `wet`, `wind`, `auto`. | FACT | schemat chmury; odczyt 2026-12-11 (DP 4 = `hot`) |
| B.2 | Model bramki mapuje `cool`→`cold`, `heat`→`hot`, `dry`→`wet`, `fan`→`wind`, `auto`→`auto`. | HYPOTHESIS dla znaczeń poza `hot`; poziom dowodu DP to `device_schema` | nazwy kodów ze schematu; potwierdzi `capture` (P1) |
| B.3 | DP 1 `switch` (bool) włącza i wyłącza klimatyzator; `false` go wyłącza. | FACT | test wyłączenia 2026-12-11 (`device_confirmed_change`) |
| B.4 | DP 2 `temp_set` to temperatura zadana: zakres 160–880, `scale` 1, krok 5; odczyt 230 to 23,0 °C. | FACT | schemat chmury; odczyt 2026-12-11 |
| B.5 | DP 3 `temp_current` to temperatura w pomieszczeniu, `scale` 0; odczyt 24 to 24 °C. | FACT | schemat chmury; odczyt 2026-12-11 |
| B.6 | DP 18 `humidity_current` jest w schemacie i w odczycie (wartość 0). | FACT | schemat chmury; odczyt 2026-12-11 |
| B.7 | DP 136 `temp_set_f` (°F) jest w schemacie, ale nie pojawił się w odczycie. | FACT | schemat chmury; odczyt 2026-12-11 |
| B.8 | Lokalnie widać 30 DP, a schemat opisuje tylko 6 z nich. | FACT | odczyt 2026-12-11 |
| B.9 | DP 5 = `low` to prędkość wentylatora wymiennika. | HYPOTHESIS | odczyt 2026-12-11; potwierdzi `capture` |
| B.10 | DP 102, 105, 120 i 125 to inne funkcje (możliwe: wentylator świeżego powietrza, swing, tryby dodatkowe). | HYPOTHESIS | odczyt 2026-12-11 |
| B.11 | Znaczenie wszystkich DP spoza schematu. | UNVERIFIED | do kreatora `capture` (P1) |
| B.12 | Urządzenie ma osobną funkcję świeżego powietrza („fresh”) z własnym wentylatorem, niezależnym od wentylatora wymiennika. | FACT (opis autora, Q4); jej DP UNVERIFIED | odpowiedź Q4 |
| B.13 | Urządzenie odpowiada lokalnie na protokole 3.3. | FACT | odczyt 2026-12-11 |

Zakres DP 2 (160–880, czyli 16,0–88,0 przy `scale` 1) obejmuje też wartości
daleko powyżej zwykłych nastaw. Profil `AC-like-Fresh` zawęża go do
16–31 °C z krokiem 0,5 °C, jak zakres temperatury zadanej w schemacie
rodziny A. Górna granica 31 °C to decyzja ostrożności, a rzeczywisty zakres
nastaw na urządzeniu jest `REQUIRES_PHYSICAL_DEVICE`.

## 3. Rodzina A: tryb jako flagi (profil `AC-like-Teta`)

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| A.1 | Tryb pracy nie jest jednym DP, tylko zestawem flag bool: 7 `mode_auto`, 8 `mode_eco`, 9 `mode_dry`, 12 `heat`. | FACT | schemat chmury |
| A.2 | Chłodzenie to „wszystkie flagi trybu wyłączone”. | HYPOTHESIS | REQUIRES_PHYSICAL_DEVICE |
| A.3 | `mode_eco` (DP 8) jest funkcją dodatkową, a nie osobnym trybem; profil opisuje ją jako `features.eco` i nie bierze jej do kompletu trybu. | HYPOTHESIS | REQUIRES_PHYSICAL_DEVICE |
| A.4 | DP 1 `switch` (bool) włącza i wyłącza klimatyzator. | HYPOTHESIS | schemat chmury, bez odczytu lokalnego |
| A.5 | DP 2 `temp_set`: zakres 1600–3100, `scale` 2, krok 50 (16–31 °C, krok 0,5 °C). | FACT (schemat); działanie HYPOTHESIS | schemat chmury |
| A.6 | DP 3 `temp_current`: `scale` 2. | FACT (schemat); działanie HYPOTHESIS | schemat chmury |
| A.7 | DP 24 `temp_set_f` (°F, 61–88). | FACT (schemat) | schemat chmury |
| A.8 | DP 13 `light`, 16 `beep`, 26 `health`, 27 `cleaning`, 39 `fresh_air_valve` to funkcje dodatkowe typu bool. | FACT (schemat); działanie HYPOTHESIS | schemat chmury |
| A.9 | Schemat nie ma DP prędkości wentylatora ani swingu; mogą istnieć lokalnie poza schematem. | UNVERIFIED | schemat chmury; REQUIRES_PHYSICAL_DEVICE |
| A.10 | Wersja protokołu rodziny A. | UNVERIFIED | REQUIRES_PHYSICAL_DEVICE |

Rodzina A nie ma jeszcze odczytu lokalnego. Każdy DP ma więc poziom
`hypothesis` (decyzja Q5: DP tylko ze schematu, bez odczytu), a profil
`AC-like-Teta` nie ma żadnej funkcji zapisywalnej. Tryb jest opisany jako
szkic mapowania złożonego `composite` (decyzja Q1, BR8.1).

**Aktualizacja 2026-12-18 (sesja capture T1, Smart Life, protokół 3.5).**
Pierwszy odczyt lokalny obalił A.1 i A.2: tryb to enum DP 4 z cyframi
(auto `0`, cool `1`, dry `2`, fan `3`, heat `4`), a flagi 7, 9 nie zmieniły
się z trybem (DP 12 nie ma w odczycie). A.3 potwierdzone: DP 8 to eco
(DP 111 je kopiuje). A.4–A.7 potwierdzone odczytem. A.9: wentylator to DP 5
(cyfry `0`–`7`), wachlowanie to DP 31 (pion) i DP 34 (poziom), `"8"` wył.,
`"1"` wł.; tryb cichy to DP 126. A.10: protokół 3.5. DP 39 nie ma w odczycie.
Profil `AC-like-Teta` opisuje teraz te DP z poziomem `device_read`; szczegóły
w `docs/research/dps-evidence-table.md`.

## 4. Różnice między rodzinami

| Cecha | Rodzina A | Rodzina B |
|---|---|---|
| Tryb pracy | enum DP 4 (cyfry `0`–`4`; schemat mówił: flagi 7, 9, 12) | enum DP 4 |
| Temperatura zadana | DP 2, `scale` 2, 1600–3100, krok 50 | DP 2, `scale` 1, 160–880, krok 5 |
| Temperatura w pomieszczeniu | DP 3, `scale` 2 | DP 3, `scale` 0 |
| Temperatura w °F | DP 24 | DP 136 |
| Wilgotność | brak w schemacie | DP 18 |
| Świeże powietrze | DP 39 `fresh_air_valve` (schemat) | funkcja „fresh” (opis autora), DP UNVERIFIED |
| Odczyt lokalny | 45 DP na protokole 3.5 (T1) | 30 DP na protokole 3.3 |
| Profil bramki | `AC-like-Teta` | `AC-like-Fresh` |

## 5. Profile i poziomy dowodu

Poziomy dowodu są z BR6.2 i decyzji Q5:
- `device_confirmed_change` (poziom 3): zmiana potwierdzona na urządzeniu;
- `device_schema` (poziom 2): DP jest w schemacie tego urządzenia i był w
  odczycie lokalnym;
- `device_read` (poziom 1): DP był w odczycie, bez schematu i bez
  potwierdzenia funkcji;
- `hypothesis`: DP tylko w schemacie albo przypisanie do funkcji niepewne.

Funkcja może być zapisywalna tylko z poziomem 1–3 (reguła projektu).

| Profil | Zapisywalne | Tylko do odczytu | Hipotezy (bez zapisu) |
|---|---|---|---|
| `AC-like-Fresh` | `power` (DP 1), `target_temperature` (DP 2), `mode` (DP 4) | `current_temperature` (DP 3), `features.humidity_current` (DP 18) | `fan_speed` (DP 5) |
| `AC-like-Teta` (od T1) | `power`, `target_temperature`, `mode`, `fan_speed`, `swing`, `features.eco`, `features.quiet` (`device_read`) | `current_temperature`, `features.light`, `features.beep`, `features.health`, `features.cleaning` | brak |

Funkcje bez kandydata na DP (np. swing i świeże powietrze w rodzinie B) nie
są w profilu. Dopisze je `propose-profile` po sesji P1 kreatora `capture`.

## 6. Otwarte punkty

- `REQUIRES_PHYSICAL_DEVICE`: sesja P1 kreatora `capture` na Fresh (każda
  funkcja pilotem i w Smart Life), potem `propose-profile`.
- `REQUIRES_PHYSICAL_DEVICE`: sesja P2 na urządzeniu rodziny A: odczyt
  `inspect`, wersja protokołu, komplet flag trybu.
- `UNVERIFIED`: model rodziny A; robocza nazwa profilu to `AC-like-Teta`.
