# Wyszukanie i opisanie urządzenia

Ta instrukcja pokazuje, jak znaleźć klimatyzator w sieci, odczytać jego
surowe dane i, dla modelu bez profilu, zapisać, który punkt danych (DP)
zmienia się przy którym ustawieniu. Wersja angielska to
`docs/user/device-discovery-and-capture.md` i ma te same sekcje.

Każde polecenie uruchamiasz w działającym kontenerze przez `docker exec`, w
katalogu bramki na hoście. `--lang pl` daje komunikaty po polsku. Żadne z
tych poleceń nie zapisuje niczego do klimatyzatora.

<!-- section: before -->
## Zanim zaczniesz

- Bramka działa (`docker compose ps` pokazuje `healthy`), zob.
  `docs/user/install.pl.md`.
- `.env` ma `GATEWAY_TRANSPORT=tinytuya` oraz `device_id` i `local_key`
  urządzenia (zob. `docs/user/tuya-keys.pl.md`).
- Model bez profilu jest w `config/gateway.yaml` z
  `profile: diagnostic-only`. Ten profil nie tworzy kanałów SUPLA; pozwala
  tylko działać poleceniom diagnostycznym.

<!-- section: discover -->
## Wyszukanie urządzeń w sieci

```bash
docker exec supla-tuya-gateway gateway discover --lang pl
```

Polecenie przez 10 sekund (`--timeout 20` dłużej) nasłuchuje komunikatów,
które urządzenia Tuya wysyłają w sieci lokalnej, i wypisuje ich adresy oraz
wersje protokołu. Urządzenia z protokołem 3.5 odpowiadają dopiero na pytanie,
dlatego polecenie wysyła też do sieci krótkie zapytanie; nie jest to polecenie
i niczego w klimatyzatorach nie zmienia. Wpisz adres do `connection.address`, a wersję do
`connection.protocol_version` (w cudzysłowie, np. `"3.3"`) w
`config/gateway.yaml`, potem `docker compose restart`.

Sprawdzenie skonfigurowanych urządzeń i ich stanu:

```bash
docker exec supla-tuya-gateway gateway list-devices --lang pl
```

<!-- section: inspect -->
## Jednorazowy odczyt surowych danych

```bash
docker exec supla-tuya-gateway gateway inspect --device test-ac-1 --lang pl
```

`inspect` raz odczytuje każdy DP urządzenia, wypisuje je i zapisuje
zanonimizowany zrzut w `data/diagnostics/` (plik `snapshot-*.json`). Gdy
polecenie zgłasza `auth_error`, klucz albo wersja protokołu są złe (zob.
`docs/user/troubleshooting.pl.md`). Żeby oglądać zmiany na bieżąco, gdy
używasz pilota: `gateway monitor --device test-ac-1` (Ctrl-C kończy).

<!-- section: capture -->
## Kreator capture

