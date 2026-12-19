# Praca nad kodem

Jak przygotować narzędzia, uruchomić pełną bramkę jakości i szybkie pętle
testów oraz jakie są progi pokrycia. Każde polecenie uruchamiasz z katalogu
głównego repozytorium. Wersja
angielska to `docs/dev/development.md` i ma te same sekcje.

<!-- section: setup -->
## Przygotowanie

- Linux albo WSL 2 z Docker Engine i `buildx`; `git`, `make` i
  [uv](https://docs.astral.sh/uv/). Python 3.12 dostarcza uv
  (`requires-python >=3.12,<3.13`).
- Submoduły: `git submodule update --init --recursive`.
- Środowisko Pythona: `uv sync --locked` (także część `make deps`).
  Narzędzia zawsze uruchamiaj przez `uv run --locked ...`, żeby `uv.lock`
  nigdy nie zmienił się przypadkiem.
- Narzędzia C++ (CMake, kompilator, clang-format, clang-tidy, gcovr) działają
  w etapie `cpp-dev` pliku `Dockerfile`, budowanym jako
  `gateway-cpp-dev:local`: `make cpp-dev-image`. Host i CI używają tych
  samych przypiętych wersji.
- Narzędzia panelu działają w przypiętych kontenerach z `Makefile`: Node.js
  (`NODE_IMAGE`) dla `tsc` i `node --test`, Playwright (`PLAYWRIGHT_IMAGE`)
  dla przeglądarki. Node nigdy nie trafia do obrazu.
- gitleaks i OSV-Scanner też działają jako przypięte kontenery; pierwsze
  uruchomienie potrzebuje sieci.

<!-- section: make-check -->
## Pełna bramka: `make check`

`make help` wypisuje wszystkie cele. `make check` to ta sama bramka, którą
uruchamia CI. Kroki 1–9 zatrzymują się na pierwszym błędzie; krok 10 tylko
raportuje. Pełny przebieg trwa ok. 13 minut przy ciepłym cache Dockera
(lint ok. 1 min, clang-tidy sprawdza pliki równolegle, `CLANG_TIDY_JOBS`;
testy ok. 2 min; end-to-end ok. 6 min; zasoby ok. 3 min).

| Krok | Cel | Co robi |
|---|---|---|
| 1 repozytorium | `make repo` | `helpers/` nigdy w git, brak nazw marek w identyfikatorach, brak identyfikatorów urządzeń i kont w `docs/research/`, `profiles/` i przypadkach kontraktowych, te same sekcje EN/PL w `docs/*.md` |
| 2 lint i format | `make lint panel-js` | Ruff (check i format check), clang-format, clang-tidy, reguły JS panelu (`tools/check_panel_js.py`), przypięcia CI i `Dockerfile`; `tsc --checkJs --strict` i `node --test` dla panelu |
| 3 typy | `make typecheck` | `mypy --strict` na `gateway`, `tools`, `tests` |
| 4 zależności | `make deps` | `uv sync --locked`, przypięcia submodułów, `THIRD_PARTY_NOTICES.md` zgodny z `uv.lock`, submodułami i plikami dostawców |
| 5 sekrety | `make secrets` | gitleaks na całej historii git i na zmianach w indeksie |
| 6 podatności | `make audit` | pip-audit i OSV-Scanner według polityki z `SECURITY.md` |
| 7 testy | `make cov-python cov-cpp panel-browser` | testy Pythona z progami pokrycia, testy C++ z progiem gcovr, testy przeglądarkowe Playwright (axe-core, CSP, XSS) |
| 8 obraz | `make image` | budowa `gateway:dev` i `gateway:<sha>`, sprawdzenie listy plików względem `tools/image-allowlist.txt`, gitleaks na systemie plików obrazu |
| 9 end-to-end | `make e2e` | `tests/e2e/test_container.py` na prawdziwym kontenerze z fałszywym transportem |
| 10 zasoby | `make resources-quick` | 8 symulowanych urządzeń, para A/B panelu z 2 klientami SSE; tylko raport |

Poza `make check`: `make test-slow` (wolne testy C++ z prawdziwym zegarem),
`make resources` (pomiar 5-minutowy), `make check-online` (tag submodułu w
repozytorium źródłowym), `make e2e-cloud` (ręczny test z SUPLA Cloud i Twoim
`.env`, zob. `docs/next-steps/supla-cloud-first-run.md`).

<!-- section: quick-gate -->
## Szybka bramka: `make check-changed`

W trakcie pracy `make check-changed` uruchamia te same kroki co `make check`,
ale tylko te, których potrzebują zmienione pliki, i nigdy kroku 10. Zmienione
pliki to te jeszcze niewypchnięte (względem gałęzi upstream), niezacommitowane
i nieśledzone; `tools/changed_scope.py` przypisuje każdej ścieżce kroki, które
może zepsuć:

| Zmiana | Kroki, które się uruchamiają (poza repo, Ruff i przypięciami, zależnościami, sekretami) |
|---|---|
| tylko `docs/`, `*.md`, `.kiro/` | żadne |
| pliki panelu `gateway/panel/static/` | panel JS, typy, testy Pythona, testy przeglądarkowe, obraz |
| `tests/panel_js/`, `tests/panel_browser/` | panel JS, testy przeglądarkowe |
| Python w `gateway/`, `profiles/` | typy, testy Pythona, testy przeglądarkowe, obraz, end-to-end |
| inne testy w `tests/` | typy, testy Pythona |
| C++ w `supla/`, `.clang-*` | clang-format, clang-tidy, testy C++, obraz, end-to-end |
| `pyproject.toml`, `uv.lock` | typy, testy Pythona, skan podatności, obraz, end-to-end |
| `contracts/` | wszystko poza skanem podatności |
| cokolwiek innego (`Makefile`, `tools/`, nowy plik) | wszystko, jak `make check` bez kroku 10 |

```bash
make check-scope                    # które kroki i dlaczego, bez uruchamiania
make check-changed                  # uruchom je
make check-changed CHECK_BASE=HEAD  # tylko niezacommitowane zmiany
make check-changed CHECK_SCOPES="panel python"  # zakresy wybrane ręcznie
```

Zielone `make check-changed` to nie zielone `make check`: pełną bramkę
uruchom przed commitem do `main` i przed wydaniem.

<!-- section: fast-loops -->
## Szybkie pętle

Python, tylko testy, których dotykasz (bez testów przeglądarkowych):

```bash
uv run --locked pytest tests/core/test_state_sync.py -m "not browser" -q
uv run --locked pytest tests/panel tests/diagnostics -m "not browser" -q
```

Wszystkie testy Pythona i C++ bez progów pokrycia:

```bash
make test
```

JavaScript panelu (typy i `node --test`) oraz testy przeglądarkowe:

```bash
make panel-js
make panel-browser
```

Testy C++ jednego celu w kontenerze `cpp-dev` (najpierw `make cpp-dev-image`;
cele `u1_tests`, `u5_tests`, `u6_tests`, przedrostki `u1_`, `u5_`, `u6_`):

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/src -w /src gateway-cpp-dev:local sh -c 'cmake -S supla -B build/supla -G Ninja -DCMAKE_BUILD_TYPE=Debug -DGATEWAY_COVERAGE=ON >/dev/null && cmake --build build/supla --target u6_tests && ctest --test-dir build/supla -R "^u6_" --output-on-failure'
```

Zawęź `-R` do jednego zestawu, np. `-R "^u6_ChannelAdapters"`. C++ z progiem
pokrycia: `make cov-cpp`. Python z progami: `make cov-python`.

<!-- section: style -->
## Lint, format i typy

| Język | Sprawdzenie | Poprawka |
|---|---|---|
| Python | `uv run --locked ruff check .` i `uv run --locked ruff format --check .` | `uv run --locked ruff check --fix .` i `uv run --locked ruff format .` |
| Typy Pythona | `uv run --locked mypy --strict` | — |
| Format C++ | `make lint` (clang-format `--dry-run --Werror`, styl bazowy Google, `.clang-format`) | `docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/src -w /src gateway-cpp-dev:local clang-format -i <pliki>` |
| Analiza statyczna C++ | clang-tidy w `make lint` (`.clang-tidy`) | popraw kod |
| JS panelu | `uv run --locked python tools/check_panel_js.py`, `make panel-js` | popraw kod |

Nazwy według idiomu języka: `snake_case` w Pythonie, konwencje
`supla-device` w C++. Błąd lintera, formatera albo typów blokuje zmianę.

<!-- section: coverage -->
## Progi pokrycia

- Python: co najmniej 80% pokrycia liniami całego pakietu `gateway` i osobno
  co najmniej 80% dla `gateway/panel/*` (`make cov-python`).
- C++: co najmniej 80% pokrycia liniami `supla/src` (`make cov-cpp`, gcovr).
- JavaScript: bez progu liniowego; każdy moduł z logiką ma testy
  `node --test`.
- Dostępność: zero znalezisk axe-core `critical` ani `serious` (WCAG 2.1
  A/AA) w `make panel-browser`.

Nigdy nie obniżaj progu, nie pomijaj testu i nie osłabiaj kontroli, żeby
krok przeszedł.

<!-- section: not-verified -->
## `GATEWAY_CHECK_NOT_VERIFIED`

```bash
GATEWAY_CHECK_NOT_VERIFIED="panel-js panel-browser" make check
```

To pomija dwa cele, które potrzebują kontenerów narzędzi panelu, wypisuje
`NOT VERIFIED: ...` i kończy `make check` kodem 1. Wolno podać tylko
`panel-js` i `panel-browser`. Taki przebieg nigdy nie jest zielonym
`make check`, a CI nigdy nie ustawia tej zmiennej. Używaj jej tylko wtedy,
gdy kontenery nie mogą działać na Twojej maszynie, i uruchom te dwa cele
przed commitem.

<!-- section: real-device -->
## Prawdziwy klimatyzator, gdy działa NAS

Większość pracy nie wymaga prawdziwego urządzenia: `make check`, testy
przeglądarki i lokalny kontener z `GATEWAY_TRANSPORT=fake` i własnym
`data/` dają cały panel. NAS trzymaj na tagu wydania (`GATEWAY_IMAGE_TAG`),
nigdy na `dev`.

Klimatyzator Tuya przyjmuje jedno połączenie lokalne naraz, więc do sesji
capture albo bramki testowej na prawdziwym urządzeniu NAS musi je najpierw
zwolnić. Robi to `tools/dev-takeover.sh`, który na końcu oddaje urządzenie,
także po Ctrl+C albo błędzie:

```bash
tools/dev-takeover.sh api --nas http://192.0.2.20:8080 --device test-ac-1 -- docker compose up
```

`api` wstrzymuje na NAS-ie tylko to urządzenie (od 0.1.15; S7 „Wstrzymanie
połączenia”), odnawia wstrzymanie, póki polecenie działa, i kończy je na
końcu. Gdy ten komputer zniknie, NAS połączy się sam po `--minutes`
(domyślnie 30). Hasło panelu pochodzi z `NAS_PANEL_PASSWORD` albo skrypt o
nie pyta. Starsza bramka: `tools/dev-takeover.sh ssh --host user@nas`
zatrzymuje i uruchamia cały kontener. Bez polecenia skrypt czeka na Enter.

Lokalna bramka nie może używać `data/supla/identity` z NAS-a: kopia
sprawia, że SUPLA widzi jedno urządzenie dwa razy. Z własnym `data/` jest
drugim urządzeniem w SUPLA Cloud; zostaw lokalnie puste `SUPLA_SERVER`,
gdy nie testujesz SUPLI.

<!-- section: flaky -->
## Niestabilne testy

- `tests/core/test_integration.py::test_eight_devices_from_two_files_without_blocking_the_loop`
  mierzy opóźnienie pętli przy 8 urządzeniach i bywał wrażliwy na czas przy
  obciążonym hoście; został ustabilizowany (commit `45c2aa2`). Jeśli raz
  zawiedzie pod obciążeniem, uruchom go osobno, zanim zaczniesz szukać
  błędu.
- Testy end-to-end uruchamiają prawdziwe kontenery; pozostałość po
  przerwanym przebiegu może je wywrócić. Sprawdź `docker ps -a` i usuń
  kontenery, które nazywa test.
- Krok zasobów (10) zależy od obciążenia hosta i tylko raportuje.

<!-- section: commits -->
## Commity i stan projektu

- Jedna gałąź integracyjna `main`. Do publikacji repozytorium zmiany trafiają
  do `main` bezpośrednim pushem, a CI uruchamia się po pushu. Po publikacji
  wyłącznie przez pull requesty na GitHubie z zielonym CI.
- Opis commita: `<obszar albo jednostka>: <co się zmieniło>`, np.
  `supla: domyślne nazwy kanałów (nazwa urządzenia i funkcja) przez initial caption`;
  ostatnie opisy są po polsku.
- Przed każdym commitem uruchom `make check` (albo przynajmniej polecenia
  dla tego, co zmieniasz, zob. `docs/dev/how-to.pl.md`).
- Na koniec jednostki AI-DLC lub przed wydaniem (nie przy codziennych
  zmianach) zaktualizuj `PROJECT_STATUS.md` (ukończone
  elementy, polecenia i wyniki, ograniczenia, `UNVERIFIED`,
  `REQUIRES_PHYSICAL_DEVICE`, następny etap) i przygotuj podsumowanie A–G
  według szablonu na końcu tego pliku, potem commit.
- Nigdy nie commituj `.env`, `config/gateway.yaml`, `data/`, `helpers/` ani
  plików z prawdziwymi kluczami, identyfikatorami czy adresami.
