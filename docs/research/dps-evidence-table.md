# Tabela dowodów DP (Fazy 2 i 4)

Jeden wiersz to jeden `EvidenceRow` (encja U3): rodzina, DP, kod ze schematu
chmury, typ, zakres, wartość z odczytu, znaczenie i poziom dowodu. Tabela
nie zawiera identyfikatorów urządzeń, kluczy, adresów IP ani MAC (BR9.1).
Opis rodzin jest w `docs/research/tcl-family-research.md`.

Źródła:
- `schemat`: schemat DP z Tuya Cloud dla urządzeń autora (tylko numery,
  kody, typy i zakresy);
- `odczyt`: odczyt lokalny `status()` z 2026-12-11 na protokole 3.3
  (rodzina B, klimatyzator „Fresh”);
- `test`: zapis DP 1 = `false` z 2026-12-11, potwierdzony przez autora
  („tak wyłączył się”).

Poziomy dowodu (BR6.2, decyzja Q5):
- `device_confirmed_change`: zmiana potwierdzona na urządzeniu (poziom 3);
- `device_schema`: DP w schemacie tego urządzenia i w odczycie (poziom 2);
- `device_read`: DP w odczycie lokalnym (poziom 1); znaczenie jest
  `UNVERIFIED`, dopóki nie zobaczy go sesja `capture` (wtedy kolumna
  „Znaczenie” podaje wynik sesji, np. „sesja P1: …”, a profil może zrobić
  funkcję zapisywalną);
- `hypothesis`: DP tylko w schemacie albo przypisanie niepewne.

Typ i zakres bez schematu są wywnioskowane z jednej wartości odczytu
(`inferred`). Znaczenie DP spoza schematu jest `UNVERIFIED` do kreatora
`capture`; wpis w kolumnie „Znaczenie” z dopiskiem `HYPOTHESIS` to tylko
przypuszczenie.

## Rodzina B (profil `AC-like-Fresh`)

