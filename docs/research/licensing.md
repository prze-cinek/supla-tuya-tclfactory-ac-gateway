# Analiza licencji (Faza 1)

> **Zastrzeżenie.** Ten dokument jest techniczną analizą zgodności licencji
> przygotowaną na potrzeby projektu hobbystycznego. Nie jest poradą prawną.
> W razie wątpliwości przed dystrybucją obrazu albo binarki należy zapytać
> prawnika.

Etykiety: `FACT` (ze źródłem), `UNVERIFIED`, `HYPOTHESIS`,
`REQUIRES_PHYSICAL_DEVICE`. Stan na 2026-12-10, sekcje 1, 3–5 i 9
przejrzane 2026-12-28 (obraz jest publiczny na ghcr.io).

## 1. Kod własny

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 1.1 | Kod własny repozytorium (Python w `gateway/`, `tools/`, `tests/` i pliki C++ w `supla/`) jest na licencji MIT. | FACT | `LICENSE` |
| 1.2 | MIT nie obejmuje komponentów zewnętrznych (np. submodułu `third_party/supla-device`); każdy zachowuje własną licencję. | FACT | `LICENSE`, ostatni akapit; `THIRD_PARTY_NOTICES.md` |
| 1.3 | Projektu nie deklarujemy w całości jako MIT: binarka procesu SUPLA i obraz Docker podlegają też licencjom zależności (sekcje 2 i 5). | FACT | wniosek z sekcji 2 i 5; wymóg z opisu projektu („Nie deklaruj całego projektu automatycznie jako MIT”) |

## 2. `supla-device`

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 2.1 | Plik `LICENSE` w `supla-device` to GNU GPL wersja 2 (czerwiec 1991). README mówi „licensed under the GNU GPL v2”. | FACT | `third_party/supla-device/LICENSE`; `README.md`, sekcja „License” (tag `v26.12`) |
| 2.2 | Pliki źródłowe mają nagłówek `SPDX-License-Identifier: GPL-2.0-or-later` (1156 plików C/C++ i 20 innych w `src/` i `extras/`). | FACT | `grep -rh SPDX-License-Identifier src extras` w submodule, tag `v26.12` |
| 2.3 | GitHub rozpoznaje licencję repozytorium jako `GPL-2.0`. | FACT | GitHub API `repos/SUPLA/supla-device` |
| 2.4 | Przy rozbieżności 2.1 i 2.2 przyjmujemy, że kod jest dostępny na GPL-2.0-or-later, bo tak mówią nagłówki każdego pliku. | HYPOTHESIS | wniosek z 2.1–2.2; do potwierdzenia u autorów SUPLA, jeśli będzie miało znaczenie (patrz 4.3) |
| 2.5 | Biblioteka pobiera przy budowie przez `FetchContent`: `nlohmann/json` v3.12.0 (MIT), `cxxopts` v3.2.0 (MIT), `MQTT-C` v1.1.6 (MIT). | FACT | `third_party/supla-device/extras/porting/linux/SuplaLinux.cmake:30–47`; licencje: GitHub API dla każdego repozytorium |
| 2.6 | Biblioteka linkuje systemowe OpenSSL i `yaml-cpp`. OpenSSL 3.x jest na Apache-2.0, `yaml-cpp` na MIT. | FACT | `SuplaLinux.cmake` (`target_link_libraries`); GitHub API `openssl/openssl` (Apache-2.0), `jbeder/yaml-cpp` (MIT) |

