# Przepisy na typowe zmiany

Przepisy krok po kroku na typowe zmiany. Każde polecenie uruchamiasz z
katalogu głównego repozytorium. Przed
commitem uruchom `make check` (zob. `docs/dev/development.pl.md`). Wersja
angielska to `docs/dev/how-to.md` i ma te same sekcje.

<!-- section: profile -->
## Dodanie albo zmiana profilu urządzenia

1. **Zbierz dowody.** Przeprowadź sesje capture na prawdziwym urządzeniu
   (`gateway capture` albo ekran S6 panelu, zob.
   `docs/user/device-discovery-and-capture.pl.md`), potem
   `make diagnostics-export`. Zanonimizowane pliki trafiają do
   `build/diagnostics/` (pomijany przez git).
2. **Propozycja.**

   ```bash
   uv run --locked gateway propose-profile --capture build/diagnostics/capture-*.json --profile-id AC-like-Mine
   ```

   `--schema <plik>` dodaje schemat urządzenia z Tuya Cloud. Trzymaj ten plik
   poza git (surowe dane z chmury nigdy nie trafiają do wersjonowanych
   plików). Dla istniejącego profilu `--base profiles/<id>.yaml` zamiast
   tego wypisuje, co mówią o nim sesje (także `capture --mode verify` i
   `--mode energy`), i zapisuje scaloną kopię do
   `data/diagnostics/proposal-<id>.yaml` (`profile_compare.py`).
3. **Popraw** `profiles/<id>.yaml` według
   `contracts/device-profile.schema.json` (typy `boolean`, `integer`, `enum`,
   `string`, `composite`; `boolean` z `mask: "0001"` to jeden bit DP, który
   trzyma napis szesnastkowy z flagami, a `profile.quiet_command` wskazuje
   bit wyciszający klimatyzator dla ustawienia panelu „ciche komendy”).
   Dowody każdej funkcji opisz w komentarzu na
   początku pliku, jak w `profiles/AC-like-Fresh.yaml`. Bez nazw marek w
   identyfikatorze i kluczach, bez identyfikatorów urządzeń, kluczy, adresów
   IP i MAC.
4. **Poziomy dowodu.** `confidence` poziom 3 `device_confirmed_change`
   (zmiana potwierdzona na urządzeniu), poziom 2 `device_schema` (w schemacie
   urządzenia i w odczycie), poziom 1 `device_read` (tylko odczyt, znaczenie
   `UNVERIFIED`, dopóki capture go nie pokaże). Wszystko inne (`hypothesis`,
   `unverified`, ...) nigdy nie jest zapisywalne. `hypothesis` (znaczenie z
   innego projektu) ma `hidden: true`; widoczny może zostać tylko czujnik do
   odczytu z `local_only: true`: kafel w panelu z etykietą „niepotwierdzona”,
   nigdy kanał SUPLA i nigdy liczony w dopasowaniu profilu.
5. **`writable: true` tylko z dowodem poziomu 1–3** oraz capture albo
   testem, które pokazały zmianę funkcji. Biblioteka profili odrzuca zapis
   dla innych poziomów.
6. **Sprawdzenie i testy.**

   ```bash
   uv run --locked gateway validate-profile profiles/AC-like-Mine.yaml
   make research-check
   uv run --locked pytest tests/test_profiles.py tests/core/test_profiles.py tests/core/test_composite_profiles.py tests/core/test_extra_channels.py -m "not browser" -q
   make repo
   ```

7. **Zaktualizuj** `docs/research/dps-evidence-table.md`: jeden wiersz na DP
   z typem, zakresem, wartością z odczytu, znaczeniem i poziomem dowodu oraz
   notatka `FACT` albo `UNVERIFIED` o sesji (data, źródło: pilot albo Smart
   Life). Uruchom ponownie `make research-check`. Dla `AC-like-Fresh`
   zaktualizuj też przypięte możliwości w `tests/test_profiles.py` i tabelę
   „Sprawdzone na prawdziwym urządzeniu” w `README.md` i `README.pl.md`; test
   porównuje ją z `confidence` i `physical_confirmation` każdej funkcji.
8. **Wdrożenie.** Profile są kopiowane do obrazu: `make image`, potem
   aktualizacja kontenera (`docs/user/operations.pl.md`). Nowa widoczna
   funkcja dostaje nowy kanał SUPLA przy następnym starcie (kolejny przepis).

<!-- section: channel -->
## Dodanie nowej funkcji albo kanału