| Rodzina | DP | Kod ze schematu | Typ | Zakres | Wartość z odczytu | Znaczenie | Poziom dowodu |
|---|---|---|---|---|---|---|---|
| B | 1 | `switch` | bool | — | `true` | zasilanie; `false` wyłącza (test) | `device_confirmed_change` |
| B | 2 | `temp_set` | int, °C | 160–880, `scale` 1, krok 5 | `230` | temperatura zadana, 23,0 °C; sesja P1: wartość = °C × 10 z pilota i Smart Life | `device_confirmed_change` (zapis bramki 2026-12-19) |
| B | 3 | `temp_current` | int, °C | `scale` 0 | `24` | temperatura w pomieszczeniu, 24 °C | `device_schema` |
| B | 4 | `mode` | enum | `cold`, `hot`, `wet`, `wind`, `auto` | `"hot"` | tryb pracy; sesja P1: `cold` = chłodzenie, `hot` = grzanie, `wet` = osuszanie, `wind` = wentylator, `auto` (pilot i Smart Life) | `device_confirmed_change` (zapis bramki 2026-12-19) |
| B | 5 | — | string (inferred) | — | `"low"` | prędkość wentylatora; sesja P1: `mute`, `low`, `mid_low`, `mid`, `mid_high`, `high`, `strong`, `auto` (pilot i Smart Life) | `device_confirmed_change` (zapis bramki 2026-12-19) |
| B | 18 | `humidity_current` | int | — | `0` | wilgotność w pomieszczeniu | `device_schema` |
| B | 20 | — | int (inferred) | — | `0` | UNVERIFIED | `device_read` |
| B | 101 | — | int (inferred) | — | `0` | UNVERIFIED | `device_read` |
| B | 102 | — | string (inferred) | — | `"low"` | wentylator świeżego powietrza; sesja P1: `off`, `low`, `mid`, `strong`, `auto` z pilota; `off` przy wyłączonym klimatyzatorze | `device_confirmed_change` (zapis bramki 2026-12-19) |
| B | 103 | — | bool (inferred) | — | `false` | UNVERIFIED | `device_read` |
| B | 105 | — | string (inferred) | — | `"off"` | tryb snu; sesja capture 2026-12-20 (Smart Life): `"normal"` = włączony, `"off"` = wyłączony | `device_read` |
| B | 110 | — | int (inferred) | — | `21107327` | HYPOTHESIS (tuya-local): `markbit`, mapa bitowa funkcji urządzenia; bit 11 „statystyka mocy” = 0 w tym urządzeniu | `device_read` |
| B | 113 | — | string (inferred) | — | `"0"` | swing poziomy; sesja P1 i sprawdzenie autora: `"1"` = włączony, `"0"` = wyłączony | `device_confirmed_change` (zapis bramki 2026-12-19) |
| B | 114 | — | string (inferred) | — | `"0"` | swing pionowy; sesja P1 i sprawdzenie autora: `"1"` = włączony, `"0"` = wyłączony | `device_confirmed_change` (zapis bramki 2026-12-19) |
| B | 116 | — | int (inferred) | — | `5316` | FACT (sesja energii 2026-12-17): zmienia się co 2 minuty, spada i rośnie, śledzi obciążenie (73 wyłączony, 33048 grzanie); to nie licznik narastający. HYPOTHESIS: moc w 0,1 W, być może średnia z poprzednich 2 minut | `device_read` |
| B | 119 | — | string (inferred) | — | `"0"` | UNVERIFIED | `device_read` |
| B | 120 | — | string (inferred) | — | `"off"` | inna funkcja (HYPOTHESIS) | `device_read` |
| B | 123 | — | string (inferred) | — | `"0089"` | maska bitów opcji (w profilu jako `mask`): `0x0001` eco (sesje P1 i 2026-12-20), `0x0008` podświetlenie, `0x0010` sygnał dźwiękowy (`quiet_command`), `0x0020` sterylizacja UV, `0x8000` łagodny nawiew (sesja 2026-12-21); pozostałe bity z tuya-local | `device_read` |
| B | 125 | — | string (inferred) | — | `"great"` | inna funkcja, np. jakość powietrza (HYPOTHESIS) | `device_read` |
| B | 126 | — | string (inferred) | — | `"0"` | położenie żaluzji góra–dół (`1`–`5`) | `device_confirmed_change` (zapis bramki 2026-12-23) |
| B | 127 | — | string (inferred) | — | `"0"` | położenie żaluzji lewo–prawo (`1`–`5`) | `device_confirmed_change` (zapis bramki 2026-12-23) |
| B | 128 | — | string (inferred) | — | `"0"` | UNVERIFIED | `device_read` |
| B | 129 | — | string (inferred) | — | `"1"` | HYPOTHESIS (tuya-local): limit kWh 1–5 | `device_read` |
| B | 130 | — | int (inferred) | — | `26` | HYPOTHESIS (tuya-local): nastawa trybu oszczędzania energii, 26–31 °C | `device_read` |
| B | 131 | — | bool (inferred) | — | `false` | UNVERIFIED | `device_read` |
| B | 132 | — | bool (inferred) | — | `false` | UNVERIFIED | `device_read` |
| B | 133 | — | string (inferred) | — | `"0"` | wspólny stan swingu (0/1/2), zmienia się z DP 113 i 114; bramka go nie zapisuje | `device_read` |
| B | 134 | — | string z JSON (inferred) | — | obiekt z polami `t`, `s` (`false`), `clr` (`false`) | HYPOTHESIS (tuya-local): `work_time`, JSON `{t, s, clr}` (czas pracy) | `device_read` |
| B | 135 | — | int (inferred) | — | `1` | HYPOTHESIS (tuya-local): `run_time`, licznik × 2 min (zwykle 1) | `device_read` |
| B | 136 | `temp_set_f` | int, °F | — | brak w odczycie | temperatura zadana w °F | `hypothesis` |

- `FACT` (odczyt): 30 DP w odczycie; schemat opisuje 6 DP (1, 2, 3, 4, 18,
  136), z których 5 było w odczycie.
- `FACT` (odczyt i schemat): DP 2 = 230 przy `scale` 1 to 23,0 °C, DP 3 =
  24 przy `scale` 0 to 24 °C.
- Znaczenie DP 4 = `hot` jako grzania jest `HYPOTHESIS` z nazwy kodu; poziom
  dowodu DP (`device_schema`) wynika z obecności w schemacie i w odczycie.
- Przed sesją P1 profil miał `fan_speed` z jedną znaną wartością `low` i
  poziomem `hypothesis`. Po sesji P1 (niżej) profil ma osiem wartości DP 5,
  poziom `device_read` i zapis włączony.

### Świeże powietrze przy wyłączonym klimatyzatorze (2026-12-23)

- `FACT` (log bramki, opis autora): zapis DP 102 = `mid` przy DP 1 = `false`
  uruchomił urządzenie, DP 1 został `false`, a wyświetlacz pokazał E0.
  Znaczenie E0 i związek z zapisem: `UNVERIFIED`.

