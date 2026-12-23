# SUPLA

Ta instrukcja łączy bramkę z kontem SUPLA Cloud i wyjaśnia, co robi każdy
kanał w aplikacji SUPLA. Wersja angielska to `docs/user/supla.md` i ma te
same sekcje.

<!-- section: account -->
## 1. Konto SUPLA Cloud

1. Załóż konto na <https://cloud.supla.org> (albo się zaloguj).
2. Zapisz adres swojego serwera SUPLA. SUPLA Cloud pokazuje go dla Twojego
   konta, w postaci `svrNN.supla.org`.
3. **Włącz rejestrację nowych urządzeń** w SUPLA Cloud (na stronie z
   urządzeniami). Bez tego SUPLA Cloud odrzuci bramkę. Przełącznik może sam
   się wyłączyć po pewnym czasie, więc włącz go tuż przed kolejnym krokiem.

<!-- section: env -->
## 2. Dane konta w `.env`

W `.env` w katalogu bramki:

```bash
SUPLA_EMAIL=<e-mail konta SUPLA>
SUPLA_SERVER=<svrNN.supla.org>
```

Bramka tworzy swoją tożsamość SUPLA (GUID i AUTHKEY) raz, przy pierwszym
starcie z obiema zmiennymi, i trzyma ją w `data/supla/identity`. Te wartości
nigdy nie trafiają do logów.

<!-- section: profile -->
## 3. Przełączenie urządzenia na profil roboczy

Urządzenie z `diagnostic-only` nie dostaje kanałów SUPLA. Gdy klimatyzator
ma profil roboczy, przełącz go na ten profil.

**Urządzenie dodane w panelu** (tak jak w szybkim starcie): otwórz **Nowe
urządzenie** dla tego klimatyzatora, kliknij **Użyj profilu …** i potwierdź
**Przełącz**. Restart nie jest potrzebny.

**Urządzenie wpisane w `config/gateway.yaml`**: zmień profil w pliku:

```yaml
devices:
  - id: test-ac-1
    name: Klimatyzator salon
    profile: AC-like-Fresh
```

`AC-like-Fresh` to profil rodziny B (Fresh, protokół 3.3), a `AC-like-Teta`
rodziny A (Teta, protokół 3.5).
Numery kanałów zostają te same po zmianie profilu.

Potem uruchom ponownie z nową konfiguracją:

```bash
docker compose up -d --force-recreate
docker exec supla-tuya-gateway gateway status --lang pl
```

`gateway status` pokazuje proces SUPLA jako `running`, a po kilku sekundach
rejestrację jako `registered`. Przy pierwszej rejestracji w logu jest linia
`.../supla/identity: new identity created`. W aplikacji SUPLA pojawia się
nowe urządzenie „SUPLA Tuya AC gateway”; każdy klimatyzator jest jego
podurządzeniem.

Gdy później dodasz klimatyzator albo profil doda kanał, przed restartem
ponownie włącz rejestrację nowych urządzeń. Czy SUPLA Cloud tego wymaga dla
nowych kanałów znanego urządzenia, jest `UNVERIFIED`.

<!-- section: channels -->
## 4. Kanały i ich nazwy

Każdy klimatyzator dostaje kanały z takimi domyślnymi nazwami (`name`
urządzenia z `config/gateway.yaml` i polska etykieta). SUPLA Cloud używa ich
tylko dla kanału, który nie ma jeszcze nazwy; każdy kanał możesz przemianować
w aplikacji.

| Kanał | Domyślna nazwa | Rodzaj w SUPLI |
|---|---|---|
| Termostat | `<name>` | HVAC, termostat grzanie/chłodzenie |
| Termometr | `<name> - temperatura` | termometr |
| Wentylator | `<name> - wentylator` | suwak (ściemniacz) |
| Nawiew (swing) | `<name> - nawiew (swing)` | suwak (ściemniacz) |
| Świeże powietrze | `<name> - świeże powietrze` | suwak (ściemniacz) |
| Wilgotność | `<name> - wilgotność` | czujnik wilgotności |

Fresh ma wszystkie kanały z tabeli. Teta ma termostat, termometr, wentylator i
nawiew oraz przełącznik eco i suwak trybu cichego. Inne funkcje (np. łagodny
nawiew) mogą dostać kanał w panelu: **Urządzenia**, **Ustawienia**, „Kanały w
SUPLA”.

<!-- section: app -->
## 5. Co robi każdy kanał w aplikacji SUPLA

Każdy kanał pokazuje tylko to, co potwierdził klimatyzator. Zmiana, której
urządzenie nie potwierdzi, wraca w aplikacji po kilku sekundach. Jeśli
zmienisz kanał ponownie, zanim bramka dostanie wynik poprzedniej zmiany,
nowsza wartość zostaje i jest wysłana zaraz po tym wyniku.

Na klimatyzatorach Fresh i Teta bramka zapisała i sprawdzono: włącz/wyłącz,
temperaturę, tryb, wentylator i nawiew; na Freshu także świeże powietrze, a na
Tecie eco i tryb cichy (README, punkt „Sprawdzone na prawdziwym urządzeniu”).
Na swoim egzemplarzu wypróbuj każdą funkcję raz i patrz na klimatyzator.

- **Termostat.** Włącz/wyłącz, tryb chłodzenie (`COOL`), grzanie (`HEAT`)
  albo auto (widoczny jako `HEAT_COOL` z dwiema nastawami; bramka wysyła ich
  środek) i temperatura zadana 16–31 °C: co 0,5 °C na Freshu, co 1 °C na
  Tecie. Aplikacja dostaje ten zakres z profilu. Program harmonogramu spoza zakresu (np.
  10 °C) działa z najbliższą granicą. Tryby osuszania i wentylatora są pokazywane jako `OFF` (zob.
  punkt 7).