1. **Profil.** Dodaj do profilu `features.<nazwa>` (snake_case, bez marki).
   Jej `type` wyznacza rodzaj kanału (`gateway/registry/channels.py`,
   `KIND_BY_TYPE`): `boolean` → `switch` (przekaźnik), `enum` i `composite` →
   `level` (suwak ściemniacza; wartość `off` to suwak wyłączony), `integer` →
   `measurement`, `string` → bez kanału.
2. **Przesunięcia są stałe.** W zakresie urządzenia: 0 HVAC, 1 termometr,
   2 `fan_speed`, 3 `swing`, `features.*` od 4 (najniższe nigdy nieużyte
   przesunięcie, nowe funkcje alfabetycznie). Numer nigdy nie zmienia rodzaju
   i nigdy nie jest usuwany; funkcja, która znika, zostaje jako kanał
   nieaktywny (ADR 0007). Zmiana nazwy funkcji tworzy więc nowy kanał. Przy
   domyślnym zakresie 16 mieści się 12 funkcji `features.*`.
3. **Adapter C++.** `supla/src/channel_adapters.cc` ma tabelę rodzajów
   `kAdapters` (rodzaj, opcjonalny filtr funkcji, typ i funkcja kanału
   SUPLA, fabryka). `switch` i `level` działają dla każdej funkcji;
   `measurement` istnieje tylko dla `features.humidity_current`. Nowy pomiar
   (albo nowy rodzaj) wymaga tam wiersza i klasy adaptera, która implementuje
   `ExtraChannelPort` (`Bind`, `Apply`, `Read`, `SetOnline`, `SetCaption`) w
   `supla/src/channel_adapters.h`. Nowy rodzaj wymaga też
   `ExtraChannelKind` i `KIND_BY_TYPE` w Pythonie oraz wartości w enum
   `kind` w `contracts/bridge-v2.schema.json` (zmiana kontraktu, zob. niżej).
4. **Nazwa kanału.** `ChannelCaption` w `supla/src/channel_adapters.cc` daje
   domyślną nazwę `<nazwa urządzenia> - <etykieta>`. Dodaj polską etykietę do
   `kLabels`; bez niej etykietą jest nazwa funkcji bez `features.` i ze
   spacjami zamiast `_`.
5. **Panel.** Ekran urządzenia sam pokazuje każdą funkcję `features.*`.
   Dodaj `feature.<nazwa>` (i etykiety wartości, jeśli są) do obu plików
   `gateway/panel/static/i18n/pl.json` i `en.json` (rdzeń słownika).
6. **Testy.** Python: `tests/core/test_extra_channels.py`,
   `tests/core/test_channels_format3.py`; C++:
   `supla/tests/channel_adapters_test.cc` (cel `u6_tests`); potem
   `make cov-python cov-cpp` i `make e2e`.

<!-- section: panel-ui -->
## Zmiana interfejsu panelu

1. **Bez kroku budowania.** Edytuj bezpośrednio `gateway/panel/static/`:
   `index.html`, `css/app.css`, `js/` (ekrany w `js/screens/`, komponenty w
   `js/components/`, usługi w `js/services/`). Czysty JavaScript z typami
   JSDoc; sprawdza je `tsc --checkJs --strict`.
2. **CSP.** Panel wysyła `default-src 'self'`: bez `<script>` inline, bez
   atrybutów `style=`, bez obsługi `on*=`, bez `eval` i `new Function`.
3. **DOM.** Dane trafiają na stronę tylko przez `textContent` i
   `setAttribute` (pomocnik `h()` w `js/components/dom.js`); nigdy
   `innerHTML`, `outerHTML`, `insertAdjacentHTML` ani `document.write`.
   `tools/check_panel_js.py` (w `make lint`) pilnuje obu zasad.
4. **i18n.** Każdy nowy klucz tekstu trafia do polskiego i angielskiego. Rdzeń słownika
   `i18n/pl.json` / `i18n/en.json` ładuje się od razu i ma to, czego używają
   moduły ładowane na starcie (`app.js`, powłoka, ekrany Sterowanie,
   Status, logowanie i pomoc); teksty
   ekranu ładowanego leniwie trafiają do jego części
   `i18n/<język>/<część>.json` (np. `i18n/pl/capture.json`), wpisanej w
   `SCREEN_TEXTS` w `js/app.js` i ładowanej razem z modułem ekranu, żeby
   pierwsze ładowanie mieściło się w budżecie.
   `tests/panel_js/i18n.test.mjs` zawodzi przy brakującym albo pustym kluczu,
   kluczu w dwóch plikach albo kluczu użytym w module, którego nie ma w jego
   słownikach.