Kreator capture prowadzi przez jedną konkretną zmianę naraz („ustaw 23 °C”,
„ustaw wentylator na niski”, „wyłącz Turbo”) i zapisuje, który DP się
zmienił. Wynik to dowody, z których powstaje profil. Kreator tylko czyta;
nic nie wysyła do klimatyzatora (poza trybem „weryfikacja zapisu”, zob.
niżej).

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --lang pl
```

`-it` jest potrzebne: kreator zadaje pytania. Jak to działa:

1. **Stan bazowy.** Kreator wypisuje stan, od którego zaczynasz:
   klimatyzator włączony, tryb Chłodzenie, 24 °C, wentylator Auto,
   wachlowanie pionowe i poziome wyłączone, Turbo, Eco, tryb cichy, I FEEL,
   health, samoczyszczenie i łagodny nawiew wyłączone, świeże powietrze
   wyłączone, podświetlenie i dźwięk włączone. Ustaw go i naciśnij Enter. Każda
   funkcja zaczyna się od tego stanu, więc każdy krok widzi tylko jedną
   zmianę.
2. **Pomiar tła, 30 sekund: niczego nie dotykaj.** Kreator zapisuje, które
   DP zmieniają się same (zegary, liczniki). Trafiają na listę „tła” i są
   później pomijane.
3. **Kroki.** Każde pytanie mówi dokładnie, co ustawić, np.
   `[5/53] Smart Life: Ustaw temperaturę zadaną na 25,5 °C (tryb Chłodzenie).`
   Zrób tylko tę jedną zmianę i dopiero po pojawieniu się pytania, poczekaj
   na sygnał, naciśnij Enter i odczekaj 15 sekund, gdy kreator zbiera
   zmiany. Kolejność: zasilanie (wyłącz, włącz), temperatura zadana (23,
   25,5, 24 °C w Chłodzeniu, potem 22 i 24 °C w Grzaniu), tryb (Grzanie,
   Osuszanie, Wentylator, Auto, Chłodzenie), wentylator (od cichego do
   najmocniejszego, potem Auto), wachlowanie (pionowe włącz i wyłącz,
   poziome włącz i wyłącz), Turbo, Eco, tryb cichy, I FEEL, świeże
   powietrze i jego wentylator, podświetlenie wyświetlacza i dźwięk
   (wyłącz, włącz), health, samoczyszczenie i łagodny nawiew. Ostatni krok,
   „inna funkcja”, prosi o zmianę jednej funkcji, której skrypt nie
   wymienił, i o jej przywrócenie; podsumowanie pokazuje, które DP zmieniła
   (sama nigdy nie trafia do proponowanego profilu). Te kroki są dla każdego
   modelu: pomiń te, których Twój klimatyzator nie ma.
4. **Każda funkcja kończy się powrotem do stanu bazowego** (np. „wyłącz
   Turbo”, „ustaw wentylator z powrotem na Auto”). Ten krok też jest
   mierzony: pokazuje zmianę w drugą stronę.
5. Niektóre kroki to same polecenia, oznaczone „nie jest mierzony”
   (przełącz na Grzanie przed nastawami grzania, z powrotem na Chłodzenie po
   nich).
6. Klawisze: Enter = zrobione; `s` = pomiń krok (model nie ma tej
   wartości); `f` = pomiń resztę funkcji (powrót do stanu bazowego i tak
   będzie, jeśli coś zmieniłeś); `q` = zakończ sesję. Przy temperaturze
   możesz wpisać liczbę, którą naprawdę ustawiłeś (np. `25`, gdy pilot ma
   tylko pełne stopnie). To, co zebrano, jest zapisywane po każdym kroku.
7. **Czym zmieniać:** `--source smart_life` (domyślnie, aplikacja pokazuje
   dokładne wartości), `--source remote` albo `--source both` (cała lista
   pilotem, potem jeszcze raz w aplikacji; dwa razy dłużej). Funkcja
   dostępna tylko z pilota (np. I FEEL) wymaga `remote` albo `both`.

Każdy krok kończy się statusem:

| Status | Znaczenie |
|---|---|
| `single_dp` | zmienił się dokładnie jeden DP: dobry dowód |
| `multiple_dps` | zmieniło się kilka DP naraz (np. tryb i wentylator) |
| `not_visible_locally` | nic się nie zmieniło: urządzenie było wyłączone, zmianę zrobiono przed pytaniem, wartość była już ustawiona albo ustawienia nie widać w protokole lokalnym |

Tylko wybrane funkcje: `--steps power,mode,fan_speed` (nazwy: power,
target_temperature, mode, fan_speed, swing, turbo, eco, quiet, i_feel,
fresh, fresh_fan, light, beep, health, cleaning, gentle_wind, sleep, other;
rozdzielone przecinkami). Krótsze albo dłuższe czekanie:
`--baseline 30` i `--window 15` (sekundy).

Plik sesji to `data/diagnostics/capture-*.json`. Każdy krok ma w nim
wartość, o którą prosił kreator (`target_value`), i identyfikator polecenia
(`instruction`).

<!-- section: capture-modes -->
## Weryfikacja profilu i szukanie danych o energii

`gateway capture --mode` ma trzy tryby. Panel pokazuje te same w menu
„Narzędzia diagnostyczne” na ekranie S5.

| Tryb | Co robi | Zapisuje do klimatyzatora |
|---|---|---|
| `discover` (domyślny) | kroki opisane wyżej: znajduje DP każdej funkcji | nie |
| `verify` | buduje kroki z profilu urządzenia: każda wartość każdej funkcji; każdą zmianę porównuje z profilem | nie |
| `verify --write` | bramka sama ustawia każdą zapisywalną wartość profilu, a Ty mówisz, co zrobił klimatyzator | tak, zwykłą ścieżką komend |
| `energy` | klimatyzator wyłączony przez 6 minut, potem pod obciążeniem przez 10 minut; znajduje DP, który śledzi pobór | nie |

**Weryfikacja odczytu** (`--mode verify`): każdą wartość zmieniasz w
aplikacji albo pilotem (`--source` jak wyżej), a kreator porównuje DP, które
się zmieniły, z tymi, których oczekuje profil. Każdy krok dostaje werdykt:

| Werdykt | Znaczenie |
|---|---|
| `match` | dokładnie te DP i wartości, które podaje profil |
| `match_with_others` | zmieniły się DP z profilu, a do tego inne |
| `already_set` | nic się nie zmieniło, wartość już była ustawiona |
| `not_visible` | nic się nie zmieniło |
| `mismatch` | inne DP albo inne wartości niż w profilu: profil jest błędny |

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --mode verify --lang pl
```