- **Termometr.** Temperatura w pomieszczeniu z klimatyzatora. To główny
  termometr termostatu.
- **Wentylator.** Osiem pozycji suwaka, od lewej: auto, cichy, niski,
  średnio-niski, średni, średnio-wysoki, wysoki, turbo. Turbo i quiet z
  pilota to właśnie te prędkości wentylatora. Nie ma „wyłączony”: suwak na
  0 % wybiera auto.
- **Nawiew (swing).** Suwak wyłączony = swing wyłączony, połowa = poziomy,
  pełny = pionowy.
- **Świeże powietrze** (Fresh). Suwak wyłączony = świeże powietrze wyłączone; 25 %
  niski, 50 % średni, 75 % wysoki, 100 % auto. Jest też wyłączone, gdy
  klimatyzator jest wyłączony.
- **Eco** (Teta). Przełącznik trybu eco.
- **Tryb cichy** (Teta). Suwak wyłączony = zwykła praca, włączony = tryb cichy.
- **Wilgotność** (Fresh). Wilgotność w pomieszczeniu tak, jak podaje ją urządzenie
  (tylko odczyt). Testowane urządzenie podawało 0, więc w niektórych
  modelach wartości może nie być.

Dla suwaków wartość `off` w profilu oznacza „suwak wyłączony”. Pozycja
suwaka między dwoma stopniami przechodzi na najbliższy stopień.

Temperatura albo suwak zmienione przy wyłączonym klimatyzatorze zostają tak,
jak je ustawisz, ale bramka zapisze je dopiero po włączeniu urządzenia. Panel
pokazuje, co czeka, i pozwala to anulować.

<!-- section: schedule -->
## 6. Harmonogram tygodniowy

Kanał termostatu obsługuje harmonogram tygodniowy SUPLI.

- Gdy kanał jest w trybie harmonogramu, **wygrywa program**: zmiana pilotem
  albo w aplikacji Smart Life jest cofana do programu, najwyżej raz na 60
  sekund na urządzenie.
- Żeby pilot znowu miał pierwszeństwo, przełącz kanał w aplikacji SUPLA na
  tryb ręczny. W trybie ręcznym kanał zawsze pokazuje to, co potwierdził
  klimatyzator.
- Harmonogram używa strefy czasowej kontenera: `TZ` w `.env` (domyślnie
  `Europe/Warsaw`). Ustaw tę samą strefę co na koncie SUPLA.
- Podgląd harmonogramu jest w panelu, w szczegółach klimatyzatora (karta
  „Harmonogram SUPLA”): czy działa, program teraz i cały tydzień. Panel tylko
  pokazuje harmonogram; zmienisz go w aplikacji SUPLA. Pojawia się po
  połączeniu bramki z SUPLA Cloud.
- Odliczanie („chłodź przez godzinę”) kończy się po czasie albo wcześniej,
  gdy pilot wyłączy urządzenie lub zmieni tryb. Odliczanie ustawione w czasie
  działania harmonogramu zawsze wraca do harmonogramu. Restart bramki kończy
  odliczanie: urządzenie zostaje wtedy w bieżącym stanie albo, jeśli
  harmonogram był włączony, wraca do niego.
- Harmonogram zostaje włączony po restarcie bramki. Temperatura zmieniona
  tylko do następnego programu wraca wtedy do programu.
- Działanie na prawdziwym klimatyzatorze jest `UNVERIFIED`.

<!-- section: modes -->
## 7. Tryby osuszania i wentylatora

Biblioteka `supla-device` jeszcze nie obsługuje trybów osuszania i
wentylatora. Gdy klimatyzator pracuje w jednym z nich (ustawionym pilotem
albo w panelu), termostat w SUPLI pokazuje `OFF`, choć urządzenie działa.
Ten `OFF` nie wysyła komendy. Żeby wyłączyć urządzenie z SUPLI, wybierz
najpierw inny tryb (np. `COOL`), potem `OFF`; albo użyj pilota lub panelu.
`gateway status` też pokazuje to ograniczenie.

<!-- section: reset -->
## 8. Reset tożsamości (ponowna rejestracja)

Gdy SUPLA Cloud odrzuci bramkę (urządzenie usunięte w SUPLA Cloud albo
rejestracja wyłączona przy pierwszym starcie), bramka przestaje się łączyć,
także po restarcie. `gateway status` pokazuje wtedy stan rejestracji
zaczynający się od `rejected_` i co zrobić.

1. Włącz rejestrację nowych urządzeń w SUPLA Cloud.
2. Uruchom, z dokładną wartością `gateway.name` z `config/gateway.yaml`:

   ```bash
   docker exec -it supla-tuya-gateway gateway supla-identity reset --confirm "Home gateway" --lang pl
   ```

3. Bramka przenosi stare pliki SUPLA do
   `data/supla/identity-backup-<czas>/`, restartuje proces SUPLA (najwyżej
   ok. 20 s, kontener zostaje `healthy`) i rejestruje się jako **nowe**
   urządzenie. Nazwy kanałów i harmonogram ustaw od nowa.

Używaj tego tylko po odrzuceniu. Polecenie odmawia bez żadnych zmian, gdy
nazwa się nie zgadza (`confirm_mismatch`), gdy SUPLA Cloud nie odrzucił
bramki (`supla_not_rejected`) albo gdy proces SUPLA się restartuje
(`device_busy`, spróbuj za minutę).