5. **Dostępność.** Etykiety dla każdej kontrolki, widoczny fokus, żadnej
   informacji przekazywanej tylko kolorem;
   `tests/panel_browser/test_accessibility.py` uruchamia axe-core (zero
   `critical`/`serious`).
6. **Komendy.** Panel steruje urządzeniami tylko przez API rdzenia, tak jak
   SUPLA, z potwierdzeniem; nigdy nie używa `raw_write`. Zachowaj limity w
   `gateway/panel/ratelimit.py`.
7. **Testy.**

   ```bash
   make panel-js
   make panel-browser
   uv run --locked pytest tests/panel tests/test_runtime_panel.py -m "not browser" -q
   ```

   Żeby obejrzeć panel ręcznie, zbuduj obraz i uruchom go w osobnym
   katalogu z `config/gateway.example.yaml` (symulowane urządzenie
   `test-sim`, profil `test-sim-ac`) i `GATEWAY_TRANSPORT=fake`.

<!-- section: panel-language -->
## Dodanie języka panelu

1. **Wiersz.** Dopisz język do `LANGUAGES` w
   `gateway/panel/static/js/services/languages.js`: kod, nazwa we własnym
   języku, ustawienia regionalne i `complete: false`.
2. **Teksty.** Skopiuj `gateway/panel/static/i18n/en.json` do `<kod>.json`,
   a pliki z `i18n/en/` do `i18n/<kod>/` i przetłumacz wartości. Kluczy i
   `{parametrów}` nie zmieniaj. Klucz albo cały plik części można pominąć:
   panel pokaże tekst angielski. Nie zostawiaj na później angielskiej kopii
   ani pustego tekstu, tylko pomiń klucz.
3. **Komplet.** Gdy wszystkie klucze są przetłumaczone, ustaw
   `complete: true`; panel nie ładuje wtedy tekstów angielskich, a testy
   wymagają każdego klucza. Późniejszy nowy klucz trzeba dodać także w tym
   języku albo wrócić do `false`.
4. **Sprawdzenie.** `make panel-js`, a potem obejrzyj każdy ekran przy 1280 i
   390 px: zwykle przeszkadzają długie słowa. Nagłówek ma przyciski dla
   najwyżej trzech języków, a dla większej liczby listę.

Poza zakresem: teksty poleceń w terminalu i sesji capture
(`gateway/diagnostics/messages.py`, angielski i polski; inne języki dostają
angielski) oraz pisma od prawej do lewej, których układ nie obsługuje.

<!-- section: contracts -->
## Zmiana kontraktu

Każda zmiana ma zachować zgodność wstecz: dodawaj opcjonalne pola albo nowe
typy wiadomości, nigdy nie zmieniaj nazwy, nie usuwaj i nie zmieniaj
znaczenia istniejących.

| Kontrakt | Pliki do zmiany | Testy |
|---|---|---|
| C3 most v2 | `contracts/bridge-v2.schema.json`, przypadek w `contracts/bridge-cases/*.jsonl`, `docs/ipc-protocol.md` i `.pl.md` (sekcja `msg-<typ>` dla nowego typu), `gateway/bridge.py`, `supla/src/bridge_client.*` | `tests/contract/`, `tests/core/test_bridge_v2.py`, `supla/tests/contract_cases_test.cc`, `make repo` |
| C4 API panelu | `contracts/panel-openapi.yaml` (wersja `"1"`), `gateway/panel/routes.py`, `gateway/panel/api.py`, `docs/panel.md` i `.pl.md` | `tests/panel/test_api.py`, `make panel-browser` |
| C5 gniazdo administracyjne | `gateway/admin/server.py` (żądania w opisie modułu, `v` 1), `gateway/diagnostics/client.py`, `gateway/cli.py` | `tests/core/test_admin_socket.py`, `tests/diagnostics/` |
| C7 API rdzenia | `gateway/core/` (addytywnie, jak rozszerzenia panelu E1–E9) | `tests/core/test_core_api.py`, `tests/core/test_core_panel_extensions.py` |

Obie strony C3 uruchamiają te same przypadki kontraktowe, więc przypadek
dodany dla Pythona jest sprawdzany też w C++. `tools/check_doc_sections.py`
wymaga przypadku kontraktowego i sekcji dokumentu dla każdego typu wiadomości
C3. Wersja 2 jest jedyną wersją mostu; zmiana niezgodna wstecz wymagałaby
ponownego rozpatrzenia ADR 0004.

<!-- section: dependency -->
## Dodanie zależności

1. **Python.** `uv add <pakiet>` (działanie) albo `uv add --dev <pakiet>`
   (testy i narzędzia). Commituj `pyproject.toml` i `uv.lock`.