### Sesja capture P1 (2026-12-13)

- `FACT` (sesja P1, pilot i Smart Life): DP 1, 2, 4, 5 i 102 zmieniają się
  zgodnie z opisem w tabeli; profil `AC-like-Fresh` ma je jako zapisywalne
  z poziomem `device_read` (DP 1: `device_confirmed_change`).
- `FACT` (sesja P1): Fresh nie ma osobnego włącznika. DP 102 = `off` to Fresh
  wyłączony, każda inna wartość to Fresh włączony z tą prędkością (Smart Life
  „fresh off” ustawił `off`, pilot `auto` włączył go ponownie).
- `FACT`: DP 116 i DP 134 zmieniają się same (DP 116 co 2 minuty, DP 134
  co około 3 s); DP 3 zmienia się z temperaturą w pomieszczeniu, a DP 135
  razem z zasilaniem.
- `FACT` (sesja P1 i sprawdzenie autora): swing poziomy to DP 113, swing
  pionowy to DP 114 (`"0"`/`"1"`); DP 133 to wspólny stan (0/1/2), którego
  bramka nie zapisuje. Turbo to prędkość wentylatora `strong`, a quiet to
  `mute` (DP 5).
- `FACT` (sesje P1 i 2026-12-20): eco to bit `0x0001` w DP 123. P1: DP 123
  zmienił się z `"0088"` na `"0089"` przy włączeniu eco i tak samo przy
  quiet, który według autora wyłączył eco. Sesja z 2026-12-20 (Smart Life):
  eco włączone razem z klimatyzatorem dało DP 123 `"0088"` → `"0089"` (oraz
  DP 1 i DP 135 od zasilania); wyłączenie przyszło sekundę po oknie kroku,
  bo następny krok zaczął się z DP 123 = `"0088"`. Profil opisuje go od
  2026-12-20 maską (`mask: "0001"`): eco jest przełącznikiem w panelu
  (`local_only`, `device_read`, zapis bramki jeszcze niesprawdzony).
- `FACT` (sesja 2026-12-20, Smart Life): tryb snu to DP 105. Włączenie
  (standardowy) ustawiło `"off"` → `"normal"`, wyłączenie z powrotem
  `"off"`, bez innych DP poza tymi, które zmieniają się same (116, 134,
  135). Profil ma go jako `features.sleep` z `local_only` (kafel w panelu,
  bez kanału SUPLA), `device_read`, bez zapisu bramki.
- I Feel działa tylko w pilocie (pilot wysyła swoje nastawy); lokalnie nie ma
  flagi, więc bramka go nie obsługuje.
- Uwaga techniczna: na protokole 3.3 odczyt stanu bywa częściowy (np. tylko
  DP 134); kreator `capture` scala odczyty z ostatnimi znanymi wartościami.
- Stan na 2026-12-19: zapis z bramki sprawdzono na urządzeniu dla DP 1
  (test z 2026-12-11) oraz DP 2, 4, 5, 102, 113 i 114 (sprawdzenie autora
  z 2026-12-19): bramka zapisała wartość i klimatyzator się zmienił, więc
  wszystkie mają `device_confirmed_change`. DP 18
  (wilgotność) w każdym odczycie miał 0. Tabela „Sprawdzone na prawdziwym
  urządzeniu” w README pokazuje to samo i test
  (`tests/test_profiles.py`) pilnuje jej zgodności z profilem.

### Publiczny model danych tej rodziny (tuya-local, 2026-12-17)