**Tylko to, co jeszcze niesprawdzone.** W `verify` `--steps` wymienia
funkcje profilu zamiast kroków odkrywania (`--steps light,beep` albo
`features.light`): skrypt ma wtedy tylko je. Funkcja, której nie da się
ustawić (temperatura w pokoju), jest pomijana; nazwa spoza profilu kończy
się kodem 2. W panelu porównanie z profilem proponuje „Sprawdź tylko
niesprawdzone”, gdy znalazło funkcje niesprawdzone.

**Hipotezy.** Profil może nazywać DP na podstawie opisów podobnych urządzeń
(projekt tuya-local): to ukryte funkcje z poziomem `hypothesis`, bez kafla i
kanału SUPLA, tylko z nazwą w tabeli surowych DP w S5 (skąd pochodzi każda,
mówi `docs/research/dps-evidence-table.md`). Żeby je potwierdzić, tryb
odkrywania w panelu pokazuje kartę „Hipotezy do potwierdzenia”: „Sprawdź
tylko hipotezy” uruchamia krótką sesję odkrywania tylko z ich krokami (np.
eco i tryb snu), a lista „Do obserwacji w Diagnostyce” wymienia DP, których
nie przełączysz (kod błędu, filtr, temperatura zewnętrzna, sprężarka), i
mówi, na co patrzeć. Te same kroki z wiersza poleceń:

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --steps eco,sleep --lang pl
```

Wyślij plik sesji ze zmianą, którą widzisz. „Porównaj z profilem” (albo
`propose-profile --base`) pokaże wtedy „Hipoteza potwierdzona”: w scalonym
profilu funkcja nie jest już ukryta i dostaje `local_only: true`, kafel w
panelu i żadnego kanału w SUPLI. Kanał dajesz jej w S7, jeśli chcesz (każdy
zajmuje miejsce w zakresie na stałe). Sesja, która widziała inny DP, tylko
to zgłasza.

**Weryfikacja zapisu** (`--mode verify --write`): przed pierwszą komendą
wpisujesz id urządzenia (albo podajesz `--confirm`). Potem dla każdej
zapisywalnej funkcji kreator pokazuje, co bramka ustawi; Enter wysyła
komendę, patrzysz na klimatyzator i odpowiadasz `t` (zrobił), `n` (nic nie
zrobił) albo Enter (nie wiem). Komenda idzie tą samą ścieżką co komenda z
SUPLA: funkcja bez dowodów zapisu jest tam odrzucana, nic innego nie jest
zapisywane. `--source none` sprawdza tylko zapis; inne źródło najpierw
sprawdza odczyt.

**Energia** (`--mode energy`): tryb szuka DP, który śledzi pobór energii.
W rodzinie B pierwsza sesja pokazała, że DP 116 nie jest licznikiem, tylko
zmienia się co 2 minuty razem z obciążeniem (zob.
`docs/research/dps-evidence-table.md`). Skalę trzeba jeszcze potwierdzić
drugą sesją z odczytami gniazdka:

1. Jeśli masz gniazdko z pomiarem energii, podłącz przez nie klimatyzator.
2. Kreator prosi o stan licznika gniazdka w kWh na starcie, po oknie
   wyłączenia i po oknie obciążenia. Wpisuj wszystkie cyfry, które pokazuje
   gniazdko (np. 0,43). Bez gniazdka zostaw pole puste (w panelu przycisk
   „Nie mam gniazdka”): kolejne odczyty zostaną pominięte, a skala zostanie
   nieznana. Przegapiony odczyt po oknie wyłączenia pomiń: skala zostanie
   policzona z odczytu na starcie i po obciążeniu.
3. Klimatyzator stoi wyłączony 6 minut (`--energy-off`, w sekundach), potem
   pracuje pod obciążeniem 10 minut (`--energy-load`): Chłodzenie 16 °C
   (Grzanie 30 °C w chłodnym pokoju), wentylator na najwyższy bieg. W tym
   czasie go nie dotykaj. Okna są takie długie, bo DP mocy może się
   odświeżać tylko co 2 minuty, a sprężarka rozpędza się kilka minut.
4. Na końcu kreator podaje DP, który rósł tylko pod obciążeniem
   (`energy_counter`) albo śledził moc (`power`), a z odczytami gniazdka
   także skalę (np. 2 = 0,01 kWh na krok, 1 przy mocy = 0,1 W). Raport w
   panelu (`energy` w API) podaje też wartości każdego DP w obu oknach.

<!-- section: panel-capture -->
## Capture z panelu

Panel ma ten sam kreator na ekranie S6 („Kreator diagnostyczny”). Menu
„Narzędzia diagnostyczne” na ekranie S5 otwiera go w wybranym trybie:
„Odkrywanie funkcji”, „Weryfikacja odczytu”, „Weryfikacja zapisu” i „Pomiar
energii”. Ekran startowy ma ponumerowane sekcje: tryb, stan bazowy do
ustawienia, sposób zmiany ustawień i zasady. Każdy krok to jedna karta „Co
teraz zrobić” z poleceniem, sposobem zmiany i, gdy kreator obserwuje,
odliczaniem; wtedy dostępne jest tylko „Przerwij i zapisz”. Kroki i format
pliku są te same. W kroku temperatury pole
jest wypełnione wartością z polecenia; zmień ją tylko, gdy ustawiłeś inną.
W „Weryfikacji zapisu” każdy krok ma przycisk „Wyślij”, a potem pytanie
„Czy klimatyzator to zrobił?” (Tak, Nie, Nie wiem). Krok energii prosi o
stan licznika w kWh albo „Nie mam gniazdka”.

Na końcu podsumowanie pokazuje plik sesji, tabelę kroków z oznaczeniem
wyniku (OK, Sprawdź, Problem, Pominięty, Odczyt), a dla energii znaleziony
DP. „Porównaj z profilem” uruchamia `propose-profile --base` na
tej jednej sesji (zob. niżej): ustalenia i przycisk „Pobierz scalony
profil”. Gdy jakieś funkcje są niesprawdzone, „Sprawdź tylko
niesprawdzone” zaczyna sesję weryfikacji tylko tych funkcji (odczyt, ze
źródłem wybranym wcześniej). Nic nie jest zapisywane w profilach. Capture wymaga hasła panelu:
w trybie otwartym bez hasła jest odrzucane. Zob. `docs/user/panel.pl.md`.

**Cała ścieżka w panelu.** Dla modelu bez profilu ekran S8 „Nowe
urządzenie” (S7 „Nowy model”) łączy kroki tego przewodnika: wyszukanie w
sieci, dodanie urządzenia z `diagnostic-only`, porównanie jego DP ze
znanymi profilami, lista funkcji, a potem „Zapisz profil i przełącz”
zapisuje propozycję z ostatniej sesji odkrywania jako
`data/profiles/<nazwa>.yaml` i przełącza na nią urządzenie, bez
repozytorium i bez nowego obrazu. „Pobierz raport” daje zanonimizowany plik
do udostępnienia. Zob. `docs/user/panel.pl.md`.

<!-- section: export -->
## Skopiowanie plików z kontenera

Pliki w `data/diagnostics/` należą do użytkownika 10001. Na komputerze z
repozytorium (katalog danych obok albo wskazany przez
`GATEWAY_DATA_HOST_DIR`):

```bash
make diagnostics-export
```

To kopiuje je do `build/diagnostics/`, z Tobą jako właścicielem. Na NAS bez
`make` to samo robi jeden kontener pomocniczy (`<sha>` zastąp tagiem
obrazu):

```bash
mkdir -p diagnostics-export
docker run --rm --user 0 --entrypoint /bin/sh \
  -v "$PWD/data":/data:ro -v "$PWD/diagnostics-export":/out gateway:<sha> \
  -c "cp -r /data/diagnostics/. /out/ && chown -R $(id -u):$(id -g) /out && chmod -R u+rwX,go-rwx /out"