2. **Licencje.** Dodaj wiersz do `THIRD_PARTY_NOTICES.md` z dokładną wersją
   z locka, licencją SPDX i źródłem; `tools/check_notices.py` (w
   `make deps`) bez niego zawodzi. Dla nowej licencji dodaj jej tekst do
   `LICENSES/` i sprawdź `docs/research/licensing.md` (binarka SUPLA przy
   rozpowszechnianiu podlega GPL-3.0-or-later).
3. **Obraz.** Pakiety działania są w `/app/`, które lista dozwolonych plików
   już obejmuje. Plik w innym miejscu wymaga linii w
   `tools/image-allowlist.txt`; `tools/check_image_files.py` (w `make image`)
   odrzuca każdy plik spoza listy i zawsze odrzuca klucze, `.env`, dane
   testowe i narzędzia deweloperskie. Pakiety `apt` w `Dockerfile` muszą mieć
   przypiętą wersję (`tools/check_dockerfile_pins.py`).
4. **Narzędzia panelu** (tylko do testów): `tools/panel-ci/package.json` i
   `package-lock.json` przez `npm` w `NODE_IMAGE`; wiersz licencji dla
   każdego pakietu. Pliki statyczne od dostawców są w `VENDORED.json` z
   SHA-256.
5. **Sprawdzenie:** `make deps audit image`.

<!-- section: submodule -->
## Podbicie submodułu supla-device

1. Przeczytaj zmiany w repozytorium źródłowym (tryby HVAC, API kanałów, port
   Linuksa).
2. Przestaw submoduł:

   ```bash
   git -C third_party/supla-device fetch --tags
   git -C third_party/supla-device checkout <nowy tag>
   ```

3. Zaktualizuj `third_party/supla-device.version` (`tag=` i `sha=`) i
   wiersz `supla-device` w `THIRD_PARTY_NOTICES.md`.
4. `git add third_party/supla-device third_party/supla-device.version THIRD_PARTY_NOTICES.md`.
5. Sprawdzenie: `make check-online`, `make deps`, `make test`, potem
   `make check` i `make test-slow`. Jeśli biblioteka dostanie tryby
   osuszania i wentylatora, zmień tylko `supla/src/mode_map.cc` (ograniczenie 1B w
   `docs/architecture.pl.md`).

<!-- section: release -->
## Wydanie obrazu

1. `make check` jest zielone na czystym drzewie, CI na `main` jest zielone.
2. `version` w `pyproject.toml` i sekcja `## [X.Y.Z]` w `CHANGELOG.md`
   opisują wydanie (format danych, kanały SUPLA, powrót).
3. Oznacz commit na `main` tagiem i wypchnij tag:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

4. `.github/workflows/release.yml` najpierw uruchamia kontrole i testy
   przeglądarkowe z `ci.yml`, potem sprawdza, czy tag zgadza się z wersją,
   jest na `main` i ma sekcję w changelogu. Obrazy amd64 i arm64 powstają
   bez cache, każdy na maszynie o tej architekturze, przechodzą `make e2e`
   i trafiają pod `:0.1.0-amd64` i `:0.1.0-arm64`. Gdy oba przejdą,
   `ghcr.io/prze-cinek/supla-tuya-tclfactory-ac-gateway:0.1.0` i `:latest` łączą je.
   Potem `tools/prune_images.py` usuwa wszystko poza czterema najnowszymi
   wydaniami, a `tools/release_source.py` pakuje źródła z submodułami; job
   `source` dodaje je, z sekcją changelogu, do wydania na GitHubie.
   Podsumowanie joba pokazuje digest.
   `.github/workflows/download-stats.yml` działa niezależnie od wydań: raz
   dziennie `tools/download_stats.py` dopisuje pobrania z zakończonych dni na
   gałęzi `stats` (`downloads.csv`, wykres i README; otwórz tę gałąź na
   GitHubie, żeby je zobaczyć). Sam GitHub pokazuje tylko ostatnie 30 dni.
   Zadanie można uruchomić ręcznie na stronie Actions; GitHub może je wyłączyć
   po 60 dniach bez aktywności w repozytorium.
5. Tylko za pierwszym razem: na GitHubie, w ustawieniach pakietu, zmień
   widoczność pakietu na publiczną (nowy pakiet jest prywatny).

Bez publikacji `make image-export` nadal zapisuje
`dist/gateway-<sha>.tar.gz` do ręcznego skopiowania na NAS. Zawiera tylko
architekturę maszyny, na której powstał.