## 3. Binarka procesu SUPLA (`supla-gateway`, część B)

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 3.1 | Binarka powstaje przez statyczne połączenie kodu własnego (MIT) z `supla-device` (GPL). Takie połączenie jest utworem zależnym od `supla-device`, więc całą binarkę rozpowszechnia się na warunkach GPL. MIT jest zgodna z GPL, więc kod własny może być jej częścią. | HYPOTHESIS | ogólnie przyjęta interpretacja GPL (FSF GPL FAQ, „linking”); nie porada prawna |
| 3.2 | Kto rozpowszechnia binarkę (także w obrazie Docker), musi udostępnić odpowiadający jej kod źródłowy: kod `supla/`, submoduł na przypiętym SHA, skrypty budowy (`CMakeLists.txt`, `Dockerfile`) i wersje zależności z `FetchContent`. | HYPOTHESIS | GPL-2.0, sekcja 3; nie porada prawna |
| 3.3 | Publiczne repozytorium GitHub z tagiem wersji, submodułem przypiętym do SHA i `Dockerfile` jest praktycznym sposobem spełnienia 3.2 dla obrazu z tym samym tagiem. | HYPOTHESIS | GPL-2.0 sekcja 3 wymaga dołączenia źródeł albo pisemnej oferty; GPL-3.0 sekcja 6(d) dopuszcza dostęp do źródeł z serwera. Tak działamy od pierwszego publicznego obrazu: tag `vX.Y.Z` jest chroniony przed zmianą i usunięciem, a etykiety obrazu podają adres repozytorium i commit. Od 0.1.36 wydanie na GitHubie ma też pełne archiwum źródeł z submodułami (`tools/release_source.py`), bo archiwum z GitHuba ich nie zawiera, a cudze repozytorium może zniknąć. |
| 3.4 | Obraz jest publiczny na ghcr.io, więc obowiązki z 3.2 obowiązują. Obraz zbudowany tylko dla siebie ich nie tworzy. | HYPOTHESIS | GPL-2.0, sekcja 0 (obowiązki dotyczą kopiowania i rozpowszechniania); nie porada prawna |

## 4. OpenSSL a GPL

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 4.1 | OpenSSL od wersji 3.0 jest na Apache-2.0. | FACT | GitHub API `openssl/openssl`; https://www.openssl.org/source/license.html |
| 4.2 | FSF uznaje Apache-2.0 za zgodną z GPL-3.0, ale nie z GPL-2.0-only. | FACT | https://www.gnu.org/licenses/license-list.html#apache2 |
| 4.3 | Binarka z `supla-device` (GPL-2.0-or-later) i OpenSSL 3 jest rozpowszechniana na GPL-3.0-or-later (decyzja 2026-12-28; README, `LICENSE`, etykieta obrazu), co rozwiązuje konflikt z 4.2. Gdyby kod był tylko GPL-2.0, trzeba by polegać na wyjątku dla bibliotek systemowych albo poprosić o wyjątek. | HYPOTHESIS | wniosek z 2.4, 4.1, 4.2; nie porada prawna |
| 4.4 | Biblioteki systemowe Debiana linkowane dynamicznie (`libssl3`, `libyaml-cpp`) mogą podlegać wyjątkowi GPL dla „system libraries”, jeśli nie są rozpowszechniane razem z binarką. W obrazie Docker są rozpowszechniane razem, więc ten wyjątek prawdopodobnie nie ma zastosowania. | HYPOTHESIS | GPL-2.0 sekcja 3, ostatni akapit; nie porada prawna |