```

<!-- section: profile -->
## Od capture do profilu

Te polecenia uruchamiasz na komputerze z repozytorium; nie potrzebują
działającej bramki:

```bash
uv run --locked gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id AC-like-Mine
uv run --locked gateway validate-profile profiles/AC-like-Mine.yaml
```

- `propose-profile` zapisuje `profiles/<id>.yaml` (`--out` inny plik,
  `--force` zastępuje istniejący). Funkcję oznacza jako zapisywalną tylko
  wtedy, gdy capture pokazało jej zmianę.
- Identyfikator profilu nie może zawierać nazwy marki.
- Sesje energii dodają funkcję ukrytą: `features.energy_total` (`unit:
  kWh`) albo `features.power_current` (`unit: W`) z `hidden: true`. Funkcja
  ukryta nie ma kanału SUPLA ani kafelka w panelu; zapisuje DP na później.
  Jej pewność to `hypothesis`, dopóki dwie sesje z odczytami gniazdka nie
  dadzą tej samej skali.
- `local_only: true` (tylko przy `features.*`) zostawia funkcję w panelu
  (kafel, stan, ustawienie) bez kanału SUPLA: dla dodatków, których
  aplikacja SUPLA nie potrzebuje, np. podświetlenia albo dźwięku. Kanał,
  który funkcja miała wcześniej, zostaje w SUPLA jako nieaktywny. To tylko
  wartość domyślna: panel (S7 „Ustawienia”, „Kanały w SUPLA”) włącza albo
  wyłącza kanał dla każdego urządzenia osobno.
- `validate-profile` sprawdza plik; `--snapshot <plik>` sprawdza go też
  względem zapisanego zrzutu.
- Profile w `profiles/` są częścią obrazu. Nowy albo zmieniony profil
  działa tam po `make image` i aktualizacji kontenera. Profil zapisany z
  panelu (S8) leży w `data/profiles/` i działa od razu; aby udostępnić go
  innym, skopiuj go do `profiles/` w repozytorium (zob. `docs/user/operations.pl.md`,
  a dla programistów `docs/dev/how-to.pl.md`).

**Porównanie z istniejącym profilem.** `--base` bierze profil i dowolne
sesje (odkrywanie, weryfikacja, energia) i wypisuje, co mówią o profilu:

```bash
uv run --locked gateway propose-profile --base profiles/AC-like-Fresh.yaml --capture build/diagnostics/capture-*.json
```

| Wiersz | Znaczenie | W scalonym profilu |
|---|---|---|
| `NIEZGODNE` | wartość zmieniła inne DP albo wartości niż w profilu | bez zmian, sprawdź mapowanie |
| `SPRAWDŹ` | klimatyzator nie wykonał zapisu bramki | bez zmian |
| `ZAPIS OK` | każdy zapis bramki był zgodny i go widziałeś | `device_confirmed_change`, `physical_confirmation: write` |
| `ODCZYT OK` | każde sprawdzenie odczytu było zgodne | co najmniej `physical_confirmation: read`; niższa pewność staje się `device_read` z `writable: false` |
| `POMIAR` | pomiar, którego żaden krok nie ustawia (temperatura w pokoju), był w odczytach | co najmniej `physical_confirmation: read`, niższa pewność staje się `device_read`; tylko do odczytu |
| `INNY DP` | sesje wskazują inny DP | bez zmian |
| `NOWA` | funkcja, której profil nie ma | dodana z sesji |
| `ENERGIA` | DP energii | dodany jako funkcja ukryta |
| `-` | funkcja, której żadna sesja nie dotknęła | bez zmian |

Scalony profil trafia do `data/diagnostics/proposal-<id>.yaml` (`--out` inny
plik); plik bazowy nigdy nie jest zmieniany. Przejrzyj scalony plik, potem
sam skopiuj go na profil i uruchom `validate-profile`.

<!-- section: share -->
## Co możesz udostępnić

Możesz udostępniać pliki, które bramka zapisuje w `data/diagnostics/`
(`snapshot-*.json`, `capture-*.json`): nie zawierają `local_key`, pełnego
`device_id`, adresów IP ani MAC; urządzenie występuje jako `dev-<hash>`.

Nigdy nie udostępniaj `.env`, `config/gateway.yaml` (są w nim Twoje adresy
IP), plików kreatora `tinytuya`, kopii `data/` ani zrzutu ekranu z kluczem.