Projekt tuya-local (Home Assistant, <https://github.com/make-all/tuya-local>)
opisuje ten sam schemat DP w pliku
`custom_components/tuya_local/devices/fisher_summer_air_conditioner.yaml`
(na liście modeli jest Rotenso Teta), a zgłoszenie #3537 zawiera oficjalny
model danych producenta. Zgłoszenia #5845, #2887 i #5916 pokazują wartości z
innych urządzeń. To nie są pomiary na urządzeniu autora: wszystkie znaczenia
poniżej to `HYPOTHESIS`, dopóki nie potwierdzi ich sesja `capture`.

- `HYPOTHESIS`: DP 116 `totalP` = część dziesiętna licznika energii, tylko
  odczyt, bez jednostki; DP 115 `totalN` = część całkowita. DP 115 nie ma w
  odczycie tego urządzenia. W innych zgłoszeniach DP 116 miał wartości od 5
  do 23328.
- `HYPOTHESIS`: DP 110 `markbit` = mapa bitowa funkcji; bit 11 („statystyka
  mocy”) ma 0 w tym urządzeniu (`21107327`) i we wszystkich opublikowanych
  urządzeniach. Producent może więc nie raportować energii w tej rodzinie.
- `FACT` (tuya-local): w modelu nie ma DP chwilowej mocy; standardowe kody
  kategorii `kt` nie mają energii.
- `HYPOTHESIS`: DP 129 = limit kWh 1–5, DP 130 = nastawa oszczędzania
  26–31 °C, DP 134 = `work_time` (JSON `{t, s, clr}`), DP 135 = `run_time`
  (× 2 min), DP 20 = błąd, DP 101 = PM2.5, DP 103 = filtr świeżego powietrza,
  DP 105 = sen, DP 123 = flagi opcji, DP 125 = jakość powietrza, DP 131 =
  brudny filtr, DP 132 = nawiew ciepły/zimny.
- `FACT` (tuya-local #5916): nowszy model (Roni R35X) ma kWh w DP 127
  (`scale` 2), więc numery DP energii nie przenoszą się między modelami.
- Sesja energii z 2026-12-17 obala dla tego urządzenia hipotezę o liczniku
  (zob. niżej).
- Jak to sprawdzić: `gateway capture --mode energy` z gniazdkiem z pomiarem
  (zob. `docs/user/device-discovery-and-capture.pl.md`). DP, który rośnie
  tylko pod obciążeniem, trafia do profilu jako funkcja ukryta
  `features.energy_total` (`hidden: true`, `unit: kWh`); skala wynika z
  odczytów gniazdka.

### Drugie porównanie z tuya-local (2026-12-18)

Porównanie profilu z 1820 opisami urządzeń tuya-local (numery DP, typy i
wartości). Najbliżej są `royalclima_fresh_climate.yaml` i
`rotenso_ronix_heatpump.yaml`: te same wartości DP 4, 5 i 102, temperatura
× 10, DP 113/114 jako wachlowanie, a zestaw DP z odczytu (1–5, 18, 20,
101–105, 110, 113, 114, 116, 119, 120, 123, 125–133, 135) prawie się
pokrywa. Opisy tuya-local dzielą identyfikatory produktu Tuya z kilkoma
markami, więc to wygląda na tę samą elektronikę. To nie są pomiary na
urządzeniu autora: wszystko poniżej to `HYPOTHESIS`.

- `HYPOTHESIS`: DP 123 to maska bitów opcji (szesnastkowo): `0x0001` eco,
  `0x0004` czyszczenie parownika, `0x0008` wyświetlacz, `0x0010` dźwięk,
  `0x0020` UV, `0x0080` automatyczna jasność, `0x0100` ochrona przed
  pleśnią, `0x1000` ochrona przed zamarzaniem, `0x8000` łagodny nawiew.
  Zgadza się z sesją P1: eco zmieniało DP 123 z `"0088"` na `"0089"`
  (bit `0x0001`), a `0x0088` = wyświetlacz i automatyczna jasność. Od
  wydania 0.1.18 profil opisuje bit polem `mask` (zob. niżej).
- `HYPOTHESIS`: DP 20 to kod błędu (pole bitowe, 0 = brak błędu); DP 131
  brudny filtr, DP 103 brudny filtr świeżego powietrza; DP 105 tryb snu
  (`off`, `normal`, `old`, `child`; sesja z 2026-12-20 potwierdziła `off` i
  `normal`, zob. wyżej). Profil ma DP 20, 131 i 103 jako funkcje ukryte
  (`hidden: true`, `hypothesis`): bez kafla i kanału SUPLA, ale z nazwą w
  tabeli surowych DP (S5).
- `FACT` (próba autora 2026-12-23): DP 126 i 127 to położenie żaluzji pionowej i poziomej
  (`0` brak, `1`–`5`); DP 113 i 114 przyjmują też `2`–`4` (góra/dół,
  lewo/środek/prawo), nie tylko `0`/`1`. Mapa funkcji DP 110 = 21107327 ma
  ustawione bity 4 i 5, czyli oba położenia są w tym modelu. Decyzja autora
  (2026-12-22): położenia są w panelu do ustawiania (`local_only`, bez
  kanału SUPLA); żaluzje ustawiają się tak, jak pokazuje rysunek w panelu.
- `UNVERIFIED`: tuya-local nazywa DP 113 wachlowaniem pionowym, a DP 114
  poziomym, odwrotnie niż sprawdzenie autora. Nazwy położeń DP 126 i 127
  są właściwe (próba 2026-12-23).
- `HYPOTHESIS` (sprzeczna z sesją energii): tuya-local opisuje DP 116 jako
  moc w W ze współczynnikiem 30; sesja energii wskazuje raczej 0,1 W.
  Rozstrzygnie druga sesja energii z odczytami gniazdka.
- Jak to sprawdzić: kreator `capture` (discover) z krokami eco, light, beep,
  cleaning, gentle_wind i sleep pokaże, który bit DP 123 i który DP zmienia
  się z każdą funkcją.

### Royal Clima Fresh z tuya-local (2026-12-20)

Plik `royalclima_fresh_climate.yaml` z tuya-local (Royal Clima Fresh Full
DC EU Inverter, ten sam zestaw DP co rodzina B) opisuje DP 123 jako napis
szesnastkowy z flagami (`type: hex`) z maskami: `0x0001` eco, `0x0004`
czyszczenie parownika, `0x0008` wyświetlacz, `0x0010` dźwięk, `0x0020` UV,
`0x0080` automatyczna jasność wyświetlacza, `0x0100` ochrona przed
pleśnią, `0x1000` ochrona przed zamarzaniem, `0x8000` łagodny nawiew. Te
same maski ma `rotenso_ronix_heatpump.yaml` (Roni X). Poza tym plik
powtarza znane hipotezy: DP 105 tryb snu (`off`, `normal`, `old`,
`child`), DP 113/114 wachlowanie z wartościami `2`–`4`, DP 126/127
położenie żaluzji, DP 130 temperatura eco, DP 132 `hot_cool`, DP 101 PM2.5
(opcjonalnie), DP 116 moc ze współczynnikiem 30.

- `FACT`: eco to bit `0x0001` (zgodne z sesjami P1 i 2026-12-20); profil
  ma go jako `features.eco` z `mask: "0001"`.
- `HYPOTHESIS`: bity `0x0004`, `0x0080`, `0x0100` i `0x1000` są w
  profilu jako ukryte funkcje z maską (`features.cleaning`,
  `auto_brightness`, `anti_mould`, `anti_frost`); kreator capture ma krok
  cleaning. Podświetlenie, dźwięk, UV i łagodny nawiew potwierdziła sesja
  z 2026-12-21 (zob. niżej).
- `FACT` (test autora, 2026-12-21): ciche komendy działają. Profil ma
  `quiet_command` (bit `0x0010` wyczyszczony w każdym zapisie, gdy
  ustawienie panelu jest włączone) i z tym ustawieniem klimatyzator nie
  piszczy przy komendzie z panelu.

### Sesja capture Fresh: bity DP 123 (2026-12-21)

Sesja discover ze Smart Life, kroki light, beep, cleaning i gentle_wind;
punkt wyjścia: grzanie, 23 °C, DP 123 = `"0089"` (eco, podświetlenie,
automatyczna jasność).

- `FACT`: `0x0008` to podświetlenie: wyłączenie `"0089"` → `"0081"`,
  włączenie z powrotem `"0089"`.
- `FACT`: `0x0010` to sygnał dźwiękowy: wyłączenie bez zmiany (bit był
  już 0), włączenie `"0089"` → `"0099"`. Według autora dźwięk był przed
  sesją wyłączony i nic nie piszczało.
- `FACT`: `0x0020` to sterylizacja UV („health” w tuya-local i w
  aplikacji; w kreatorze krok cleaning): włączenie `"0099"` → `"00B9"`,
  wyłączenie wróciło do `"0099"` sekundę po oknie. tuya-local nazywa ten
  bit `uv_sterilization`; karta produktu FH35Xi wymienia lampę UV.
  Czyszczenie parownika (`0x0004`) zostaje hipotezą.
- `FACT`: `0x8000` to łagodny nawiew i działa tylko w chłodzeniu: w
  grzaniu aplikacja go nie oferuje, a krok nic nie zmienił. Przełączenie
  na chłodzenie (DP 4 `cold`, DP 2 245, DP 5 `auto`, DP 102 `off`)
  wyłączyło też eco; z łagodnym nawiewem DP 123 = `"8098"`, wyłączenie
  `"8098"` → `"0098"`.
- Profil: `features.light`, `uv` i `gentle_wind` jako przełączniki w
  panelu (`local_only`, `device_read`), `features.beep` jako odczyt (ciche
  komendy ustawiają go w każdym zapisie). Zapis przez bramkę:
  `REQUIRES_PHYSICAL_DEVICE`.
- Decyzja autora (2026-12-21): czujniki z tuya-local są w panelu jako
  kafle do odczytu z etykietą „niepotwierdzona” (`hypothesis`,
  `local_only`): DP 20 kod błędu, DP 131 i 103 brudne filtry, DP 125
  jakość powietrza (`"great"` w każdym odczycie), DP 101 PM2.5 (0), DP 130
  temperatura eco (26). Żaluzje DP 126/127 i bity `0x0004`, `0x0080`,
  `0x0100`, `0x1000` zostają ukryte, z krokami kreatora; DP 119, 120, 129,
  132 tylko z nazwą. `HYPOTHESIS` do czasu sesji capture.

### Sesja energii (2026-12-17)

Pierwsza sesja `capture --mode energy` z panelu, rodzina B: okna 3 i 5 minut
(przed zmianą domyślnych na 6 i 10), chłodzenie 24 °C, potem wyłączenie,
potem grzanie 30 °C z wentylatorem `strong`.

- `FACT`: DP 116 zmienia się dokładnie co 2 minuty (wartości w kolejności:
  2536, 283, 6562, 73, 795, 16166, 33048). Spada i rośnie, więc to nie
  licznik narastający; hipoteza tuya-local (`totalP`, część dziesiętna
  licznika) nie pasuje do tego urządzenia.
- `FACT`: przy wyłączonym klimatyzatorze DP 116 ma 73, przy grzaniu rośnie
  do 33048, gdy sprężarka się rozpędza. Analiza trybu energii klasyfikuje go
  jako `power`.
- `FACT`: DP 1 zmienił się na `false` i z powrotem na `true`, a DP 135
  został 1. DP 110 (`21107327`) nie zmienił się.
- `HYPOTHESIS`: DP 116 to moc w 0,1 W (33048 = ok. 3,3 kW przy starcie
  grzania), możliwe, że średnia z poprzednich 2 minut (6562 przyszło już po
  wyłączeniu chłodzenia). Autor odczytał z gniazdka 0,30 kWh na starcie i
  0,43 kWh na końcu (ok. 10 minut, średnio ok. 0,8 kW); ten rząd wielkości
  zgadza się ze skalą 0,1 W. Odczyty gniazdka nie trafiły do pliku sesji
  (błąd panelu, poprawiony w 0.1.3), więc skala to tylko szacunek.
- Do potwierdzenia: druga sesja z domyślnymi oknami (6 i 10 minut) i
  wszystkimi odczytami gniazdka. Dwie sesje z tą samą skalą dają
  `features.power_current` (`hidden: true`, `unit: W`) z poziomem
  `device_read`.

## Rodzina A (profil `AC-like-Teta`)

Sesja capture T1 (2026-12-18, tryb discover, źródło Smart Life, protokół
lokalny 3.5) dała pierwszy odczyt lokalny. Szkic z flagami trybu (DP 7, 9,
12) ze schematu chmurowego był błędny: tryb zmienia tylko DP 4. Zapis bramki
sprawdził autor 2026-12-19 dla zasilania, temperatury zadanej, trybu,
wentylatora, wachlowania, eco i trybu cichego (`device_confirmed_change`).

| Rodzina | DP | Kod ze schematu | Typ | Zakres | Wartość z odczytu | Znaczenie | Poziom dowodu |
|---|---|---|---|---|---|---|---|
| A | 1 | `switch` | bool | — | `true`/`false` (T1) | zasilanie | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 2 | `temp_set` | int, °C | 1600–3100, `scale` 2, krok 50 | 2200, 2300, 2400, 2500 (T1) | temperatura zadana × 100 | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 3 | `temp_current` | int, °C | `scale` 2 | 2140–2670 (T1) | temperatura w pomieszczeniu | `device_read` |
| A | 4 | — | enum (cyfry) | `0`–`4` | auto=`0`, cool=`1`, dry=`2`, fan=`3`, heat=`4` (T1) | tryb | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 5 | — | enum (cyfry) | `0`–`7` | auto=`0`, silent=`1`, low=`2`, medium_low=`3`, medium=`4`, medium_high=`5`, high=`6`, turbo=`7` (T1) | wentylator | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 7 | `mode_auto` | bool | — | `true` po wentylatorze auto, potem bez zmian (T1) | `UNVERIFIED`, poza profilem | `device_read` |
| A | 8 | `mode_eco` | bool | — | `true`/`false` z eco (T1) | eco | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 13 | `light` | bool | — | `true` (T1, bez zmiany) | podświetlenie | `device_read` |
| A | 16 | `beep` | bool | — | `true` (T1, bez zmiany) | sygnał dźwiękowy | `device_read` |
| A | 24 | `temp_set_f` | int, °F | 61–88 | 72, 73, 75, 77 (T1) | temperatura zadana w °F, idzie za DP 2; poza profilem | `device_read` |
| A | 26 | `health` | bool | — | `false` (T1, bez zmiany) | funkcja „health” | `device_read` |
| A | 27 | `cleaning` | bool | — | `false` (T1, bez zmiany) | samoczyszczenie | `device_read` |
| A | 31 | — | string | — | `"8"` wył., `"1"` wł. (T1) | wachlowanie pionowe | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 34 | — | string | — | `"8"` wył., `"1"` wł. (T1) | wachlowanie poziome | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 39 | `fresh_air_valve` | bool | — | brak w odczycie lokalnym | zawór świeżego powietrza; poza profilem | `hypothesis` |
| A | 111 | — | bool | — | idzie za DP 8 (T1) | kopia eco; nie zapisywany | `device_read` |
| A | 113, 114 | — | int | — | 3100, 1600 (T1, bez zmiany) | granice temperatury zadanej (31 i 16 °C) | `device_read` |
| A | 126 | — | string | — | `"0"`/`"1"` z trybem cichym (T1) | tryb cichy | `device_confirmed_change` (zapis bramki 2026-12-19) |
| A | 137, 138 | — | string | — | `"0"`/`"1"` za DP 31 i 34 (T1) | kopie wachlowania; nie zapisywane | `device_read` |

- Stałe w T1 i poza profilem: DP 101–105, 107, 109, 110, 112, 117–125,
  132, 136. Zmieniają się same: DP 116, 127, 128, 129.
- Pominięte w T1: turbo (to wentylator `7`), I FEEL, świeże powietrze.
- Krok temperatury zadanej to 1 °C: T1 widziała tylko pełne stopnie, a
  autor potwierdza, że urządzenie ustawia tylko pełne stopnie (krok 50 ze
  schematu nie jest używany). Profil ma `step: 1`, więc bramka nie wysyła
  połówek: SUPLA zaokrągla do kroku, a polecenie spoza kroku jest odrzucane.
- `UNVERIFIED`: oba wachlowania naraz (DP 31 i 34 = `"1"`).
- Zapis bramki sprawdzony na urządzeniu (2026-12-19) dla DP 1, 2, 4, 5, 8,
  31, 34 i 126; pozostałe DP są tylko do odczytu albo poza profilem.

### Porównanie z tuya-local (2026-12-18)

Najbliżej profilu są `qlima_sc7035s_air_conditioner.yaml` i
`brokton_brst12_airconditioner.yaml` (ten sam identyfikator produktu Tuya;
też `morris_wfin35168_airconditioner.yaml`): te same wartości DP 4
(`0`–`4`) i DP 5 (`0`–`7`), temperatury × 100, DP 31/34 (`8` wył., `1`
wł.), DP 113/114 jako granice, DP 24 w °F, DP 8 eco i DP 111 za nim („AI
eco”). To nie są pomiary na urządzeniu autora: wszystko poniżej to
`HYPOTHESIS`.

- `HYPOTHESIS`: DP 126 to tryb snu (`0` wył., `1` standard, `2` senior,
  `3` dziecko), nie tryb cichy. Pasuje do T1: wentylator się nie zmienił.
  Profil zostawia `features.quiet` (to widziała T1), a krok kreatora
  `sleep` rozstrzygnie, czy tryb cichy w Smart Life to tryb snu.
- `HYPOTHESIS`: DP 7 to flaga „wentylator auto” (T1: `true` po wentylatorze
  auto); DP 116 temperatura zewnętrzna × 100 (T1: zmienia się sama); DP 119
  częstotliwość sprężarki; DP 117 prędkość wentylatora zewnętrznego; DP 127
  inny czujnik × 100; DP 110 zablokowany filtr; DP 9 ochrona przed pleśnią;
  DP 123 łagodny nawiew (`"0"`/`"1"`, tylko w chłodzeniu); DP 39/40 zawór i
  wentylator świeżego powietrza. Profil ma DP 7, 9 i 123 jako funkcje ukryte
  (`hidden: true`, `hypothesis`). Decyzja autora (2026-12-21): czujniki
  DP 110, 116, 117 i 119 są w panelu jako kafle do odczytu z etykietą
  „niepotwierdzona” (`local_only`, nadal `hypothesis`, bez kanału SUPLA).
- `FACT` dla `false` (próba autora 2026-12-24): DP 16 (dźwięk): `true` = włączony, `false` = wyłączony. Tak
  mówią `brokton_brst12`, `morris_wfin35168` i `cooper_hunter` oraz nazwa
  `beep` ze schematu; `qlima_sc7035s` podaje odwrotnie. Odczyty: `true`
  2026-12-18, `false` 2026-12-21. Od 2026-12-22 profil ma `quiet_command` z
  DP 16 = `false` (ustawienie „ciche komendy”, domyślnie wyłączone);
  autor sprawdził, że Teta wtedy nie piszczy.
- `FACT` dla `9`–`13` (próba autora 2026-12-23), `UNVERIFIED` dla `2`–`4`: DP 31 i 34 mają też położenia: `9`–`13` od góry do dołu i od
  lewej do prawej, `2`–`4` wachlowanie w części zakresu (trzy pliki
  tuya-local tej rodziny zgodnie). Decyzja autora (2026-12-22): `9`–`13` są
  w panelu do ustawiania (`features.louver_vertical`, `louver_horizontal`,
  `local_only`).
- `HYPOTHESIS`: DP 26 to jonizator
  albo UV (`features.health`), DP 27 samoczyszczenie.
- Sesja capture 2026-12-21 (discover, Smart Life, chłodzenie): łagodny
  nawiew zmienił tylko DP 123 (`"0"` → `"1"` → `"0"`), ochrona przed
  pleśnią DP 9 (`false` → `true` → `false`; przy włączeniu też DP 3 i
  znaczniki czasu DP 128/129, które rosną co 120 s), tryb snu ze Smart Life
  DP 126 (`"0"` → `"1"` → `"0"`). `FACT`: DP 9 i 123 to te funkcje
  (`device_read`); DP 126 to tryb snu, nazwa `features.quiet` zostaje
  (decyzja autora, kanał SUPLA 5 bez zmian). W tej sesji DP 110 = `true`
  (jednostka pokazuje komunikat o filtrze), DP 116 = 800 (8 °C na
  zewnątrz), DP 119 = 33 także przy wyłączonym klimatyzatorze i DP 117 = 0
  (sprężarka nie pracowała): DP 110, 116, 117 i 119 zostają `HYPOTHESIS`.
- Odcięcie zasilania Tety (obserwacja autora, 2026-12-23, bez capture):
  komunikat o brudnym filtrze zniknął (filtr był wcześniej wyczyszczony), a
  wyłączona jednostka przestała podawać DP 116, 117 i 119. `HYPOTHESIS`: to
  dane jednostki zewnętrznej, które wracają po włączeniu.
- Obserwacja autora (2026-12-23, bez capture): po włączeniu DP 116 = 4 °C,
  DP 119 = 20 Hz i DP 117 = 100, a potem wartości stoją. `FACT`: dwie jednostki
  przez ponad 8 minut nie odpowiedziały na UPDATEDPS (polecenie 18) dla tych
  DP, a połączenie się nie zrywało. Częstotliwości i wentylatora nie ma więc w
  panelu (`hidden`).
- `FACT`: DP 127 to energia okna pomiaru w kWh × 100, DP 128 początek, a
  DP 129 koniec okna (czas unixowy). `FACT`: okno ma 120 s i kolejne zaczyna
  się tam, gdzie kończy poprzednie; DP 127 = 0 przy wyłączonej jednostce i przez
  ok. 2 minuty po włączeniu chłodzenia (capture 2026-12-21), 2 podczas pracy 2026-12-23 (0,02 kWh w 2 minuty, ok. 600
  W). Tuya-local opisuje je tak samo. Profil: `profile.energy`.
  Porównanie autora z licznikiem energii (2026-12-23): zgodne.
- `FACT`: DP 113 i 114 (3100, 1600) odpowiadają granicom temperatury zadanej 31
  i 16 °C.
- Częstotliwość sprężarki (DP 119) pozwoli pokazać, czy klimatyzator
  faktycznie chłodzi, czy czeka; najpierw musi ją potwierdzić odczyt przy
  pracującej sprężarce.