## 5. Obraz Docker

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 5.1 | Obraz bazowy to Debian 12 (bookworm) `bookworm-slim`; digest sprawdzony 2026-12-10: `sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e`, `/etc/debian_version` = 12.15. Ostateczny digest przypnie `Dockerfile` w Step 23. | FACT | `docker buildx imagetools inspect debian:bookworm-slim`; uruchomienie obrazu |
| 5.2 | Pakiety Debiana mają różne licencje (m.in. GPL, LGPL, BSD, MIT); informacje są w `/usr/share/doc/<pakiet>/copyright` w obrazie, a źródła w archiwum Debiana. | FACT | Debian Policy Manual, rozdział 12.5 („Copyright information”) |
| 5.3 | Obraz zawiera trzy rodzaje komponentów: pakiety Debiana, środowisko Pythona z zależnościami z `uv.lock` oraz binarkę `supla-gateway` (sekcja 3). Obraz jako całość jest zbiorem („aggregate”) programów, a nie jednym utworem. | HYPOTHESIS | FSF GPL FAQ („mere aggregation”); nie porada prawna |
| 5.4 | Proces Pythona (`gateway run`, MIT) i proces SUPLA (GPL) to osobne programy komunikujące się przez Unix Domain Socket i JSON Lines (C3). Taka komunikacja zwykle nie czyni programu Pythona utworem zależnym od GPL, więc kod Pythona może pozostać na MIT. | HYPOTHESIS | FSF GPL FAQ („communicate at arm's length”, „pipes, sockets”); nie porada prawna |
| 5.5 | `LICENSE`, `THIRD_PARTY_NOTICES.md` i teksty z `LICENSES/` są w obrazie w `/usr/share/doc/supla-tuya-gateway/`. | FACT | `Dockerfile`; `tests/e2e/test_container.py` |

## 6. TinyTuya

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 6.1 | TinyTuya jest na licencji MIT; najnowsza wersja na PyPI w dniu analizy to 1.21.2. | FACT | GitHub API `repos/jasonacox/tinytuya` (MIT); https://pypi.org/pypi/tinytuya/json (`license_expression: MIT`) |
| 6.2 | TinyTuya nie jest jeszcze zależnością (pojawi się w U3), więc nie ma jej w `uv.lock` ani w `THIRD_PARTY_NOTICES.md`. Wiersz dojdzie razem z zależnością. | FACT | `uv.lock`; plan U3 w `unit-of-work.md` |
| 6.3 | MIT TinyTuya jest zgodna z MIT kodu własnego i nie wpływa na licencję procesu Pythona. | FACT | tekst licencji MIT (brak warunków poza zachowaniem informacji o prawach autorskich) |

## 7. Pozostałe zależności Pythona

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 7.1 | Zależności uruchomieniowe (trafiają do obrazu): `pyyaml` 6.0.4, `jsonschema` 4.26.0, `jsonschema-specifications`, `referencing`, `rpds-py`, `attrs` (wszystkie MIT) i `typing-extensions` (PSF-2.0). | FACT | `uv tree --no-dev`; metadane pakietów (`License-Expression` / klasyfikatory) w `THIRD_PARTY_NOTICES.md` |
| 7.2 | Zależności deweloperskie (pytest, mypy, ruff, pip-audit i ich zależności) nie trafiają do obrazu, więc nie są rozpowszechniane. Ich licencje (MIT, Apache-2.0, BSD, MPL-2.0, PSF-2.0) są wymienione w `THIRD_PARTY_NOTICES.md`. | FACT | `THIRD_PARTY_NOTICES.md`; obraz instaluje tylko zależności uruchomieniowe (plan Step 23) |
| 7.3 | `certifi` i `pathspec` są na MPL-2.0 (licencja z obowiązkami na poziomie pliku); jako narzędzia deweloperskie nie są rozpowszechniane. | FACT | metadane pakietów; `THIRD_PARTY_NOTICES.md` |
| 7.4 | Licencje w `THIRD_PARTY_NOTICES.md` pochodzą z metadanych pakietów i nie były porównane z plikami licencji w każdym pakiecie. | UNVERIFIED | do sprawdzenia przed publikacją |

## 8. Narzędzia w kontenerach i w testach

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 8.1 | gitleaks (MIT) i OSV-Scanner (Apache-2.0) działają jako osobne kontenery w `make check`; nie są częścią obrazu bramki. | FACT | `Makefile`; licencje z GitHub API |
| 8.2 | GoogleTest (BSD-3-Clause), planowany w Step 21 do testów C++, nie trafia do obrazu uruchomieniowego. | FACT | GitHub API `google/googletest`; plan Step 21, Step 23 (etap `runtime` bez narzędzi budowy) |

## 9. Teksty licencji

`LICENSES/` zawiera teksty licencji komponentów binarki i obrazu:
`GPL-3.0-or-later.txt` (binarka `supla-gateway` jako całość),
`GPL-2.0-or-later.txt` (z `supla-device`), `MIT.txt` (kod własny i zależności
MIT), `Apache-2.0.txt` (OpenSSL i pakiety Pythona) oraz teksty pozostałych
pakietów, wymienione w `THIRD_PARTY_NOTICES.md`.
