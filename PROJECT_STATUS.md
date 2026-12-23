# Stan projektu

Bramka SUPLA dla klimatyzatorów opartych na Tuya (lokalnie przez Tuya LAN,
bez chmury w normalnej pracy). Ten plik jest aktualizowany po każdej fazie
(FR12.1, BR8.2). Każdy wpis fazy ma te same sekcje: ukończone elementy,
polecenia i testy, wyniki, ograniczenia, `UNVERIFIED`,
`REQUIRES_PHYSICAL_DEVICE` i następny etap. Po każdej fazie powstaje też
podsumowanie A–G według szablonu na końcu pliku.

Ścieżki `aidlc/...` w tym pliku i w ADR prowadzą do lokalnego zapisu AI-DLC,
który nie jest częścią repozytorium (ignoruje go `.gitignore`).

Oznaczenia w dokumentach badawczych i ADR:

- `FACT`: potwierdzone źródłem (plik i tag albo link).
- `UNVERIFIED`: nie udało się potwierdzić ze źródeł.
- `HYPOTHESIS`: przypuszczenie do sprawdzenia.
- `REQUIRES_PHYSICAL_DEVICE`: da się potwierdzić tylko na fizycznym urządzeniu.

| Faza | Stan | Commit |
|---|---|---|
| Faza 0: szkielet repozytorium, narzędzia, CI | ukończona | `phase-0: repository skeleton, tooling and CI` |
| Faza 1: badania SUPLA i Z2S, licencje, ADR 0001 i 0002 | ukończona, ADR przyjęte przez autora | `phase-1: SUPLA and Z2S research, licensing, ADR 0001 and 0002` |
| Przygotowanie części B (Step 11a) | ukończone | `skeleton-prep: pinned C++ dependencies, typing stubs, range size 16` |
| Walking skeleton (część B jednostki U1) | ukończony lokalnie; pierwszy `make e2e-cloud` autora 2026-12-11 | `skeleton: end-to-end slice with fake transport and SUPLA app` |
| Poprawki szkieletu po teście w SUPLA Cloud i recenzji kodu (Step 26) | ukończone lokalnie; ponowny `make e2e-cloud` czeka na autora | `skeleton-fixes: main thermometer channel, stable subdevice ids, review follow-ups` |
| Faza 5: rdzeń Pythona (jednostka U4 `u4-core-runtime`) | ukończona lokalnie; `make check` zielone | `u4-core-runtime: core runtime with registry, secret store, profiles, state sync, observability and admin socket` |
| Fazy 2 i 4: transport Tuya LAN, badania i diagnostyka (jednostka U3 `u3-tuya-research-diagnostics`) | ukończone lokalnie; `make check` zielone; sesja P1 wykonana 2026-12-13 (profil `AC-like-Fresh`), P2 czeka na autora | `u3-tuya-research-diagnostics` |
| Fazy 3 i 7: kontrakt mostu v2, kanały dodatkowe, dokumenty i ADR 0003–0007 (jednostka U5 `u5-bridge-contract`) | ukończone lokalnie; `make check` zielone | `u5-bridge-contract` (`e828def`, `88a898b`) |
| Faza 6: pełny proces SUPLA (jednostka U6 `u6-supla-gateway`) | ukończona lokalnie; `make check` zielone; przegląd kodu READY; sesja P1 wykonana 2026-12-13 (profil `AC-like-Fresh`), P2 czeka na autora | `u6-supla-gateway` (`d6b5429`) |
| Faza 7: lokalny panel webowy (jednostka U7 `u7-local-panel`) | ukończona lokalnie; `make check` zielone; sesja P1 wykonana 2026-12-13 (profil `AC-like-Fresh`), P2 czeka na autora | `u7-local-panel` (`a9b0d33`) |
| Fazy 8 i 9 w wersji odchudzonej: pakowanie i wydanie (jednostka U8 `u8-packaging-release`, poza workflow AI-DLC) | ukończone; repozytorium publiczne; wydanie 0.1.0 przez `release.yml` do ghcr.io (linux/amd64); SBOM i skan obrazu w CI nadal poza zakresem | `u8-packaging-release` |
| Poprawki P1 po audycie z 2026-12-17 (poza workflow AI-DLC) | ukończone; wydanie 0.1.1; `make check` zielone; zapis funkcji innych niż `power` nadal `REQUIRES_PHYSICAL_DEVICE` | `fix: poprawki P1 po audycie` (v0.1.1) |
| Prowadzący kreator capture (poza workflow AI-DLC) | ukończony; `make check` zielone; sesja na urządzeniu czeka na autora | wydanie 0.1.2 (v0.1.2) |
| Tryby diagnostyki: weryfikacja, energia, `--base` (poza workflow AI-DLC) | ukończone; `make check` zielone; sesje na urządzeniu czekają na autora | wydanie 0.1.2 (v0.1.2) |
| Poprawki trybu energii i nowy wygląd panelu (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 909, 94 %; C++ 161/161; panel JS 53; przeglądarka 18; e2e 23) | wydanie 0.1.3 (v0.1.3) |
| Nowe kafle i widok szczegółów, tłumaczenia wartości (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 909; C++ 161/161; panel JS 56; przeglądarka 18; e2e 23) | wydanie 0.1.4 (v0.1.4) |
| Podgląd harmonogramu SUPLA, szybszy `make check` (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 935; C++ 166/166; panel JS 59; przeglądarka 18; e2e 23) | wydanie 0.1.5 (v0.1.5) |
| Historia temperatury, kreator „Nowe urządzenie”, szybki start (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 965, 94 %; C++ 166/166; panel JS 65; przeglądarka 18; e2e 23) | wydanie 0.1.6 (v0.1.6) |
| Stan urządzenia, dziennik, paczka dla zgłoszenia (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 980, 94 %; C++ 166/166; panel JS 66; przeglądarka 18; e2e 23) | wydanie 0.1.7 (v0.1.7) |
| Nazwa i zdjęcie klimatyzatora, nowa Diagnostyka, uzupełnione testy (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1089, 95 %; C++ 166/166; panel JS 78; przeglądarka 23; e2e 23) | wydanie 0.1.8 (v0.1.8) |
| Zdjęcie jako kafel w S3, kolumna Ustawienia w S7 (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1089, 95 %; C++ 166/166; panel JS 78; przeglądarka 23; e2e 23) | wydanie 0.1.9 (v0.1.9) |
| Profil Teta z sesji capture T1, krok temperatury 1 °C (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1099, 95 %; C++ 166/166; panel JS 78; przeglądarka 23; e2e 23) | wydanie 0.1.10 (v0.1.10) |
| Kopia zapasowa, wykrywanie zmiany DP, kanały SUPLA z panelu, nowe kroki kreatora (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1156, 95 %; C++ 166/166; panel JS 83; przeglądarka 26; e2e 23) | wydanie 0.1.11 (v0.1.11) |
| Zmiana DP bez fałszywych alarmów, błąd strumienia, porządek w S5 i S7, steering wyglądu panelu (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1160, 95 %; C++ 166/166; panel JS 83; przeglądarka 26; e2e 23) | wydanie 0.1.12 (v0.1.12) |
| Hipotezy z tuya-local w profilach, krok „tryb snu”, karta „Hipotezy do potwierdzenia” (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1168, 95 %; C++ 166/166; panel JS 84; przeglądarka 27; e2e 23) | wydanie 0.1.13 (v0.1.13) |
| Wolne miejsca na kanały SUPLA w S7, pełny zakres w „Ostatnich błędach”, potwierdzone hipotezy jako `local_only` (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1175, 95 %; C++ 166/166; panel JS 84; przeglądarka 28; e2e 23) | wydanie 0.1.14 (v0.1.14) |
| Wstrzymanie połączenia z urządzeniem w S7, skrypt `tools/dev-takeover.sh` do testów obok NAS-a (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1182, 95 %; C++ 166/166; panel JS 84; przeglądarka 29; e2e 23) | wydanie 0.1.15 (v0.1.15) |
| Tryb TV panelu (`#/tv`), słowniki panelu ładowane razem z ekranem (poza workflow AI-DLC) | ukończone; `make check` zielone po powtórce niestabilnego testu przeglądarki (Python 1182, 95 %; C++ 166/166; panel JS 93; przeglądarka 30; e2e 23) | wydanie 0.1.16 (v0.1.16) |
| Zapisy profili Fresh i Teta potwierdzone na urządzeniach (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1182, 95 %; C++ 166/166; panel JS 93; przeglądarka 30; e2e 23) | wydanie 0.1.17 (v0.1.17) |
| Bity flag w profilach (`mask`), eco i tryb snu Fresha, ciche komendy w S7, etykieta „niepotwierdzona” tylko poniżej poziomu 1 (poza workflow AI-DLC) | ukończone; `make check` zielone (Python 1200, 95 %; C++ 166/166; panel JS 93; przeglądarka 32; e2e 23) | wydanie 0.1.18 (v0.1.18) |
| Podświetlenie, UV i łagodny nawiew Fresha, czujniki z tuya-local jako odczyty niepotwierdzone, nowe kroki kreatora capture (poza workflow AI-DLC) | ukończone; testy zielone (Python 1201; C++ 166/166; panel JS 93; przeglądarka 32; e2e 23) | wydanie 0.1.19 (v0.1.19) |
| Czujniki Tety z tuya-local jako odczyty niepotwierdzone (poza workflow AI-DLC) | ukończone; testy zielone (Python 1201; panel JS 93; przeglądarka 32) | wydanie 0.1.20 (v0.1.20) |
| Wersja bramki w nagłówku panelu (poza workflow AI-DLC) | ukończone; testy zielone (panel JS 94; przeglądarka 32) | wydanie 0.1.21 (v0.1.21) |
| Osobna karta „Odczyty” na ekranie urządzenia (poza workflow AI-DLC) | ukończone; testy zielone (panel JS 95; przeglądarka 32) | wydanie 0.1.22 (v0.1.22) |
| Ochrona przed pleśnią i łagodny nawiew Tety z sesji capture 2026-12-21 (poza workflow AI-DLC) | ukończone; testy zielone (Python 1201; C++ 166/166; panel JS 95; przeglądarka 32) | wydanie 0.1.23 (v0.1.23) |
| Poprawki po przeglądzie projektu: restart SUPLI, harmonogram, odliczanie, połączenie, healthcheck; stałe miejsca funkcji w panelu (poza workflow AI-DLC) | ukończone; testy zielone (Python 1214; C++ 176/176; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.24 (v0.1.24) |
| Dalsze poprawki po przeglądzie: jednoczesne zmiany urządzeń, historia przy pełnym dysku, długie logi SUPLI, DNS rebinding (poza workflow AI-DLC) | ukończone; testy zielone (Python 1239; C++ 176/176; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.25 (v0.1.25) |
| Trzecia grupa poprawek po przeglądzie: kopie zapasowe, brak `identity`, zegar historii, DXF, podgląd na żywo, wydania po kontrolach (poza workflow AI-DLC) | ukończone; testy zielone (Python 1254; C++ 178/178; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.26 (v0.1.26) |
| Obraz arm64 i zrzuty panelu w README (poza workflow AI-DLC) | ukończone; testy zielone (Python 1255; C++ 178/178; panel JS 97; przeglądarka 34; kontener 23 na amd64 i 23 na arm64 w GitHub Actions) | wydanie 0.1.27 (v0.1.27) |
| Zakres temperatur w SUPLI z profilu, szukanie urządzeń 3.5, sprzątanie obrazów na ghcr.io (poza workflow AI-DLC) | ukończone; testy zielone (Python 1270; C++ 182/182; panel JS 97; przeglądarka 34; kontener 23) | wydanie 0.1.28 (v0.1.28) |
| Informacja o nowej wersji w panelu i w SUPLA Cloud (poza workflow AI-DLC) | ukończone; testy zielone (Python 1292; C++ 190/190; panel JS 97; przeglądarka 40; kontener 23) | wydanie 0.1.29 (v0.1.29) |
| Ciche komendy Tety, plan: termometr z pokoju i SupLAN (poza workflow AI-DLC) | ukończone; testy zielone (Python 1293; C++ 190/190; panel JS 97; przeglądarka 40; kontener 23) | wydanie 0.1.30 (v0.1.30) |
| Położenie żaluzji Fresha i Tety, rysunki w ustawieniach panelu, zdjęcie wyłączonego klimatyzatora (poza workflow AI-DLC) | ukończone; testy zielone (Python 1305; C++ 190/190; panel JS 99; przeglądarka 40; kontener 23) | wydanie 0.1.31 (v0.1.31) |
| Panel: łagodna zmiana zdjęcia i odświeżanie po aktualizacji bramki (poza workflow AI-DLC) | ukończone; testy zielone (Python 1305; C++ 190/190; panel JS 100; przeglądarka 41; kontener 23) | wydanie 0.1.32 (v0.1.32) |
| Ustawienia przy wyłączonym klimatyzatorze czekają na jego włączenie (poza workflow AI-DLC) | ukończone; testy zielone (Python 1325; C++ 190/190; panel JS 102; przeglądarka 42; kontener 23); na urządzeniach niesprawdzone | wydanie 0.1.33 (v0.1.33) |
| Panel: nowy język to pliki tekstów i jeden wiersz (poza workflow AI-DLC) | ukończone; testy zielone (Python 1326; C++ 190/190; panel JS 103; przeglądarka 43; kontener 23) | wydanie 0.1.34 (v0.1.34) |
| Energia Tety: kafel i wykres; nazwy znanych DP; bez fałszywego ostrzeżenia o DP (poza workflow AI-DLC) | ukończone; testy zielone (Python 1342; C++ 190/190; panel JS 105; przeglądarka 44; kontener 23) | wydanie 0.1.35 (v0.1.35) |

---

## Faza 0: szkielet repozytorium, narzędzia i CI

### Ukończone elementy

- Gałąź `main` (przemianowana z `master` przed pierwszym commitem) i sekcja
  projektu w `.gitignore` z `helpers/`, `.env`, `/data/`, `/dist/`, `/build/`,
  `.venv/`, `__pycache__/`, `.coverage`, `coverage*.xml`, `*.key`, `*.pem`.
  Katalogi `data`, `dist` i `build` są zakotwiczone w katalogu głównym, bo
  wzorzec `data/` ukrywałby też `.kiro/tools/data/` (graf etapów AI-DLC).
- `pyproject.toml` (Python `>=3.12,<3.13`, pakiet `gateway`, polecenie
  `gateway`), `uv.lock` z hashami (50 pakietów), konfiguracja Ruff, mypy
  `strict`, pytest (`asyncio_mode = auto`) i coverage z progiem 80.
- `gateway/__init__.py` (wersja pakietu) i `gateway/cli.py` (na razie tylko
  `gateway --version`; `run` i `health` dochodzą w części B).
- `.clang-format` (Google), `.clang-tidy`, `.editorconfig`, `.dockerignore`,
  `LICENSE` (MIT dla kodu własnego).
- Narzędzia kontroli w `tools/`: nazwy marek w identyfikatorach,
  `helpers/` poza git (także w historii), przypięcie submodułu
  `supla-device`, zgodność `THIRD_PARTY_NOTICES.md` z `uv.lock`, polityka
  podatności (pip-audit i OSV-Scanner), przypięcie akcji CI do SHA,
  przypięcie obrazów i pakietów `apt` w `Dockerfile`.
- `tools/forbidden-identifiers.txt` i `tools/image-allowlist.txt`.
- `.gitleaks.toml` z regułami dla 16-znakowych kluczy w kontekście
  `local_key`, `localKey` i `key` w JSON i YAML.
- `Makefile` z celami `check`, `check-online`, `repo`, `lint`, `typecheck`,
  `deps`, `secrets`, `audit`, `test`, `cov-python`, `cov-cpp`, `image`,
  `image-export`, `e2e`, `e2e-cloud`, `backup-data`, `restore-data`.
- `.github/workflows/ci.yml` z zadaniami `checks` i `image-e2e`, akcje
  przypięte do pełnego SHA, uprawnienia `contents: read`.
- `SECURITY.md` z zasadami dla sekretów i sekcją
  „Known vulnerabilities without a fix”.
- `THIRD_PARTY_NOTICES.md` w pierwszej wersji (wszystkie pakiety z
  `uv.lock` oraz gitleaks i OSV-Scanner); Faza 1 uzupełnia go o
  `supla-device`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 z `cicd-pipeline.md` po kolei |
| `uv run pytest tests/test_package.py tests/test_tools.py` | testy pakietu i narzędzi kontroli |
| `make secrets` | gitleaks na historii i zmianach w indeksie |
| `make audit` | pip-audit i OSV-Scanner według polityki SD7 |
| `make check-online` | tag `supla-device` w repozytorium źródłowym |

### Wyniki

- `make check`: zielone. Kroki 1–7 wykonane, kroki 8 (obraz) i 9 (test
  end-to-end) wypisują „not yet available”, bo powstają w części B.
- Testy Pythona: 36 testów, wszystkie przechodzą. Pokrycie pakietu
  `gateway`: 100% linii (18 instrukcji).
- Pokrycie C++: brak źródeł C++, krok raportuje brak źródeł i nie blokuje
  (BR9.3).
- gitleaks: brak wycieków w zmianach przed pierwszym commitem.
- pip-audit i OSV-Scanner: brak znanych podatności (OSV-Scanner przeczytał
  `uv.lock` z 50 pakietami).
- Wykluczenia z pokrycia: dwa miejsca z `# pragma: no cover` (dostawca:
  coverage.py 7.18, domyślny wzorzec wykluczeń). `gateway/__init__.py`:
  gałąź `PackageNotFoundError`, osiągalna tylko przy uruchomieniu z surowego
  checkoutu bez instalacji pakietu, czego `uv sync` nie dopuszcza.
  `gateway/cli.py`: blok `if __name__ == "__main__"`. Raport z
  `make cov-python` (`coverage-python.xml` i tabela w terminalu) pokazuje 4
  instrukcje w `__init__.py` i 14 w `cli.py`, czyli wykluczenia działają.

### Ograniczenia

- Workflow CI nie był jeszcze uruchomiony: repozytorium nie ma zdalnej kopii.
  Pierwsze uruchomienie zapiszemy tu po publikacji.
- W CI `clang-format`, `clang-tidy` i `gcovr` są instalowane z `apt` runnera
  bez przypiętych wersji (przypięcie wersji dotyczy `Dockerfile`, a nie
  maszyny CI). Lokalnie używane są wersje z hosta (`clang-format` 19.1.7).
- gitleaks i OSV-Scanner działają jako kontenery Docker przypięte do digestu,
  więc `make secrets` i `make audit` wymagają Dockera i (przy pierwszym
  uruchomieniu) sieci do pobrania obrazów. OSV-Scanner zawsze potrzebuje
  sieci do bazy podatności.
- Puste katalogi z planu (`supla/`, `contracts/`, `config/`, `security/`,
  `docs/next-steps/`) istnieją lokalnie, ale git ich nie śledzi, dopóki nie
  pojawią się w nich pliki.
- `backup-data` i `restore-data` używają obrazu bramki (`gateway:<tag>`), więc
  zadziałają po zbudowaniu obrazu w części B.

### UNVERIFIED

- Czas pełnego przebiegu CI z cache (cel: poniżej 20 min) nie jest znany do
  pierwszego uruchomienia CI.

### REQUIRES_PHYSICAL_DEVICE

- Brak w tej fazie.

### Następny etap

Faza 1: submoduł `supla-device`, badania SUPLA i Z2S, licencje, ADR 0001
(model urządzenia SUPLA) i ADR 0002 (język integracji z SUPLĄ).

---

## Faza 1: badania SUPLA i Z2S, licencje, ADR 0001 i 0002

### Ukończone elementy

- Submoduł `third_party/supla-device` przypięty do tagu `v26.12`
  (`1617de330c4f817887558d1abb4c9ae19451ea91`, najnowsze stabilne wydanie z
  obsługą Linuksa w dniu 2026-12-10) i plik
  `third_party/supla-device.version`.
- `docs/research/supla-device-analysis.md`: budowa na Linuksie, cykl życia,
  rejestracja i tożsamość, numeracja i limit kanałów, podurządzenia,
  logowanie.
- `docs/research/supla-hvac-model.md`: kanał HVAC, tryby, flagi i mapowanie
  `HvacState`.
- `docs/research/z2s-gateway-pattern.md`: wzorzec bramki z podurządzeniami
  (tylko inspiracja).
- `docs/research/licensing.md`, `LICENSES/` (`GPL-2.0-or-later.txt`,
  `MIT.txt`, `PSF-2.0.txt`), wiersz `supla-device` w
  `THIRD_PARTY_NOTICES.md`.
- `docs/adr/0001-supla-device-model.md`, `docs/adr/0002-supla-integration-language.md`,
  `docs/adr/index.md`.
- `docs/next-steps/part-b-plan-adjustments.md`: punkty do decyzji przed
  częścią B.

### Polecenia i testy

| Polecenie | Wynik |
|---|---|
| `make check` | zielone (kroki 1–7; 8 i 9 „not yet available”) |
| `make check-online` | zielone: tag `v26.12` w repozytorium SUPLA wskazuje zapisany SHA |
| `uv run pytest tests/test_package.py tests/test_tools.py` | 36 testów, wszystkie przechodzą |

### Wyniki

- Model SUPLA (ADR 0001, zaproponowany): jedno urządzenie SUPLA (bramka),
  każdy klimatyzator jako podurządzenie z ręcznie numerowanymi kanałami z
  trwałego zakresu; własny, atomowy magazyn GUID i AUTHKEY.
- Język (ADR 0002, zaproponowany): własna aplikacja C++17 na `supla-device`.
- Licencje: kod własny MIT; binarka procesu SUPLA podlega GPL przy
  rozpowszechnianiu; OpenSSL 3 wymaga skorzystania z „or later” (GPL-3.0).
  Szczegóły z etykietami w `licensing.md`.
- Pokrycie i testy bez zmian względem Fazy 0 (brak nowego kodu).

### Ograniczenia

- Repozytoria SUPLA Cloud, Core, Android, iOS i Docker nie były analizowane
  w tej fazie; prezentacja HVAC i podurządzeń w Cloud i aplikacjach jest
  `UNVERIFIED` i zostanie sprawdzona w `make e2e-cloud`.
- Dokumentacja `supla-device` przeczytana w całości poza częściami
  niezwiązanymi z Linuksem i bramką (MQTT, Arduino, ESP-IDF, sieć
  mikrokontrolerów); lista w `supla-device-analysis.md`.
- OSV-Scanner widzi submoduł `supla-device`, ale nie znajduje w nim pakietów
  do sprawdzenia, więc audyt podatności nie obejmuje kodu C++ biblioteki.
- Z2S nie ma licencji, więc kod nie może być kopiowany.

### UNVERIFIED

- Prezentacja podurządzeń i kanału HVAC w Cloud i aplikacjach.
- Rejestracja kanału HVAC bez kanału termometru.
- Budowa własnej aplikacji C++ z submodułem bez zmian w bibliotece.
- Obsługa sygnałów i przechwytywanie logów w aplikacji opartej na porcie
  Linuksa (`HYPOTHESIS`).
- Licencje w `THIRD_PARTY_NOTICES.md` pochodzą z metadanych pakietów.

### REQUIRES_PHYSICAL_DEVICE

- Mapa DPS klimatyzatora, liczba dostępnych funkcji dodatkowych (wpływa na
  wielkość zakresu kanałów).

### Następny etap

Zatrzymanie. Część B (walking skeleton, plan Step 12–25) startuje dopiero po
zgodzie autora i decyzjach z `docs/next-steps/part-b-plan-adjustments.md`.
Faza 2 (TinyTuya, rodzina TCL, profile Tuya HVAC) według planu jednostek.

---

## Walking skeleton (część B jednostki U1)

Decyzja autora po podsumowaniu A–G Faz 0 i 1: „Start Part B with all
proposed adjustments and range size 16”
(`docs/next-steps/part-b-plan-adjustments.md`).

### Ukończone elementy

- **Przygotowanie (Step 11a):** submoduły `third_party/nlohmann-json`
  (v3.12.0), `third_party/cxxopts` (v3.2.0), `third_party/mqtt-c` (v1.1.6)
  i `third_party/googletest` (v1.18.0) przypięte do SHA tagów, każdy z plikiem
  `.version`; `tools/check_submodule.py` i `tools/check_notices.py`
  sprawdzają wszystkie submoduły; `types-jsonschema` w zależnościach
  deweloperskich; ADR 0001 i 0002 zaakceptowane; domyślna wielkość zakresu
  kanałów 16.
- **Kontrakty:** `contracts/gateway-config.schema.json` (C6 z
  `gateway.channels.range_size` i `gateway.shutdown_grace_s`,
  `additionalProperties: false` według SD3),
  `contracts/device-profile.schema.json` (C2 z `profile.test_only`),
  `contracts/bridge-v1.schema.json` (podzbiór C3).
- **Rdzeń w Pythonie (`gateway/`):** konfiguracja z walidacją per wpis i
  komunikatami bez wartości (`config.py`, `validation.py`), sekrety ze
  zmiennych i lista redagowania (`secrets_env.py`), stałe zakresy kanałów w
  `/data/channels.json` z zapisem atomowym (`registry.py`), interfejs C1 i
  `FakeTuyaTransport` (`transport/`), profile C2 i reguła zapisywalności
  (`profiles.py`, `profiles/test-sim-ac.yaml`), StateSync z potwierdzeniem,
  timeoutem, `superseded` i `duplicate` (`state.py`), most v0 na UDS
  (`bridge.py`), format logów i redagowanie (`logging_setup.py`), nadzorca
  procesu SUPLA, healthcheck i zatrzymanie (`runtime.py`), polecenia
  `gateway run` i `gateway health` (`cli.py`).
- **Proces SUPLA w C++ (`supla/`):** `supla-gateway` na `supla-device`
  v26.12 bez zmian w bibliotece. Klient mostu (`bridge_client`), własny
  magazyn GUID i AUTHKEY z zapisem atomowym (`identity_store`), kanał HVAC w
  pierwszym numerze zakresu z `SubDeviceId` z kolejności zakresów
  (`hvac_channel`), logika aplikacji i `supla_status` (`app`), połączenie z
  biblioteką (`supla_platform`), `main.cc` z `begin(27)`. Biblioteka loguje
  przez własną implementację `supla_vlog` (`log.cc`), więc jej linie, w tym
  `GUID: ...`, przechodzą przez filtr redagowania.
- **Obraz i uruchomienie:** `Dockerfile` (etapy `cpp-toolchain`, `cpp-dev`,
  `builder-cpp`, `builder-python`, `runtime`; obrazy z digestem, pakiety
  `apt` z wersją, użytkownik 10001, `tini`, `HEALTHCHECK`),
  `docker-compose.yml`, `config/gateway.example.yaml`, `.env.example`,
  `tools/image-allowlist.txt` i `tools/check_image_files.py` (lista plików
  obrazu, `/etc/` i `/var/` zawężone do plików pakietów Debiana i jawnej
  listy).
- **Testy:** 154 testy Pythona (jednostkowe i integracyjne), 43 testy C++
  (GoogleTest), 6 testów end-to-end w kontenerze
  (`tests/e2e/test_container.py`, testowy klient mostu
  `tests/e2e/bridge_test_client.py`), `tools/e2e_cloud.py` dla
  `make e2e-cloud`.
- **Dokumentacja:** `docs/next-steps/nas-deployment.md`,
  `docs/next-steps/supla-cloud-first-run.md`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 z `cicd-pipeline.md`, teraz wszystkie aktywne |
| `make cov-python` | 154 testy Pythona, próg pokrycia 80% |
| `make cov-cpp` | 43 testy C++ w kontenerze `cpp-dev`, `gcovr --fail-under-line 80` |
| `make image` | kontrola submodułów, budowa obrazu, lista plików obrazu, gitleaks na systemie plików obrazu |
| `make e2e` | kontener z `GATEWAY_TRANSPORT=fake`, scenariusze WF7, restarty z tym samym wolumenem, `docker stop -t 15` |
| `make check-online` | tagi wszystkich pięciu submodułów w repozytoriach źródłowych |
| `make e2e-cloud` | ręcznie przez autora: rejestracja w SUPLA Cloud i stała tożsamość |

### Wyniki

- `make check`: zielone, wszystkie 9 kroków (repozytorium, lint i format,
  typy, zależności, sekrety, podatności, testy z pokryciem, obraz, test
  end-to-end).
- Pokrycie Pythona: 96,06% (1666 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (777 z 875, `gcovr`, filtr
  `supla/src`, z `main.cc`; niepokryte są `main.cc` i `supla_platform.cc`,
  które wymagają działającej biblioteki z serwerem SUPLA).
- Test end-to-end: kontener `healthy` w kilka sekund (próg 30 s); komendy
  power i temperatury `confirmed`, czas od `command` do zapisu w
  symulatorze poniżej 1 s; `drop_writes` daje `timeout`, `mode` daje
  `rejected_unconfirmed_function` bez zapisu; zmiana zewnętrzna daje
  `state_update`; środowisko procesu SUPLA zawiera tylko zmienne z listy
  SD2; brak `SUPLA_EMAIL` albo `SUPLA_SERVER` daje w logu tylko nazwę
  zmiennej; testowe `local_key`, `device_id`, e-mail, GUID i AUTHKEY nie
  występują w ruchu mostu ani w logach; restart z tym samym wolumenem
  zachowuje skróty `channels.json` i pliku tożsamości; `docker stop -t 15`
  kończy oba procesy kodem 0.
- `make check-online`: zielone dla wszystkich pięciu submodułów.
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk.
- Wykluczenia z pokrycia: bez nowych `# pragma: no cover` w części B.

### Ograniczenia

- `make check` uruchamia narzędzia C++ (CMake, kompilator, `clang-format` 14,
  `clang-tidy` 14, `gcovr` 5.2) w etapie `cpp-dev` obrazu Debian bookworm, a
  nie na hoście: host nie ma `libssl-dev`, `libyaml-cpp-dev` ani `gcovr`.
  Dzięki temu lokalnie i w CI działają te same przypięte wersje. Workflow CI
  nie instaluje już tych narzędzi z `apt`.
- OSV-Scanner pomija katalog `third_party/nlohmann-json/docs`: to wymagania
  `mkdocs` dokumentacji tej biblioteki, nieużywane przy budowie ani w
  obrazie (znalazł w nich podatności pakietów `mkdocs-material`,
  `pymdown-extensions`, `certifi`, `idna`, `wheel`).
- Proces SUPLA tworzy kanały z pierwszego `snapshot`. Urządzenie dodane do
  `gateway.yaml` później wymaga restartu kontenera (`device_added` należy do
  U5 i U6).
- Urządzenie usunięte z `gateway.yaml` zachowuje zakres w `channels.json`,
  ale nie trafia do `snapshot`, więc proces SUPLA nie tworzy jego kanału.
  Zgodnie z dokumentacją `supla-device` usunięcie kanału może dać konflikt
  kanałów w Cloud; obsługa należy do U4 i U6.
- Bez obiektu konfiguracji `supla-device` (świadomie: tożsamość trzyma
  własny magazyn) ustawienia kanału HVAC z Cloud nie są zapisywane na
  wolumenie; po restarcie kanał bierze stan z mostu.
- Gdy komenda z SUPLI czeka na wynik, kolejna zmiana w aplikacji jest
  nadpisywana stanem potwierdzonym po wyniku (szkielet obsługuje jedną
  komendę na urządzenie naraz po stronie procesu SUPLA).
- Tryby `dry` i `fan` z profilu są w kanale SUPLA pokazywane jako
  chłodzenie (kanał nie ma włączonego wsparcia tych trybów; tryb jest w
  szkielecie tylko do odczytu).
- Test end-to-end łączy się z mostem jako druga sesja obok procesu SUPLA i
  steruje symulatorem przez gniazdo `/run/gateway/fake-control.sock`
  (0600), które istnieje tylko przy `GATEWAY_TRANSPORT=fake`.
- Workflow CI nadal nie był uruchomiony (brak zdalnego repozytorium).

### UNVERIFIED

- Rejestracja w SUPLA Cloud, prezentacja podurządzenia i kanału HVAC w
  Cloud i aplikacjach oraz sterowanie z aplikacji: wymaga `make e2e-cloud`
  z kontem autora (`docs/next-steps/supla-cloud-first-run.md`).
- Kanał HVAC bez kanału termometru: rejestruje się w bibliotece lokalnie,
  działanie w Cloud niesprawdzone.
- Mapowanie kodów statusu `supla-device` na `registration`: kody 25 i 33 na
  `rejected_device_removed`, 31 na `rejected_registration_disabled`
  (`HYPOTHESIS` do sprawdzenia z Cloud).
- Zachowanie biblioteki przy utracie połączenia z Cloud (ponowne łączenie):
  lokalnie widać ponawianie połączenia z nieosiągalnym serwerem, z Cloud
  niesprawdzone.
- `network_mode: host` w Docker Desktop na Windows; powiadomienia UGOS Pro o
  stanie `unhealthy`.
- Czas pełnego przebiegu CI z cache (cel poniżej 20 min). Lokalnie
  `make check` z ciepłym cache trwa kilka minut.

### REQUIRES_PHYSICAL_DEVICE

- Mapa DPS prawdziwego klimatyzatora, prawdziwy transport TinyTuya (U3) i
  liczba funkcji dodatkowych. Szkielet działa wyłącznie z symulatorem i
  profilem testowym `test-sim-ac`.

### Następny etap

Punkt kontrolny szkieletu: autor uruchamia `make check` (polecenie
weryfikacji) i `make e2e-cloud`, sprawdza aplikację SUPLA według
`docs/next-steps/supla-cloud-first-run.md` i zatwierdza szkielet. Potem
autor wybiera tryb kolejnych punktów kontrolnych i startuje Faza 2
(TinyTuya, rodzina TCL, profile Tuya HVAC).

---

## Poprawki szkieletu po teście w SUPLA Cloud i recenzji kodu (Step 26)

Wynik pierwszego `make e2e-cloud` autora (2026-12-11): bramka i kanał
„termostat automatyczny” się utworzyły, aplikacja pokazywała „Główny
termometr musi być ustawiony by termostat działał”, a włączanie i wyłączanie
nie zmieniało stanu kanału. Autor wybrał „Reopen Code Generation for
u1-foundation-skeleton now”.

### Ukończone elementy

- **Kanał termometru:** drugi numer zakresu każdego urządzenia ma kanał
  termometru (`GatewayThermometer` na `Supla::Sensor::VirtualThermometer`) z
  tym samym `SubDeviceId` co kanał HVAC. Kanał HVAC dostaje go jako termometr
  główny (`setMainThermometerChannelNo` przed `onInit`). Termometr pokazuje
  `current_temperature` ze stanu mostu, także gdy komenda czeka na wynik.
  Wartość nieznana (brak pola albo `null`) daje `TEMPERATURE_NOT_AVAILABLE`,
  nigdy liczbę zastępczą (AC2.3.2). Termometr jest online i offline razem z
  kanałem HVAC. Zakres o wielkości 1 nie ma termometru (ostrzeżenie w logu).
- **Profil testowy:** funkcja `current_temperature` tylko do odczytu
  (`writable: false`, `device_schema`) na DP `"3"` symulowanego urządzenia
  (`temp_current` w `SIMULATED_SCHEMA`, odczyt początkowy 25 °C, zmieniany
  przez `inject_external_change`).
- **Włączanie i wyłączanie:** proces SUPLA wysyła w komendzie tylko funkcje,
  które `capabilities` z `snapshot` oznacza jako `writable` (`KeepWritable` w
  `supla/src/hvac_channel.cc`). Zmiana funkcji tylko do odczytu (np. trybu)
  wraca od razu do stanu potwierdzonego bez komendy, z ostrzeżeniem w logu.
- **Stałe `SubDeviceId`:** rdzeń liczy numer ze wszystkich zakresów w
  `/data/channels.json` (aktywnych i zarezerwowanych), w kolejności `first`,
  od 1 (`subdevice_ids` w `gateway/registry.py`), i wysyła go w polu
  `subdevice_id` wpisu urządzenia w `snapshot`
  (`contracts/bridge-v1.schema.json`, pole wymagane, 1–255). Proces SUPLA
  używa tej wartości; snapshot bez poprawnego `subdevice_id` jest odrzucany.
  Funkcja `SubDeviceIdFor` w C++ została usunięta.
- **Uwagi z recenzji:**
  - `identity_store.cc`: gdy `rename` się uda, a `fsync` katalogu nie,
    `Create` zwraca `kCreated` i loguje ostrzeżenie zamiast błędu zapisu;
  - minimum `command_confirm_s` w `contracts/gateway-config.schema.json` znowu
    wynosi 1 s (`entities.md`); testy z krótszym czasem tworzą `StateSync` i
    `BridgeServer` bezpośrednio, a `tests/fixtures/gateway-valid.yaml` ma 1 s;
  - `SECURITY.md`: opis testowego gniazda `FakeControlServer` i uzasadnienie
    wykluczenia `third_party/nlohmann-json/docs` ze skanu OSV.
- **Dokumentacja:** ADR 0001 (punkty 2 i 3, R2 jako `FACT`, nowe R5),
  `docs/research/supla-hvac-model.md` (3.1 jako `FACT`, nowe 3.1a),
  `docs/next-steps/part-b-plan-adjustments.md` (punkt 4),
  `docs/next-steps/supla-cloud-first-run.md` (sprawdzenie termometru i
  włączania).

### Przyczyna problemu z włączaniem i wyłączaniem

Ustalona z kodu `supla-device` `v26.12` i potwierdzona testem na prawdziwym
`HvacBase` (`GatewayHvacTest.TurnOnFromSuplaPicksAutoAndOnlyPowerIsKept`):

1. Kanał HVAC ma wyjście główne i dodatkowe, więc biblioteka nadaje mu
   funkcję `HVAC_THERMOSTAT_HEAT_COOL` („termostat automatyczny”).
2. Włączenie z aplikacji (`CMD_TURN_ON`) bez zapamiętanego trybu pracy
   ustawia domyślny tryb ręczny tej funkcji, czyli `HEAT_COOL` (`auto`).
3. Proces SUPLA wysyłał więc komendę `{"power": true, "mode": "auto"}`.
   `mode` w profilu testowym nie jest zapisywalny, więc rdzeń odrzucał całą
   komendę z `rejected_unconfirmed_function`, a kanał wracał do stanu
   wyłączonego.

Brak termometru głównego dawał osobny objaw: żółty komunikat w aplikacji i
błąd termometru kanału w trybach `COOL`, `HEAT` i `HEAT_COOL`. Kod nie
pokazuje, żeby blokował zmianę trybu. Kanał był online, bo symulator był
`online`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 z `cicd-pipeline.md` |
| `make cov-python` | 166 testów Pythona, próg pokrycia 80% |
| `make cov-cpp` | 55 testów C++, `gcovr --fail-under-line 80` |
| `make e2e` | 6 testów end-to-end w kontenerze |

Nowe testy: `subdevice_id` w `tests/test_registry.py` (usunięcie urządzenia
z YAML, błąd schematu we wpisie, urządzenie wyłączone), `tests/test_state.py`
i `tests/test_runtime.py` (numery w `snapshot`, także dla `config_error`),
`current_temperature` w `tests/test_profiles.py`, `tests/test_state.py` i
`tests/test_bridge.py`, minimum 1 s w `tests/test_config.py`; w C++
`AppTest` (termometr w drugim numerze, „brak wartości”, aktualizacja w trakcie
komendy, włączenie wysyła tylko `power`, zmiana trybu bez komendy, zakres o
wielkości 1), `BridgeParse` (`subdevice_id`, `current_temperature: null`,
brak `current_temperature` w komendzie), `GatewayThermometerTest` i
`GatewayHvacTest` na prawdziwej bibliotece (termometr główny po `onInit`,
włączenie wybiera `auto`).

### Wyniki

- `make check`: zielone, wszystkie 9 kroków.
- Pokrycie Pythona: 96,13% (1675 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (826 z 935, `gcovr`, filtr
  `supla/src`).
- Test end-to-end: 6 testów przechodzi; restart z tym samym wolumenem
  zachowuje skróty `channels.json` i pliku tożsamości.
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk; `git ls-files helpers` pusty.
- Wykluczenia z pokrycia: bez nowych.

### Ograniczenia

- Gałąź `kWrittenNotSynced` w `identity_store.cc` (nieudany `fsync`
  katalogu po udanym `rename`) nie ma testu: nie da się jej wywołać bez
  wstrzykiwania błędów systemu plików.
- Gdy profil kiedyś oznaczy `mode` jako zapisywalny, włączenie z aplikacji
  wyśle tryb `auto` wybrany przez bibliotekę, a nie tryb klimatyzatora. Trzeba
  to rozwiązać razem z zapisem trybu (po fazie z dowodem DPS).
- Wykluczenie `third_party/nlohmann-json/docs` ze skanu OSV czeka na
  zatwierdzenie autora (`SECURITY.md`, „Supply chain”).

### UNVERIFIED

Do sprawdzenia przy następnym `make e2e-cloud`
(`docs/next-steps/supla-cloud-first-run.md`):

- czy aplikacja nie pokazuje już komunikatu „Główny termometr musi być
  ustawiony by termostat działał” i pokazuje 25 °C w kanale termometru;
- czy włączanie i wyłączanie zmienia stan kanału, a po włączeniu kanał
  pokazuje chłodzenie;
- czy urządzenie testowe zarejestrowane wcześniej bez kanału termometru
  przyjmuje nowy kanał bez konfliktu. Status `channel_conflict` w logu
  oznacza, że trzeba usunąć urządzenie testowe w SUPLA Cloud i katalog
  `build/e2e-cloud-data`, a potem powtórzyć test (ADR 0001, R5);
- czy SUPLA Cloud bierze termometr główny z konfiguracji urządzenia, czy z
  konfiguracji zapisanej w Cloud przy pierwszej rejestracji. Jeśli
  komunikat zostaje, sprawdź w ustawieniach kanału HVAC, czy termometr jest
  wybrany.

### REQUIRES_PHYSICAL_DEVICE

- DP temperatury aktualnej prawdziwego klimatyzatora; profil testowy używa
  wyłącznie DP symulowanego urządzenia.

### Następny etap

Autor uruchamia ponownie `make e2e-cloud`, sprawdza punkty `UNVERIFIED`
powyżej i zatwierdza szkielet. Potem autor wybiera tryb kolejnych punktów
kontrolnych i startuje Faza 2.

---

## Faza 5: rdzeń Pythona (jednostka U4 `u4-core-runtime`)

Plan: `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u4-core-runtime/code-generation/code-generation-plan.md`
(kroki 1–15). Metodyka test-after: każda warstwa najpierw zaimplementowana,
potem przetestowana. Numer fazy pochodzi z nazewnictwa projektu; jednostka U4
powstała przed U3 (Faza 2) z decyzji planu jednostek.

### Ukończone elementy

- **Układ pakietów:** płaskie moduły z U1 przeniesione do pakietów
  `gateway/registry/`, `gateway/state/`, `gateway/profiles/`,
  `gateway/secrets/`, `gateway/observability/`; nowe `gateway/admin/`,
  `gateway/core.py` (API rdzenia C7) i `gateway/clock.py` (zegar i losowość do
  wstrzykiwania).
- **Konfiguracja C6:** drugi plik `/data/config/devices.panel.yaml` (tylko
  `secret_ref`), pole `origin`, duplikaty `id` w jednym pliku i w obu dają
  `config_error`, `gateway.timeouts.poll_interval_s` (zmienna
  `GATEWAY_POLL_INTERVAL_S`), źródło każdej wartości (env, yaml, default),
  komunikaty bez wartości sekretów. Błędny poziom logów daje INFO i WARNING
  zamiast błędu startu (zmiana względem U1).
- **Rejestr kanałów:** `channels.json` w formacie 2 z `subdevice_id`,
  statusem i przyczyną rezerwacji; migracja pliku z U1 z kopią
  `channels.json.v1.bak` i tymi samymi numerami; przydział najniższego
  wolnego zakresu i `SubDeviceId`; rezerwacje i `release_reservation`;
  jeden pisarz wolumenu (`VolumeWriter`); podkatalogi `/data` z trybem 0700.
- **Sekrety:** zmienna, `<NAZWA>_FILE` i `/run/secrets/<nazwa>`; zaszyfrowany
  magazyn `/data/secrets/store.enc` (AES-256-GCM, scrypt albo plik klucza
  `store.key`), stany `absent`, `unlocked`, `locked` z przyczyną;
  uzgadnianie wpisów przy starcie; wszystkie wartości na liście redagowania.
- **Profile:** biblioteka z obrazu i wolumenu, pełne mapowania w obie
  strony, dostęp według poziomu dowodu (BR3.2), zależność od trybu,
  `validate_profile`, kontrola nazw marek w `profile.id`. Lista nazw marek
  jest teraz w obrazie (`/app/tools/forbidden-identifiers.txt`), więc kontrola
  działa też w kontenerze.
- **StateSync i nadzorcy:** komendy z `command_id`, partie z oknem ciszy
  300 ms, `superseded`, potwierdzenia, odczyt okresowy, kolejka priorytetowa
  na urządzenie, backoff z jitterem, progi `offline`, `auth_error`, strażnik
  zawieszeń z limitami porzuconych wątków i `reset_device`.
- **Observability:** redagowanie (krótkie wartości jako całe słowa), plik
  logów `/data/logs/gateway.log` z rotacją 10 MB × 5, przechwytywanie
  nieobsłużonych wyjątków, bufor 100 ostatnich błędów, `status()`, plik
  zdrowia co 5 s i `evaluate_health` z okresem startowym 60 s.
- **Socket administracyjny C5:** `/run/gateway/admin.sock` (0600),
  `SO_PEERCRED`, żądania `list_devices`, `read_dps`, `monitor`, `cancel`,
  `raw_write` (tylko z `confirmed: true`), `reset_device`.
- **`gateway run`:** most z U1 korzysta z C7, `subdevice_id` pochodzi z
  przydziału, GUID i AUTHKEY są na liście redagowania.
- **Obraz i narzędzia:** `HEALTHCHECK --start-period=60s`; zakomentowany
  przykład Docker secrets w `docker-compose.yml`; nowe zmienne w
  `.env.example`; `tools/measure_resources.py` z `make resources-quick`
  (krok 10 `make check`, tylko raport) i `make resources`; komunikat
  `make backup-data` o `store.enc` i `store.key`; krok 10 w CI
  (`continue-on-error`).
- **Licencje:** `LICENSES/Apache-2.0.txt` (cryptography) i
  `LICENSES/MIT-0.txt` (cffi), opis w `THIRD_PARTY_NOTICES.md`.
- **Dokumentacja:** ADR 0001 (poprawka pkt 3: `SubDeviceId` zapisany w
  przydziale, zwolnione zakresy wracają do puli, nowe R6; `scale` dalej
  potęgą dziesięciu jak w C2), `docs/next-steps/nas-deployment.md` (kopia z
  kluczem magazynu, pliki Docker secrets z właścicielem 10001 i trybem 0400,
  wycofanie do obrazu U1 przez `make restore-data`), `SECURITY.md` (magazyn,
  redagowanie, socket administracyjny zamiast nieaktualnego akapitu).

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 blokują, krok 10 (zasoby) tylko raportuje |
| `make cov-python` | 298 testów Pythona (w tym 128 w `tests/core/`), próg pokrycia 80% |
| `make cov-cpp` | 55 testów C++ bez zmian, `gcovr --fail-under-line 80` |
| `make e2e` | 11 testów end-to-end w kontenerze |
| `make resources-quick` | 8 urządzeń `FakeTuyaTransport`, 60 s pomiaru RSS i CPU |
| `make resources` | ten sam pomiar przez 5 minut (NFR2.10, ręcznie) |

Nowe testy: `tests/core/` (konfiguracja, rejestr, sekrety, profile,
observability, StateSync, nadzorcy, API C7, socket C5, integracja z
`gateway run`; scenariusze S1–S22 z `FakeClock`), 5 testów
`tools/measure_resources.py` w `tests/test_tools.py`. Test w kontenerze
(`tests/e2e/test_container.py`, `tests/e2e/admin_test_client.py`): 3
urządzenia z sekretami ze zmiennej, z `<NAZWA>_FILE` i z `/run/secrets`
(pliki z właścicielem 10001 i trybem 0400), tryby 0700 katalogów `/data` i
0600 `admin.sock`, `gateway.log`, `store.enc`, `store.key`, socket przez
`docker exec` (`list_devices`, `read_dps`, `raw_write` bez `confirmed` daje
`not_confirmed`, `reset_device` jednego urządzenia przy pracy pozostałych),
urządzenie z panelu w magazynie i dwa restarty z tym samym wolumenem
(zakresy i `SubDeviceId` bez zmian), redagowanie w `docker logs`, pliku logów
i odpowiedziach socketu, `healthy` w ciągu 90 s i `gateway health` z
`GATEWAY_RUN_DIR=/tmp/no-health` z kodem 1 i `missing or unreadable`.

### Wyniki

- `make check`: zielone, kroki 1–10 (2026-12-11).
- Pokrycie Pythona: 93,85% (4850 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (826 z 935, `gcovr`, filtr `supla/src`,
  kod C++ bez zmian).
- Test end-to-end: 11 testów przechodzi.
- Zasoby (`make resources-quick`, 8 urządzeń, 60 s po 60 s rozgrzewki): RSS
  procesu Pythona najwyżej 40,6 MB (budżet 150 MB), średnie CPU 0,08% (budżet
  2%). Pełny pomiar 5-minutowy (`make resources`) nie był jeszcze uruchomiony.
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk; `git ls-files helpers` pusty;
  `check_image_files`: OK (6530 plików).

### Ograniczenia

- Dodawanie urządzeń z panelu (`add_device`) nie ma żądania w socketcie C5.
  Test w kontenerze dodaje urządzenie z panelu przez `CoreRuntime.add_device`
  w osobnym kontenerze przy zatrzymanej bramce; pełny przebieg S12 sprawdza
  test integracyjny w `tests/core/`.
- Wyjście procesu SUPLA trafia tylko na wyjście kontenera (`docker logs`), nie
  do `/data/logs/gateway.log`; plik ma tylko logi rdzenia (OD-U4-1).
- Ponowne użycie zwolnionego `SubDeviceId` przez inne urządzenie może w SUPLA
  Cloud połączyć je ze starym podurządzeniem (ADR 0001, R6, `HYPOTHESIS`).
- Wycofanie z obrazu U4 do obrazu U1 wymaga przywrócenia kopii danych sprzed
  pierwszego startu U4 (`make restore-data`), bo obraz U1 nie czyta nowego
  formatu `channels.json`.
- Obraz tylko amd64; obraz arm64 (koło `cryptography` dla aarch64) w U8.
- Wykluczenie `third_party/nlohmann-json/docs` ze skanu OSV dalej czeka na
  zatwierdzenie autora.

### UNVERIFIED

- Zachowanie rdzenia U4 z SUPLA Cloud (`make e2e-cloud` po U4 nie był
  uruchomiony): numery kanałów i `SubDeviceId` po migracji `channels.json`
  powinny być te same co w szkielecie, więc rejestracja w Cloud nie powinna
  się zmienić.
- Powiadomienia UGOS Pro o stanie `unhealthy` z nowym okresem startowym 60 s.
- Pomiar zasobów na NAS (DXP2800); dotychczasowe liczby są z WSL.

### REQUIRES_PHYSICAL_DEVICE

- Wszystkie DP prawdziwego klimatyzatora. Profile mają dalej tylko symulowane
  urządzenie; zapis funkcji wymaga dowodu poziomu 1–3.
- Czasy odpowiedzi, reconnect i zawieszenia prawdziwego transportu Tuya
  (progi `offline` i strażnik zawieszeń są sprawdzone tylko z
  `FakeTuyaTransport`).

### Następny etap

Jednostka U3 `u3-tuya-research-diagnostics` (Faza 2): prawdziwy transport
Tuya LAN (C1), narzędzia badania i diagnostyki DPS oraz CLI przez socket
administracyjny C5 (`docker exec`), potem odczyt DPS z fizycznego
klimatyzatora przez autora. Warunek startu: zgoda autora po tym podsumowaniu.

---

## Fazy 2 i 4: transport Tuya LAN, badania i diagnostyka (jednostka U3 `u3-tuya-research-diagnostics`)

Plan: `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u3-tuya-research-diagnostics/code-generation/code-generation-plan.md`
(kroki 1–14). Metodyka test-after. Numery faz pochodzą z nazewnictwa
projektu: Faza 2 to badania TinyTuya i rodzin urządzeń, Faza 4 to
diagnostyka DPS.

### Ukończone elementy

- **Transport C1 na TinyTuya 1.21.1** (`gateway/transport/tinytuya.py`,
  `gateway/transport/tinytuya_adapter.py`): jedno trwałe połączenie na
  urządzenie, blokada z pierwszeństwem nadzorcy, wykrywanie wersji (ostatnia
  wykryta, potem 3.3, 3.4, 3.5, 3.1), mapowanie kodów 914, 901, 902, 904,
  905, wykrywanie złego klucza na 3.3 (trzecie podejrzenie z rzędu daje
  `auth_error`), monitoring w osobnym wątku z heartbeatem, `reconnect` i
  `abandon()`. Wybór przez `GATEWAY_TRANSPORT=tinytuya`.
- **`abandon()` w interfejsie C1** (`gateway/transport/base.py`): strażnik
  zawieszeń U4 porzuca nadzorcę, a nadzorca woła `transport.abandon()` bez
  blokady; zawieszone wywołanie kończy się, zamiast trzymać wątek.
  `FakeTuyaTransport` też ma `abandon()`. Opis w `contract-summary.md` (C1).
- **Discovery** (`gateway/transport/discovery.py`): nasłuch UDP 6666, 6667 i
  7000, wynik bez pełnego `device_id` (`dev-<8 znaków sha256>`); żądanie C5
  `discover` i `Admin.discover`, jedno naraz.
- **Rozszerzenia rdzenia U4:** zdarzenie `RawDps` i `monitor` z `raw: true`
  w C5 (także DP spoza profilu), pola `device_hash` i `protocol_version` w
  `list_devices` i `read_dps`, katalog `/data/diagnostics` (0700).
- **Profile C2:** typ `composite` (funkcja opisana kompletem kilku DP),
  `profile.diagnostic_only` i wbudowany profil `diagnostic-only` (urządzenie
  w snapshocie C7, zakres kanałów zostaje, most nie tworzy kanałów SUPLA).
  Pierwsze profile: `profiles/AC-like-Fresh.yaml` (rodzina B) i
  `profiles/AC-like-Teta.yaml` (rodzina A, szkic).
- **CLI diagnostyczne** (`gateway/diagnostics/`, `gateway/cli.py`), tylko
  przez działającą bramkę: `discover`, `list-devices`, `inspect`, `monitor`,
  `test-read`, `test-write` (potwierdzenie, snapshot przed i po, diff,
  przywracanie), `reset-device`, kreator `capture` (kroki z funkcjami
  `fresh` i `fresh_fan`, pilot i Smart Life), oraz komendy plikowe
  `compare-snapshots`, `propose-profile` i `validate-profile`. Komunikaty po
  angielsku i po polsku (`--lang pl` albo `GATEWAY_CLI_LANG=pl`). Wyniki są
  zanonimizowane i zapisane w `/data/diagnostics` z trybem 0600.
- **Redagowanie logów biblioteki:** logger `tinytuya` i root dostają
  formatter redagujący w `gateway run` i w CLI.
- **Dokumenty badawcze:** `docs/research/tinytuya-transport.md`,
  `docs/research/tcl-family-research.md`, `docs/research/dps-evidence-table.md`
  (tylko numery DP, kody, typy, zakresy i wartości z odczytu z 2026-12-11).
- **Narzędzia:** `tools/check_research_docs.py` (krok 1 `make check` i cel
  `make research-check`), cel `make diagnostics-export` (katalog docelowy
  można zmienić zmienną `DIAGNOSTICS_EXPORT_DIR`), wpis allowlist gitleaks
  dla fałszywego klucza symulatora, nowa sekcja eksportu diagnostyki w
  `docs/next-steps/nas-deployment.md`.
- **Licencje:** TinyTuya (MIT) i nowe zależności w `THIRD_PARTY_NOTICES.md`,
  `LICENSES/MPL-2.0.txt`.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 blokują, krok 10 (zasoby) tylko raportuje |
| `make cov-python` | 373 testy Pythona, próg pokrycia 80% |
| `make cov-cpp` | 55 testów C++ bez zmian, `gcovr --fail-under-line 80` |
| `make e2e` | 13 testów end-to-end w kontenerze |
| `make research-check` | brak identyfikatorów w `docs/research/` i `profiles/` |
| `uv run gateway validate-profile profiles/AC-like-Fresh.yaml` | schemat C2 i mapowanie w obie strony |

Nowe testy (88 w plikach U3):
- `tests/transport/`: transport z prawdziwą klasą TinyTuya i symulatorem
  `fake_tuya_server.py` (T1, T1a, T2, T3, T4, T15, NFR2.11, `abandon()`),
  8 instancji z jedną milczącą (NFR10.7), discovery, oraz
  `test_gateway_run.py`: `gateway run` z `GATEWAY_TRANSPORT=tinytuya`, jedno
  urządzenie `diagnostic-only`, `inspect` przez C5 i zmiana push widoczna w
  `monitor` z `raw: true`;
- `tests/diagnostics/`: anonimizacja, CLI (T6, T7, T12), `capture` (T8,
  T14), `propose-profile` i `validate-profile` (T9, T10);
- `tests/core/test_raw_monitor.py`, `tests/core/test_composite_profiles.py`
  (T11, T13); w `tests/core/test_supervisor.py` test S22 sprawdza też, że
  porzucony transport dostał `abandon()`;
- `tests/test_tools.py`: wzorce `check_research_docs.py` i cel
  `diagnostics-export`;
- `tests/e2e/test_container.py`: `gateway list-devices --json` i
  `gateway inspect` przez `docker exec` (z `device_hash`, bez sekretów),
  tryby `/data/diagnostics` 0700 i pliku 0600, `test-write` bez `--confirm`
  z kodem 3, CLI bez bramki z kodem 2, `make diagnostics-export` z
  właścicielem użytkownika hosta.

### Wyniki

- `make check`: zielone, kroki 1–10 (2026-12-11).
- Pokrycie Pythona: 92,87% (6612 instrukcji, `pytest-cov`, gałęzie
  włączone). Pokrycie C++: 88% linii (826 z 935, `gcovr`, kod C++ bez zmian).
- Test end-to-end: 13 testów przechodzi.
- Zasoby (`make resources-quick`, 8 urządzeń `FakeTuyaTransport`, 60 s):
  RSS najwyżej 50,3 MB (budżet 150 MB), średnie CPU 0,07% (budżet 2%).
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk. Dodatkowo gitleaks w trybie `git --staged`
  na wszystkich 114 plikach tej zmiany (tymczasowy indeks w `build/`, bez
  zmiany indeksu autora): brak znalezisk.
- Oba profile przechodzą `validate-profile` i `tools/check_research_docs.py`.

### Ograniczenia

- CLI działa tylko przez działającą bramkę (decyzja Q2); bez bramki komendy
  urządzenia kończą się kodem 2.
- `discover` potrzebuje `network_mode: host`, bo nasłuchuje rozgłoszeń UDP.
- `AC-like-Fresh`: zapisywalne tylko `power`, `target_temperature` i `mode`.
  Zakres temperatury zadanej jest zawężony do 16–31 °C (schemat dopuszcza
  16,0–88,0). Swing, wentylator i funkcje świeżego powietrza nie są jeszcze
  zmapowane.
- `AC-like-Teta`: nic nie jest zapisywalne do czasu odczytu z urządzenia
  rodziny A. (Nieaktualne od 2026-12-18: profil z sesji T1, zob. sekcję
  „Profil Teta z sesji T1”.)
- Komentarz przy `GATEWAY_TRANSPORT` w `.env.example` dalej mówi, że jest
  tylko transport symulowany; do sesji P1 trzeba ustawić `tinytuya`.

### UNVERIFIED

- Znaczenie DP rodziny B spoza schematu (25 DP z odczytu) i mapowanie
  wartości trybu poza `hot`.
- Zachowanie urządzeń przy kodach TinyTuya innych niż 914.
- Discovery w sieci autora.
- Model rodziny A (roboczo `AC-like-Teta`).

### REQUIRES_PHYSICAL_DEVICE

- Wersja protokołu i odczyt rodziny A; tryb jako komplet flag (chłodzenie
  jako „wszystkie flagi wyłączone” to `HYPOTHESIS`).
- Czy klimatyzator przyjmuje tylko jedno połączenie lokalne naraz (np. przy
  otwartej aplikacji Smart Life).
- Czy zmiany z pilota przychodzą jako ramki push w monitoringu.
- Zły klucz na 3.3 na prawdziwym urządzeniu (w testach tylko symulator).
- Rzeczywisty zakres nastaw temperatury.

### Instrukcja dla autora: sesje P1 i P2

Sesja P1, klimatyzator Fresh (rodzina B):

1. W `.env` ustaw
   `GATEWAY_TRANSPORT=tinytuya` oraz dwie zmienne z sekretami Fresh, np.
   `FRESH_DEVICE_ID=...` i `FRESH_LOCAL_KEY=...` (plik jest poza git).
2. W `config/gateway.yaml` dodaj
   urządzenie z profilem `diagnostic-only`:

   ```yaml
     - id: fresh
       name: Fresh
       profile: diagnostic-only
       connection:
         address: <adres IP klimatyzatora>
         protocol_version: "3.3"
         device_id_env: FRESH_DEVICE_ID
         local_key_env: FRESH_LOCAL_KEY
   ```

3. Uruchom bramkę: `docker compose up -d` w
   katalogu repozytorium.
4. Sprawdź połączenie i odczyt:
   `docker exec -it supla-tuya-gateway gateway list-devices --lang pl` i
   `docker exec -it supla-tuya-gateway gateway inspect --device fresh --lang pl`.
5. Przejdź kreator:
   `docker exec -it supla-tuya-gateway gateway capture --device fresh --lang pl`.
   Każdą funkcję zmień najpierw pilotem, potem w Smart Life; `s` pomija
   krok, `q` kończy i zapisuje.
6. Skopiuj wyniki na komputer: `make diagnostics-export` w
   katalogu repozytorium. Pliki trafią do
   `build/diagnostics/`.
7. Zaproponuj profil (na hoście; schemat chmury zostaje poza repozytorium):
   `uv run gateway propose-profile --capture build/diagnostics/capture-*.json --schema helpers/devices.json --profile-id AC-like-Fresh --out build/diagnostics/AC-like-Fresh.proposed.yaml`,
   potem `uv run gateway validate-profile build/diagnostics/AC-like-Fresh.proposed.yaml`.
   Porównaj propozycję z `profiles/AC-like-Fresh.yaml`.
8. Po decyzji zmień `profile: diagnostic-only` na `profile: AC-like-Fresh` i
   zrestartuj bramkę; numery kanałów zostają te same.

Sesja P2, urządzenie rodziny A: te same kroki z osobnymi zmiennymi
sekretów, `protocol_version: auto` (bramka wykryje wersję i pokaże ją w
`list-devices`), kreator z naciskiem na krok `mode` (który komplet flag
odpowiada któremu trybowi) i `--profile-id AC-like-Teta`.

Do analizy przekaż tylko zanonimizowane pliki z `build/diagnostics/` (bez
`.env` i plików z `helpers/`).

### Następny etap

Jednostka U5 `u5-bridge-contract` (Fazy 3 i 7): kontrakt mostu między
rdzeniem a procesem SUPLA (`docs/ipc-protocol.md`, ADR 0002–0006, schemat
wiadomości, testy kontraktowe) i pełny most po stronie Pythona, w tym
przejęcie pola `diagnostic_only` w C3. Równolegle sesje P1 i P2 autora, a po
nich poprawione profile z `propose-profile`. Warunek startu: zgoda autora po
podsumowaniu tej fazy.

---

## Fazy 3 i 7: kontrakt mostu v2, kanały dodatkowe, dokumenty i ADR (jednostka U5 `u5-bridge-contract`)

Plan: `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u5-bridge-contract/code-generation/code-generation-plan.md`
(kroki 1–13). Metodyka test-after. Faza 3 to architektura, protokół IPC i
ADR, Faza 7 to most po stronie Pythona i testy kontraktowe.

### Ukończone elementy

- **Kontrakt C3 w wersji 2** (`contracts/bridge-v2.schema.json`; plik
  `contracts/bridge-v1.schema.json` usunięty): tylko wersja 2 po obu
  stronach, `DeviceEntry.extra_channels`, `Capabilities.type`, bez pola
  `diagnostic_only`. Aktualizacja `contract-summary.md` (C3, C7, typy
  wspólne).
- **Most v2** (`gateway/bridge.py`): stała kolejność sprawdzania linii
  (rozmiar, JSON, `type`, `v`, schemat), przed `hello` tylko `hello`, limit
  15 s na `hello`, filtr `diagnostic_only` i `bridge_excluded`,
  `extra_channels` w `snapshot` i `device_added`, `supla_status` przez
  redagowanie do rdzenia. Atrapy testowe mówią wersją 2.
- **Kanały dodatkowe** (`gateway/registry/channels.py`, `gateway/core.py`):
  czysta funkcja przydziału (2 `fan_speed`, 3 `swing`, `features.*` od 4
  alfabetycznie, rodzaj z typu funkcji, `active: false` zamiast usuwania,
  ostrzeżenia `extra_channel_kind_conflict`, `extra_channel_range_full`,
  `extra_channel_store_failed`).
- **`channels.json` w formacie 3** z migracją formatów 1 i 2 (kopia
  `.v1.bak` albo `.v2.bak` w trybie 0600, przyrostek z czasem przy
  istniejącej kopii, jeden atomowy zapis, nieznany format bez nadpisania).
- **Budżet rozmiaru `snapshot`** (`bridge_entry_size_max`, `config_error`
  `bridge_snapshot_too_large`, decyzja stała do restartu).
- **Status SUPLA Cloud w `gateway status`**: `bridge_connected`,
  `registration_hint` z instrukcją po angielsku i po polsku, jeden wpis w
  logu na zmianę `registration`, healthcheck bez zmian.
- **Strona C++:** `kVersion = 2` w `supla/src/bridge_client.cc`, cel
  `u5_tests` z runnerem przypadków kontraktowych
  (`supla/tests/contract_cases_test.cc`).
- **Wspólne przypadki kontraktowe:** 15 plików w `contracts/bridge-cases/`
  i `_timeouts.json`; runner pytest (`tests/contract/`) i runner C++ na tych
  samych plikach.
- **Narzędzia:** `tools/check_doc_sections.py` w kroku 1 `make check`,
  `contracts/bridge-cases` w `tools/check_research_docs.py`, zakazy
  `bridge-cases` i `hypothesis` w `tools/check_image_files.py` i
  `.dockerignore`; `hypothesis` (MPL-2.0) w grupie `dev`.
- **Dokumenty:** `docs/ipc-protocol.md` i `docs/ipc-protocol.pl.md` (każda
  wiadomość v2 we własnej sekcji `msg-<typ>`), `docs/architecture.md` i
  `docs/architecture.pl.md`, ADR 0003–0007 (architektura procesów, protokół
  IPC, format profilu, synchronizacja stanu, tożsamość kanałów dodatkowych)
  i `docs/adr/index.md`, nowy punkt 11 w `docs/next-steps/nas-deployment.md`
  (kopia przed aktualizacją, objaw starszego obrazu na formacie 3, powrót
  bez `make`). ADR 0001 dostał odnośnik do schematu v2 w opisie obecnego
  stanu.
- **Poprawka nadzorcy procesu SUPLA** (`gateway/runtime.py`): przyczyna
  sporadycznych przekroczeń czasu w `tests/test_runtime.py` przy
  zatrzymaniu bramki. `SuplaSupervisor.stop()` wywołane, gdy proces SUPLA
  dopiero startował (`create_subprocess_exec` jeszcze trwało), nie widziało
  procesu, więc nie wysyłało `SIGTERM` i czekało na zadanie nadzorcy, a
  proces potomny działał dalej. Teraz zadanie nadzorcy po utworzeniu procesu
  sprawdza, czy trwa zatrzymanie, i zatrzymuje proces tak samo (`SIGTERM`,
  potem `SIGKILL` po czasie łaski). Zegar `hello` i zadanie heartbeatu mostu
  nie były przyczyną: oba są anulowane przy zamknięciu sesji. Ten sam błąd
  mógł wydłużyć zatrzymanie kontenera do `SIGKILL` Dockera, gdy `SIGTERM`
  przyszedł zaraz po starcie.

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 blokują, krok 10 (zasoby) tylko raportuje |
| `make cov-python` | 493 testy Pythona, próg pokrycia 80% |
| `make cov-cpp` | 71 testów C++ (55 `u1_`, 16 `u5_`), `gcovr --fail-under-line 80` |
| `make e2e` | 15 testów end-to-end w kontenerze |
| `uv run --locked python tools/check_doc_sections.py` | te same sekcje EN i PL, sekcja i przypadek dla każdego typu wiadomości |

Nowe testy:
- `tests/contract/`: schemat v2 (przykłady, zabronione nazwy, `function`
  zamiast `key`), przypadki kontraktowe po stronie bramki (każdy plik
  osobno) i test, że każdy typ wiadomości ma przypadek;
- `tests/core/test_extra_channels.py`, `test_channels_format3.py`,
  `test_bridge_budget.py`, `test_bridge_v2.py`, `test_supla_status.py`
  (T1–T14, test property-based `hypothesis` z profilem `ci`);
- `tests/test_tools.py`: wyjątek dla słów schematu, znaczniki sekcji, zakazy
  obrazu, para dokumentów w repozytorium, indeks ADR z 0003–0007 i sekcje
  każdego nowego ADR (kontekst, decyzja, co najmniej dwie alternatywy,
  konsekwencje);
- `tests/test_runtime.py`: `stop()` zaraz po `start()` zatrzymuje proces,
  który jeszcze startuje (test regresji; przed poprawką zawieszał się
  zawsze);
- `supla/tests/contract_cases_test.cc`: 14 przypadków strony SUPLA i 2
  testy plików przypadków;
- `tests/e2e/test_container.py`: `welcome` z `v: 2` i `version: 2`,
  `extra_channels` w każdym wpisie `snapshot`, socket mostu 0600, migracja
  `channels.json` z formatu 2 na wolumenie (kopia `.v2.bak`, te same
  zakresy i `SubDeviceId`, kanały dodatkowe z profilu na wolumenie, drugi
  start bez zmian), brak `bridge-cases`, `hypothesis` i
  `bridge-v1.schema.json` w obrazie.

### Wyniki

- `make check`: zielone, kroki 1–10 (2026-12-11).
- Pokrycie Pythona: 93,11% (6968 instrukcji, `pytest-cov`, gałęzie
  włączone); `gateway/bridge.py` 95%, `gateway/registry/channels.py` 96%,
  `gateway/core.py` 88%. Pokrycie C++: 88% linii (827 z 935, `gcovr`).
- Test end-to-end: 15 testów przechodzi.
- `tests/test_runtime.py` po poprawce: 40 przebiegów z rzędu bez błędu
  (przed poprawką 1 błąd na kilkanaście przebiegów).
- Zasoby (`make resources-quick`, 8 urządzeń `FakeTuyaTransport`, 60 s):
  RSS najwyżej 50,2 MB (budżet 150 MB), średnie CPU 0,07% (budżet 2%).
- gitleaks (historia, zmiany w indeksie, system plików obrazu), pip-audit i
  OSV-Scanner: brak znalezisk.

### Ograniczenia

- Proces SUPLA nie tworzy jeszcze kanałów z `extra_channels`; klient C++
  ignoruje to pole. Tworzenie kanałów, wybór natywnego kanału HVAC albo
  kanału dodatkowego dla `fan_speed` i `swing` oraz plik tożsamości należą
  do U6.
- Obrazy sprzed U5 nie czytają `channels.json` w formacie 3; powrót wymaga
  przywrócenia kopii (`docs/next-steps/nas-deployment.md`, punkt 11), a
  przydziały kanałów dodatkowych zrobione po aktualizacji przepadają.
- Przy zakresie 16 zostaje 12 przesunięć dla `features.*`; nadmiar dostaje
  `extra_channel_range_full`.
- Testy C++ U5 sprawdzają obecne zachowanie klienta (komendy tylko z
  `power`, `mode`, `target_temperature`); `features.*`, `fan_speed` i
  `swing` w komendach dochodzą w U6.

### UNVERIFIED

- Zachowanie SUPLA Cloud przy kanale dodatkowym z `active: false` (U6
  pokazuje go jako niedostępny).
- Usuwanie kanałów przy `device_removed` z `reserved: false` w
  `supla-device`.
- Zgodność przesunięć kanałów dodatkowych po powrocie do starszego obrazu i
  ponownej aktualizacji przy zmienionym profilu (`HYPOTHESIS` w punkcie 11
  `nas-deployment.md`).

### REQUIRES_PHYSICAL_DEVICE

- Lista funkcji dodatkowych klimatyzatora Fresh (np. `features.fresh`,
  `features.fresh_fan`) i ich typy: od nich zależą rodzaje i przesunięcia
  kanałów dodatkowych.
- Zachowanie prawdziwych urządzeń przy szybkich zmianach i przy zerwanym
  połączeniu (ADR 0006).

**Przypomnienie dla autora:** sesje P1 (klimatyzator Fresh, rodzina B) i P2
(urządzenie rodziny A) na fizycznych urządzeniach dalej czekają. Instrukcja
krok po kroku jest wyżej, w sekcji „Instrukcja dla autora: sesje P1 i P2”
wpisu Faz 2 i 4. Po sesjach poprawione profile z `propose-profile` dodadzą
funkcje dodatkowe, a rdzeń przydzieli im kanały bez zmiany istniejących
numerów.

### Następny etap

Jednostka U6 `u6-supla-gateway`: proces SUPLA tworzy kanały z
`extra_channels` (nigdy ich nie usuwa), obsługuje komendy z kanałów
dodatkowych, plik tożsamości i świadomą ponowną rejestrację. Równolegle
sesje P1 i P2 autora. Warunek startu: zgoda autora po podsumowaniu A–G tej
fazy.

---

## Faza 6: pełny proces SUPLA (jednostka U6 `u6-supla-gateway`)

Plan: `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u6-supla-gateway/code-generation/code-generation-plan.md`
(kroki 1–12). Metodyka test-after. Proces SUPLA w C++ na `supla-device`
v26.12 (bez zmian w bibliotece, ADR 0002) i jego nadzór po stronie Pythona.

### Ukończone elementy

- **Pliki stanu i konfiguracja** (`supla/src/state_files.{h,cc}`,
  `gateway_config.{h,cc}`): zapis atomowy z `fsync` katalogu, tryby
  0700/0600; `GatewayConfig` jako `Supla::Config` w
  `/data/supla/config.json` (`commit()` synchroniczne, stałe klucze TLS:
  port 2016, `security_level` 0; tożsamość, e-mail i serwer nigdy z pliku;
  uszkodzony plik przenoszony do `.corrupt-<czas>`).
- **Start** (`startup_guard.{h,cc}`, `main.cc`): dziennik resetu, tożsamość,
  rejestr kanałów i znacznik odrzucenia w stałej kolejności; kody wyjścia
  0/1/3/4 i `blocked-reason`. Tożsamość powstaje tylko przy ustawionych
  `SUPLA_EMAIL` i `SUPLA_SERVER` (jak w U1, decyzja A orkiestratora po
  regresji e2e); log pokazuje wtedy `.../supla/identity: new identity
  created`. Bez tych zmiennych plik tożsamości nie powstaje, a proces nie
  łączy się z SUPLA Cloud.
- **Rejestr kanałów** (`channel_registry.{h,cc}`): kanały-zastępcy offline,
  `channel_conflict`, przypięcie powracającego urządzenia bez restartu,
  uszkodzony rejestr → kod 4.
- **Tryby, HVAC i harmonogram** (`mode_map`, `hvac_channel`,
  `command_deduper`): funkcja `HVAC_THERMOSTAT_HEAT_COOL`, nastawy
  `t ± d/2` w `HEAT_COOL`, tryb „apply” bez komend zwrotnych, harmonogram
  tygodniowy biblioteki z deduplikacją komend (decyzja 2B), `dry`/`fan`
  jako `OFF` (`shadow_off`, decyzja 1B).
- **Kanały dodatkowe** (`channel_adapters`, `gateway_dimmer`): `switch`
  (`VirtualRelay`), `level` (`GatewayDimmer`), `measurement`
  (`VirtualHygroMeter`), `active: false` jako offline.
- **Aplikacja i most** (`app`, `bridge_client`, `supla_platform`, `log`):
  kanały ze `snapshot` i rejestru przed `begin()`, okno 5 s dla zmiany
  zestawu kanałów → `commit()` → kod 3, odrzucenie → znacznik `rejected`,
  redagowanie, `prepareForShutdown` przy `SIGTERM`.
- **Python** (`gateway/runtime.py`, `gateway/supla_identity.py`,
  `gateway/observability/{health,status}.py`): `SuplaSupervisor` ze stanami
  `running`/`restarting`/`paused`/`blocked`/`down`, `IdentityResetter`
  (blokada, dziennik, kolejność przeniesień, wycofanie, limit 20 s,
  `recover()` przy starcie), healthcheck dla nowych stanów.
- **C5, CLI i kontrakty**: `supla_identity_reset` z wynikami `reset`,
  `confirm_mismatch`, `supla_not_rejected`, `device_busy`, `reset_timeout`,
  `io_error`; `gateway supla-identity reset --confirm <nazwa>` en/pl;
  ostrzeżenie o ograniczeniu 1B w `gateway status`; `swing` jako
  `string | boolean | null` w `contracts/bridge-v2.schema.json`;
  `contract-summary.md` (C3, C5, C7).
- **Konfiguracja i narzędzia**: `TZ: ${TZ:-Europe/Warsaw}` w
  `docker-compose.yml` i `.env.example`; osobny pomiar `supla-gateway` w
  `tools/measure_resources.py`; `tools/check_image_files.py` odrzuca
  `.gcda`/`.gcno` i pliki danych U6; job CI `slow` (`workflow_dispatch`).
- **Dokumenty**: punkt 12 w `docs/next-steps/nas-deployment.md`
  (aktualizacja U5 → U6 i powrót bez `make` z dokładną sekwencją `docker`,
  co przepada, `TZ`, harmonogram i ograniczenie 1B, stan `blocked`,
  ponowna rejestracja przez `gateway supla-identity reset`);
  `docs/architecture.md` i `docs/architecture.pl.md` z nowymi sekcjami
  `supla-process` i `supla-limits` (te same znaczniki w obu plikach).

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 blokują, krok 10 (zasoby) tylko raportuje |
| `make cov-python` | 605 testów Pythona, próg pokrycia 80% |
| `make cov-cpp` | 156 testów C++ (55 `u1_`, 18 `u5_`, 83 `u6_`), `gcovr --fail-under-line 80` |
| `make e2e` | 18 testów end-to-end w kontenerze |
| `make test-slow` | 5 testów `u6slow_` z zegarem rzeczywistym i prawdziwym dyskiem (poza `make check`) |

Nowe testy:
- C++ (`supla/tests/`): `state_files_test.cc`, `gateway_config_test.cc`,
  `startup_guard_test.cc` (w tym brak tworzenia tożsamości bez
  `SUPLA_EMAIL`/`SUPLA_SERVER` i linia `identity created`),
  `channel_registry_test.cc`, `mode_map_test.cc`, `gateway_hvac_test.cc`,
  `command_deduper_test.cc`, `channel_adapters_test.cc`,
  `gateway_dimmer_test.cc`, `app_u6_test.cc`, `shutdown_test.cc`,
  `u6_slow_test.cc`; rozszerzone `app_test.cc`, `bridge_client_test.cc`,
  `contract_cases_test.cc`;
- Python: `tests/test_supla_supervisor.py`, `tests/test_supla_identity.py`
  (przerwanie po każdym z 7 kroków, wolny SIGKILL, wolny `fsync`, pętla
  awarii), `tests/core/test_health_supla.py`,
  `tests/core/test_admin_supla_identity.py`,
  `tests/diagnostics/test_cli_supla_identity.py`, przypadki schematu
  `swing`, reguły obrazu w `tests/test_tools.py`;
- `tests/e2e/test_container.py`: `TZ=Europe/Warsaw` w środowisku procesu
  SUPLA (także po `resume()`), tożsamość dopiero przy obu zmiennych, tryby
  0700/0600 w `/data/supla`, odmowy `confirm_mismatch` i
  `supla_not_rejected` bez zmian plików, reset po przygotowanym znaczniku
  (kontener cały czas `healthy`, katalog `identity-backup-*`, nowa
  tożsamość, brak wartości tożsamości w logu), uszkodzony
  `channels-registered.json` → `blocked`, kontener `unhealthy`, jeden start
  procesu, 0 restartów kontenera, plik bez zmian; brak binarek testowych,
  danych pokrycia i atrap w obrazie.

### Wyniki

- `make check`: zielone, kroki 1–10 (2026-12-11).
- Pokrycie Pythona: 93,27% (7579 instrukcji, 380 niepokrytych,
  `pytest-cov`, gałęzie włączone). Pokrycie C++: 90% linii (`gcovr
  --filter supla/src`, 2422 z 2670).
- Testy end-to-end: 18 przechodzi (ok. 5 min).
- `make test-slow`: 5 z 5 przechodzi (backoff 120 s, wyjście ≤ 5 s po
  `SIGTERM`, kod 3 po `device_added`, `commit()` ≤ 20 ms na dysku WSL).
- Zasoby (`make resources-quick`, 8 urządzeń, 60 s, raport): kontener RSS
  najwyżej 57,2 MB (budżet 150 MB), CPU 1,95% (budżet 2%);
  `supla-gateway` RSS 7,2 MB (budżet 40 MB), CPU 1,88% bez obciążenia
  (budżet 0,5%) i 1,77% z obciążeniem (budżet 1%): **ponad budżet** procesu
  C++ (krok tylko raportuje).
- gitleaks, pip-audit i OSV-Scanner: brak znalezisk.

### Ograniczenia

- **Ograniczenie 1B:** `supla-device` v26.12 nie obsługuje trybów `dry` i
  `fan`; potwierdzony `dry`/`fan` kanał HVAC pokazuje jako `OFF`, a
  wyłączenie z aplikacji SUPLA wymaga dwóch kroków (wybór trybu, potem
  `OFF`) albo pilota lub panelu urządzenia. Opis: `gateway status`,
  `docs/next-steps/nas-deployment.md` punkt 12.3, `docs/architecture.md`.
- **Zasada harmonogramu 2B:** w trybie harmonogramu program wygrywa z
  pilotem i aplikacją producenta (komenda przywracająca najwyżej raz na 60 s
  na urządzenie), poza potwierdzonym `dry`/`fan`, który wygrywa do punktu
  programu z `OFF`. Żeby pilot wygrywał, kanał trzeba przełączyć w aplikacji
  SUPLA na tryb ręczny.
- Harmonogram liczy czas lokalny kontenera (`TZ`); kontener bez `TZ` liczy w
  UTC.
- Stan `blocked` wymaga ręcznej naprawy (`docker compose restart` po
  przywróceniu pliku); kontener jest wtedy świadomie `unhealthy`.
- Powrót z obrazu U6 do starszego obrazu wymaga przywrócenia całej kopii
  danych (punkt 12.6 `nas-deployment.md`).
- Zmiany zestawu kanałów (kod 3) i harmonogramu nie są sprawdzane w e2e
  (brak SUPLA Cloud i drogi do `device_added` w działającym kontenerze);
  sprawdzają je testy C++ (`u6_`, `u6slow_`).
- CPU procesu `supla-gateway` w pomiarze WSL jest ponad budżetem (wyżej).

### UNVERIFIED

- Czy SUPLA Cloud przyjmie kanały dodatkowe przy pierwszym starcie obrazu
  U6 z tą samą tożsamością, czy zgłosi konflikt kanałów.
- Objawy powrotu do obrazu U5 po rejestracji kanałów dodatkowych przez U6.
- Czy SUPLA Cloud nadpisze `config.json` (harmonogram) po powrocie z kopii.
- Zachowanie kanału dodatkowego z `active: false` w aplikacji SUPLA.
- Pomiar zasobów i czas `fsync` na NAS (DXP2800); liczby są z WSL.
- Powiadomienia UGOS Pro o kontenerze `unhealthy` w stanie `blocked`.

### REQUIRES_PHYSICAL_DEVICE

- Tryby, nastawy `HEAT_COOL`, harmonogram tygodniowy i kanały dodatkowe na
  prawdziwym klimatyzatorze i w aplikacji SUPLA.
- Odrzucenie rejestracji i ponowna rejestracja przez
  `gateway supla-identity reset` z prawdziwym kontem SUPLA Cloud.
- Lista funkcji dodatkowych klimatyzatora Fresh i ich typy (od nich zależą
  kanały dodatkowe).

**Przypomnienie dla autora:** sesje P1 (klimatyzator Fresh, rodzina B) i P2
(urządzenie rodziny A) na fizycznych urządzeniach dalej czekają; autor musi
je jeszcze wykonać. Instrukcja krok po kroku jest wyżej, w sekcji
„Instrukcja dla autora: sesje P1 i P2” wpisu Faz 2 i 4. Po sesjach
poprawione profile z `propose-profile` dodadzą funkcje dodatkowe, a proces
SUPLA utworzy dla nich kanały.

### Następny etap

Jednostka U7 `u7-local-panel`: lokalny panel webowy (LocalPanel), w tym dodawanie urządzeń w
czasie pracy bramki (wtedy wraca scenariusz e2e zmiany zestawu kanałów) i
opis ograniczenia 1B w panelu. Równolegle sesje P1 i P2 autora. Warunek
startu: zgoda autora po podsumowaniu A–G tej fazy.

---

## Faza 7: lokalny panel webowy (jednostka U7 `u7-local-panel`)

Plan: `aidlc/spaces/default/intents/261210-supla-tuya-gateway/construction/u7-local-panel/code-generation/code-generation-plan.md`
(kroki 1–14). Metodyka test-after. Panel lokalny (LocalPanel, kontrakt C4)
działa w procesie `gateway run`, w tej samej pętli asyncio co rdzeń, bez
nowego kontenera i bez kroku budowania interfejsu.

### Ukończone elementy

- **Serwer panelu** (`gateway/panel/`): aiohttp z `GuardedTCPSite` i
  `GuardedProtocol` (termin nagłówków 15 s, najwyżej 64 połączenia), API
  REST C4 (`contracts/panel-openapi.yaml`), strumień SSE `/events`
  (kolejka 1000, najwyżej 16 strumieni, `: ping` razem ze zdarzeniem `ping`
  po 15 s ciszy), pliki statyczne w pamięci z gzip i `ETag`, opcjonalne
  HTTPS z powrotem do HTTP (`tls_fallback_http`),
  `GATEWAY_PANEL_PUBLIC_ORIGIN` dla reverse proxy.
- **Bezpieczeństwo**: hasło z `GATEWAY_PANEL_PASSWORD` albo
  `GATEWAY_PANEL_PASSWORD_FILE` (usuwane ze środowiska, proces oznaczony
  jako niezrzucalny), scrypt poza pętlą (najwyżej 2 sprawdzenia, `429 busy`,
  stałe 1 s po błędnym haśle), JWT HS256 z kluczem `/data/panel/jwt.key`
  (sesje przetrwają restart z tym samym hasłem), lista unieważnień, CSRF
  (`X-Requested-With` i `Origin`), ciasteczko `gw_session`, CSP i nagłówki
  bezpieczeństwa, redagowanie, limit 10 komend na 10 s i 3 s między zmianami
  zasilania na urządzenie.
- **Rdzeń i diagnostyka**: rozszerzenia C7 E1–E9 (addytywne, C3 bez zmian),
  wspólny silnik capture (`gateway/diagnostics/capture_engine.py`) dla CLI
  i panelu, start panelu jako ostatni (termin 10 s), zatrzymanie jako
  pierwszy, błąd panelu w `problems` bez wpływu na healthcheck.
- **Interfejs** (`gateway/panel/static/`): czysty JavaScript z JSDoc,
  ekrany S0/S0b/S0c i S1–S7, PL/EN, °C/°F, motyw jasny i ciemny, sprite
  Tabler Icons 3.58.0 (MIT).
- **Obraz, Compose, narzędzia i CI** (krok 13): `MALLOC_MMAP_THRESHOLD_=131072`
  i `EXPOSE 9040` w `Dockerfile`; `**/node_modules/`, `test-results/` i
  `playwright-report/` w `.dockerignore`; `GATEWAY_PANEL_ENABLED`,
  zakomentowane montowanie `./config/tls:/config/tls:ro` i sekret
  `panel_password` w `docker-compose.yml` (bez `mem_limit`, decyzja 3A);
  blok panelu z zaleceniem adresu LAN i hasła w `.env.example`;
  `tools/check_image_files.py` odrzuca `node_modules`, `package.json`,
  `package-lock.json` (poza `/usr/`), `tsconfig.json` i `axe.min.js`;
  `tools/check_workflow_pins.py` sprawdza `node-version` `X.Y.Z` dla
  `actions/setup-node` oraz tag `X.Y.Z` i digest zmiennych `*_IMAGE` w
  `Makefile`; nowy `tools/check_panel_js.py` (zakaz `innerHTML`, `eval` i
  kodu inline, NFR3.14); `tools/check_notices.py` sprawdza SHA-256 z
  `VENDORED.json` i wersje z `tools/panel-ci/package-lock.json`;
  `tools/measure_resources.py --panel-ab` (para A/B z 2 klientami SSE, klucz
  `panel_ab`); `make check` z `lint panel-js` i
  `cov-python cov-cpp panel-browser`, drugim progiem 80% dla
  `gateway/panel/*`, czasem każdego kroku i wyjściem awaryjnym
  `GATEWAY_CHECK_NOT_VERIFIED` (wynik `NOT VERIFIED` i kod 1); w CI
  `make lint panel-js`, nowe zadanie `panel-browser` i artefakt
  `build/resources.json`.
- **Licencje**: wiersze w `THIRD_PARTY_NOTICES.md` dla aiohttp i jego
  zależności (w tym `aiohappyeyeballs` na PSF-2.0), PyJWT, Playwright,
  Tabler Icons (licencja w `gateway/panel/static/icons/LICENSE`), axe-core
  (MPL-2.0, tylko testy, poza obrazem), TypeScript i obrazów `node` oraz
  `playwright/python`.
- **Dokumenty**: `docs/panel.md` i `docs/panel.pl.md` (uruchomienie, hasło i
  `_FILE`, ryzyko `docker inspect`, HTTPS i powrót do HTTP, reverse proxy z
  `GATEWAY_PANEL_PUBLIC_ORIGIN`, zdarzenie SSE `ping`, limity komend,
  ryzyka szczątkowe); punkt 13 w `docs/next-steps/nas-deployment.md`
  (aktualizacja U6 → U7 i powrót).

### Polecenia i testy

| Polecenie | Co sprawdza |
|---|---|
| `make check` | kroki 1–9 blokują, krok 10 (zasoby) tylko raportuje; po każdym kroku jego czas |
| `make cov-python` | 856 testów Pythona (`-m "not browser"`), próg 80% dla całego `gateway` i osobno dla `gateway/panel/*` |
| `make panel-js` | `npm ci --ignore-scripts`, `tsc --checkJs --strict` i 49 testów `node --test` w `NODE_IMAGE` |
| `make panel-browser` | 17 testów Playwright (w tym audyt axe-core WCAG 2.1 A/AA, CSP i XSS, rozmiar strony) z przeglądarką w `PLAYWRIGHT_IMAGE` |
| `make cov-cpp` | 156 testów C++ bez zmian, `gcovr --fail-under-line 80` |
| `make e2e` | 21 testów end-to-end w kontenerze |

Nowe testy: `tests/panel/` (API, SSE, middleware, usługi bezpieczeństwa,
TLS, obudowa połączeń, pliki statyczne, kreator capture),
`tests/core/test_core_panel_extensions.py`,
`tests/diagnostics/test_capture_engine.py`, `tests/test_runtime_panel.py`,
`tests/panel_js/*.test.mjs`, `tests/panel_browser/`; w
`tests/test_tools.py` reguły obrazu U7, `node-version` i zmienne `*_IMAGE`,
`check_panel_js.py`, `VENDORED.json` i lock npm, każdy cel `make check` w
jakimś zadaniu CI, brak `GATEWAY_CHECK_NOT_VERIFIED` w `ci.yml`, wersja
`PLAYWRIGHT_IMAGE` równa wersji z `uv.lock`, `NOT VERIFIED` z kodem
różnym od 0 oraz obliczenia `panel_ab`; w `tests/e2e/test_container.py`
panel odpowiada (`GET /` z CSP), logowanie z plikiem hasła, brak hasła i
tokenu w logach i w środowisku procesu SUPLA, panel wyłączony, a przy
`GATEWAY_PANEL_BIND=192.0.2.1` wpis `panel: start_failed kind=EADDRNOTAVAIL`
przy kontenerze `healthy` bez restartu.

### Czasy `make check`

Pomiar lokalny (WSL, ciepły cache Dockera: tak), 2026-12-12, drzewo
robocze U7 na commicie `85d16a5` (zmiany U7 jeszcze niezapisane):

| Krok | Po U7 (s) | W tym |
|---|---|---|
| 1 repository | 1 | |
| 2 lint and format | 492 | `panel-js` 7 s; reszta to głównie `clang-tidy` |
| 3 types | 0 | |
| 4 dependencies | 0 | |
| 5 secrets | 9 | |
| 6 vulnerabilities | 21 | |
| 7 tests | 126 | `cov-python` 83 s, `panel-browser` 31 s, reszta `cov-cpp` |
| 8 image | 9 | budowa z cache warstw |
| 9 end-to-end | 381 | 21 testów |
| 10 resources | 187 | para A/B kontenerów obok siebie |
| razem | ok. 1226 (20,5 min) | |

Czasów kroków przed U7 nikt wcześniej nie zapisał, a pomiar na commicie
sprzed U7 wymagałby przełączenia drzewa roboczego, więc kolumny „przed U7”
nie ma (`UNVERIFIED`). Wpis Fazy 6 podaje tylko e2e: 18 testów w ok. 5 min.
Przyrost z U7 to więc co najmniej `panel-js` i `panel-browser` (ok. 40 s),
nowe testy Pythona panelu, 3 testy e2e (ok. 1,5 min) i druga połowa pary
A/B w kroku 10 (kontenery A i B działają równolegle, więc krok trwa tyle
co jeden pomiar).

### Wyniki

- `make check`: zielone, kroki 1–10 (2026-12-12).
- Pokrycie Pythona: 94,10% łącznie (9937 instrukcji, 433 niepokryte,
  gałęzie włączone); `gateway/panel/*` osobno 95% (1970 instrukcji,
  70 niepokrytych). Pokrycie C++: 90% linii (2422 z 2670, bez zmian).
- Testy: 856 Pythona, 49 `node --test`, 17 przeglądarkowych, 156 C++,
  21 end-to-end (ok. 6 min 20 s).
- `check_image_files`: OK (7201 plików); obraz 249 461 410 bajtów
  (`docker image inspect`); gitleaks na systemie plików obrazu i na
  historii: brak znalezisk; pip-audit i OSV-Scanner (z
  `tools/panel-ci/package-lock.json`, bez `node_modules`): brak podatności.
- Zasoby (`make resources-quick`, 8 urządzeń, okna 60 s, raport), kontener B
  z panelem i 2 klientami SSE: RSS najwyżej 69,3 MB (budżet 150 MB), CPU
  1,95% bez obciążenia (budżet 2%) i 2,22% z obciążeniem;
  `supla-gateway` 1,88% i 1,85% (budżety 0,5% i 1%): **ponad budżet**
  procesu C++, jak w Fazie 6. `panel_ab`: przyrost CPU procesu `gateway`
  +0 pp bez obciążenia (budżet 0,2) i +0,19 pp z obciążeniem (budżet 0,3),
  RSS +13,3 MB (budżet 25 MB), 0 linii ERROR z `gateway.panel`, w budżecie.
- Niestabilny test `tests/core/test_integration.py::test_eight_devices_from_two_files_without_blocking_the_loop`
  przeszedł we wszystkich przebiegach tej fazy.

### Ograniczenia

- **Odstępstwo czasu komendy:** od ostatniego stuknięcia do początku zapisu
  mija ok. 0,9 s przy wolnej kolejce (600 ms w panelu + 300 ms paczki
  rdzenia), ale gdy urządzenie było właśnie czytane, dochodzi do 500 ms
  `rate_limit.min_interval_ms`, czyli ok. 1,15–1,4 s. To przekracza 1 s z
  NFR2 i jest zaakceptowanym odstępstwem (decyzja autora Q1 A) do pomiaru
  na urządzeniu.
- Panel bez hasła (tryb `open`) pozwala każdemu w sieci sterować
  urządzeniami; domyślny adres `0.0.0.0` nasłuchuje na każdym interfejsie
  NAS (decyzja 2A, zalecenie w `.env.example`).
- Ryzyka szczątkowe opisane w `docs/panel.md`: DNS rebinding w trybie
  `open`, brak blokady logowania, ciasteczko na hoście NAS, hasło z `.env`
  widoczne w `docker inspect`, domyślnie bez HTTPS.
- Interfejs nie ma progu pokrycia JavaScript (brak narzędzia bez kroku
  budowania); moduły z logiką mają testy `node --test`.
- Pomiar A/B uruchamia kontenery A i B równolegle, a nie po kolei, żeby oba
  widziały to samo obciążenie hosta i krok 10 nie wydłużał się o kolejne
  3 min.

### UNVERIFIED

- Czasy kroków `make check` przed U7 (wyżej).
- Pierwszy przebieg CI w GitHub Actions (repozytorium nie ma zdalnego
  repozytorium); timeouty 30, 20 i 45 min do sprawdzenia po nim.
- Czas scrypt na N100 (cel ≤ 500 ms) i pomiar zasobów na NAS (DXP2800);
  liczby są z WSL.
- Zachowanie panelu za reverse proxy autora (nginx albo Caddy).

### REQUIRES_PHYSICAL_DEVICE

- **Pomiar opóźnienia komendy z panelu na prawdziwym klimatyzatorze:** p50 i
  p95 z 20 komend (NFR2.3), w tym przypadek z odczytem w toku (ok. 1,15–1,4 s
  zamiast 1 s). Po pomiarze autor decyduje, czy zmienić 600 ms albo
  `min_interval_ms`.
- Sterowanie z panelu, kreator dodawania urządzenia i capture na
  prawdziwym urządzeniu.

**Przypomnienie dla autora:** sesje P1 (klimatyzator Fresh, rodzina B) i P2
(urządzenie rodziny A) na fizycznych urządzeniach dalej czekają. Instrukcja
krok po kroku jest w sekcji „Instrukcja dla autora: sesje P1 i P2” wpisu
Faz 2 i 4. Kreator capture w panelu prowadzi przez te same kroki co
`gateway capture`, więc sesje można wykonać także z panelu.

### Następny etap

Build and Test jednostki U7 (`panel_ab` z `build/resources.json`, pomiary
na NAS), potem jednostka U8. Równolegle sesje P1 i P2 autora. Warunek
startu: zgoda autora po podsumowaniu A–G tej fazy.

---

## Poprawki P1 po audycie (2026-12-17, poza workflow AI-DLC)

Audyt siedmiu obszarów (idempotencja, IPC, synchronizacja stanu, panel,
profile, wydajność, inne błędy) nie znalazł błędu P0. Ten wpis zamyka trzy
punkty P1. Pozostałe ustalenia (P2, P3) są niżej, w „Następny etap”.

### Ukończone elementy

- **B1, proces SUPLA:** zmiana zrobiona w aplikacji SUPLA, gdy poprzednia
  komenda tego klimatyzatora czekała na wynik, była nadpisywana wynikiem i
  nigdy nie wysyłana. `GatewayApp::ApplyConfirmedAfterCommand`
  (`supla/src/app.cc`) zostawia ją na kanale i zapamiętuje tylko stan
  potwierdzony, więc następny `PollUserChanges` wysyła różnicę jako nową
  komendę (termostat i kanały dodatkowe; tryb harmonogramu bez zmian).
- **B2, rdzeń:** zapis czekający w kolejce nadzorcy mógł trafić do
  urządzenia po tym, jak jego komenda skończyła się `timeout` (urządzenie
  zostaje `online` do 3 błędów albo 30 s). `StateSync._drop_stale_write`
  anuluje taki zapis, gdy każda komenda paczki ma status końcowy;
  `DeviceSupervisor._execute` pomija anulowane zadania
  (`gateway/state/statesync.py`, `gateway/state/supervisor.py`).
- **B5, dokumentacja i profile:** tabela „Sprawdzone na prawdziwym
  urządzeniu” w `README.md` i `README.pl.md` (sekcja `verification`), z
  testem zgodności z profilem; poprawione twierdzenie o sterowaniu tylko
  funkcjami potwierdzonymi na urządzeniu; ograniczenia: zakres 5–40 °C w
  aplikacji SUPLA, suwak wentylatora 0 % = auto, 8 klimatyzatorów przy
  `range_size: 16` (21 przy 6); opis szkicu Teta. Zaktualizowane:
  `docs/user/supla*.md`, `docs/user/install*.md`, `docs/ipc-protocol*.md`,
  `docs/architecture*.md`, ADR 0006, `docs/research/dps-evidence-table.md`,
  `docs/dev/how-to*.md`, `CHANGELOG.md` (sekcja 0.1.1) i steering Kiro
  (`device-profiles.md`, `testing-and-checks.md`, `architecture-map.md`).

### Polecenia i testy

- Nowe testy Pythona: `tests/core/test_state_sync.py`
  (`test_stale_write_is_dropped_after_its_command_timed_out`,
  `test_write_of_a_batch_with_a_live_command_is_kept`),
  `tests/test_profiles.py` (ładowanie i walidacja każdego dostarczonego
  profilu, przypięte możliwości i plan kanałów `AC-like-Fresh`, szkic Teta,
  tabela weryfikacji w README EN i PL, parser tabeli).
- Nowe testy C++: `U6AppTest.SecondChangeWhilePendingIsSentAfterTheResult`,
  `...AfterATimeout`, `SecondChangeOfAnExtraChannelWhilePendingIsSent`.
- Nowe testy B1 i B2 padały bez poprawki (sprawdzone przez cofnięcie zmian
  w kodzie) i przechodzą z nią.
- `make check`.

### Wyniki

- `make check`: OK. Python 885 passed, pokrycie 94,11 %; C++ 161/161,
  pokrycie linii 95 %; testy przeglądarkowe panelu 17 passed; `make e2e`
  23 passed; obraz 249,6 MB.

### Ograniczenia

- Zapis już przekazany do wątku nadzorcy nie jest przerywany; porzucany jest
  tylko zapis, który jeszcze czeka w kolejce.
- Protokół nadal ma jeden, końcowy wynik komendy (bez etapów „przyjęto” i
  „zapisano”); opisano to w `docs/ipc-protocol.md`.

### UNVERIFIED

- Przyczyna zużycia CPU procesu C++ (1,6–1,9 % na WSL2 przy budżecie
  0,5 %): najpewniej timery `supla-device` co 1 ms; wymaga pomiaru `perf`
  albo `strace -c`, najlepiej na NAS.

### REQUIRES_PHYSICAL_DEVICE

- Zapis z bramki dla `target_temperature`, `mode`, `fan_speed`, `swing` i
  `features.fresh_fan` (dziś `device_read`); wilgotność (DP 18) w każdym
  odczycie miała 0.
- Czas potwierdzenia przez prawdziwe urządzenie (wyznacza okno, w którym
  działa poprawka B1).
- Wygląd zakresu temperatury i offline podurządzenia w aplikacji SUPLA.

### Następny etap

P2 z audytu: zakres min/max HVAC z profilu w procesie SUPLA (B4); rosnące
opóźnienie logowania per adres; lista dozwolonych `Host` w trybie panelu bez
hasła; brak ponownej komendy po reconnect w trybie harmonogramu (B8);
`cap_drop`, `no-new-privileges` i `read_only` w Compose. P3: konflikt przy
`command_id` użytym dla innego urządzenia lub innej treści (B3), etykieta
źródła po timeoucie (B7), zatrzymanie timerów `supla-device` przed
zamknięciem procesu (B9), drobne poprawki IPC (B10–B12, B14), trwała lista
wylogowań, pomiar CPU na NAS. Równolegle: test zapisu każdej funkcji Fresh
na urządzeniu (sesja autora) i sesja P2 (rodzina A).

### Podsumowanie A–G

```text
A. Podsumowanie ustaleń
   Audyt: brak P0; P1 to B1 (zgubiona druga zmiana w SUPLI), B2 (spóźniony
   zapis po timeoucie) i B5 (dokumentacja obiecywała więcej, niż sprawdzono
   na sprzęcie). Wszystkie trzy poprawione i pokryte testami.
B. Potwierdzony model SUPLA
   Bez zmian: HVAC_THERMOSTAT_HEAT_COOL, termometr, suwaki (dimmer) dla
   fan_speed, swing i fresh_fan, czujnik wilgotności; jedna komenda na
   urządzenie w toku. FACT: brak setTemperatureRoomMin/Max w supla/src, więc
   aplikacja pokazuje 5-40 °C (B4, P2).
C. Proponowana architektura
   Bez przebudowy. Kolejka nadzorcy porzuca zapis zakończonych komend;
   proces SUPLA nie nadpisuje zmiany użytkownika czekającej na wysłanie.
D. Utworzone pliki
   Zmienione: gateway/state/statesync.py, gateway/state/supervisor.py,
   supla/src/app.cc, supla/src/app.h, supla/tests/app_u6_test.cc,
   tests/core/test_state_sync.py, tests/test_profiles.py, README.md,
   README.pl.md, CHANGELOG.md, PROJECT_STATUS.md, docs/user/supla(.pl).md,
   docs/user/install(.pl).md, docs/ipc-protocol(.pl).md,
   docs/architecture(.pl).md, docs/adr/0006-state-synchronization.md,
   docs/research/dps-evidence-table.md, docs/dev/how-to(.pl).md,
   .kiro/steering/{device-profiles,testing-and-checks,architecture-map}.md.
E. Wyniki buildów i testów
   make check OK: Python 885 passed (94,11 %), C++ 161/161 (95 % linii),
   panel w przeglądarce 17 passed, e2e 23 passed.
F. Ryzyka i UNVERIFIED
   Zapis funkcji innych niż power nie był testowany na urządzeniu; CPU
   procesu C++ ponad budżetem na WSL2 (przyczyna niezmierzona); zakres
   temperatury w aplikacji SUPLA do poprawy (B4).
G. Plan następnej fazy
   Punkty P2 z „Następny etap”. Warunek startu: zgoda autora.
```

---

## Prowadzący kreator capture (2026-12-17, poza workflow AI-DLC)

### Ukończone elementy

- Scenariusz kroków w `gateway/diagnostics/capture_script.py`: stan bazowy
  (włączony, Chłodzenie, 24 °C, wentylator Auto, swing i funkcje dodatkowe
  wyłączone), jedna konkretna wartość na krok (np. 25,5 °C, bieg Low),
  pomiar powrotu do stanu bazowego na końcu każdej funkcji, kroki `setup`
  bez pomiaru (Grzanie przed nastawami grzania). Wartość docelowa jest
  wpisywana automatycznie.
- Źródło wybierane na starcie: `--source smart_life` (domyślnie), `remote`
  albo `both`; w panelu wybór na ekranie startowym. `f` (panel: „Pomiń
  resztę funkcji”) pomija resztę funkcji, ale zostawia powrót do stanu
  bazowego, gdy coś zmieniono.
- Teksty kroków EN i PL w CLI (`guide_*`) i w panelu (`capture_guide.*`);
  test pilnuje kompletności. Plik sesji nadal `format: 1`, nowe pola
  `sources` i `instruction`; kontrakt C4 rozszerzony addytywnie
  (`kind: setup`, `target`, `instruction`, `restore`, `source` startu).

### Polecenia i testy

- `make check`: OK. Python 889 passed (94,13 %), C++ 161/161, panel JS 50,
  panel w przeglądarce 17, e2e 23.

### REQUIRES_PHYSICAL_DEVICE

- Pełna sesja prowadzącego kreatora na klimatyzatorze Fresh (czas, czy
  kolejność kroków nie zostawia zmian z poprzedniej funkcji).

### Następny etap

Tryby diagnostyki: zrobione, zob. sekcję niżej.

## Tryby diagnostyki: weryfikacja, energia, `--base` (2026-12-17, poza workflow AI-DLC)

### Ukończone elementy

- `gateway capture --mode discover|verify|energy`; w panelu menu
  „Narzędzia diagnostyczne” na ekranie S5 (odkrywanie, weryfikacja odczytu,
  weryfikacja zapisu, energia) i wybór trybu na ekranie startowym S6.
- Weryfikacja odczytu: skrypt z profilu urządzenia
  (`gateway/diagnostics/capture_verify.py`), każda wartość każdej funkcji;
  werdykt kroku względem DP z profilu (`match`, `match_with_others`,
  `already_set`, `not_visible`, `mismatch`).
- Weryfikacja zapisu (`--write`, panel „Weryfikacja zapisu”): bramka
  ustawia każdą zapisywalną wartość zwykłą ścieżką komend (nowe żądanie C5
  `command` z `confirmed: true`; w panelu `submit_command` ze źródłem
  `panel`), po wpisaniu id urządzenia albo `--confirm`; użytkownik
  odpowiada tak / nie / nie wiem. Funkcja bez dowodów zapisu jest odrzucana
  przez rdzeń.
- Energia: okno wyłączenia (3 min) i obciążenia (5 min) z odczytami
  gniazdka z pomiarem w kWh; `gateway/diagnostics/energy.py` klasyfikuje
  DP liczbowe (`energy_counter`, `power`) i zgaduje skalę.
- `propose-profile`: sesje energii dodają funkcję ukrytą
  `features.energy_total` / `features.power_current` (nowe opcjonalne pola
  profilu `hidden` i `unit`; dostęp `hidden`, bez kanału SUPLA i kafelka).
  `--base profiles/<id>.yaml` porównuje sesje z profilem
  (`gateway/diagnostics/profile_compare.py`) i zapisuje scaloną kopię do
  `data/diagnostics/proposal-<id>.yaml`; panel ma „Porównaj z profilem”
  (`GET /api/v1/diagnostics/capture/{id}/proposal`).
- Tabela dowodów DP: publiczny model danych rodziny B (tuya-local) jako
  `HYPOTHESIS`, m.in. DP 116 `totalP`, DP 110 `markbit`.
- Dokumentacja EN i PL (capture, panel, how-to, rules), ADR 0005,
  CHANGELOG, steering Kiro (project-rules, device-profiles, panel-ui,
  architecture-map).

### Polecenia i testy

- `make check`: OK. Python 908 passed (94,29 %), C++ 161/161, panel JS 51,
  panel w przeglądarce 17, e2e 23. Potem dodany test przeglądarkowy menu
  narzędzi: `make panel-browser` 18 passed.
- Pomiar zasobów (tylko raport): przy 8 urządzeniach narzędzie wypisało
  „OVER BUDGET (report only)” (CPU średnio 1,7 % przy budżecie 2 %, RSS
  69,2 MB z 150); nie blokuje `make check`.

### REQUIRES_PHYSICAL_DEVICE

- Weryfikacja odczytu i zapisu profilu `AC-like-Fresh` na klimatyzatorze
  Fresh (podniesie DP 2, 4, 5, 102, 113, 114 do `device_confirmed_change`,
  jeśli zapis zadziała).
- Druga sesja energii z gniazdkiem z pomiarem, z domyślnymi oknami 6 i
  10 minut i wszystkimi odczytami (skala DP 116; hipoteza 0,1 W).

### Pierwsza sesja energii i poprawki (2026-12-17, wydanie 0.1.3)

- Sesja z panelu: DP 116 nie jest licznikiem, zmienia się co 2 minuty z
  obciążeniem (73 wyłączony, 33048 grzanie); wpis w
  `docs/research/dps-evidence-table.md`.
- Błąd panelu: „Gotowe” wysyłało wartość pola z chwili narysowania ekranu,
  więc odczyt gniazdka zginął, a kolejnych nie było. Poprawione
  (`doneValue` w `gateway/panel/static/js/screens/capture.js`); pusty
  odczyt zapisuje się jako `skipped`.
- Domyślne okna 6 i 10 minut; skala z odczytów na starcie i po obciążeniu,
  gdy brak środkowego (`meter_window` `off_load`); raport z wartościami DP.

### Nowy wygląd panelu i kreatora (2026-12-17, wydanie 0.1.3)

- Kreator capture: tytuł z nazwą trybu, podtytuł z nazwą klimatyzatora,
  ponumerowane sekcje ekranu startowego, karta „Co teraz zrobić” w każdym
  kroku, wyraźne odliczanie, podsumowanie z tabelą i oznaczeniami wyniku.
- Cały panel: nagłówek w jednym rzędzie, kompaktowe przełączniki, karty,
  kafle z kolorem trybu i przygaszeniem wyłączonego klimatyzatora, karty
  narzędzi diagnostycznych, nazwy ekranów „Sterowanie” i „Urządzenia”,
  uzupełnione polskie tłumaczenia, poprawiony podpis tabeli na telefonie.
- Zasady wyglądu: `.kiro/steering/panel-ui.md`.

### Kafle i widok szczegółów (2026-12-17, wydanie 0.1.4)

- Kafel z okrągłym przyciskiem zasilania, plakietką trybu i panelem
  temperatury zadanej; szczegóły w trzech kartach (główna, „Ustawienia”,
  „Funkcje i odczyty”).
- Teksty prędkości wentylatora i wentylatora świeżego powietrza w obu
  językach; wartość bez tekstu pokazana czytelnie.

### Podgląd harmonogramu SUPLA (2026-12-17, wydanie 0.1.5)

- Proces SUPLA po rejestracji czyta harmonogram tygodniowy kanału HVAC
  (`HvacBase`) i wysyła go mostkiem (nowa wiadomość `schedule`, przypadki
  kontraktu w `contracts/bridge-cases/schedule.jsonl`), potem tylko po
  zmianie (co 5 s) i po nowej sesji mostka.
- Rdzeń trzyma harmonogram tylko w pamięci (`gateway/schedules.py`); panel
  pokazuje go w S3 (karta „Harmonogram SUPLA”, `GET
  /api/v1/devices/{id}/schedule`), tylko do odczytu.
- `UNVERIFIED`: odczyt harmonogramu z prawdziwego konta SUPLA (dni, strefa
  czasowa, zmiana w aplikacji widoczna w panelu).


### Historia temperatury i następna zmiana na kafelku (2026-12-17, wydanie 0.1.6)

- Rdzeń zapisuje historię w `data/history.sqlite3` (`gateway/history.py`):
  odczyt co minutę, zapis co 5 minut przez `VolumeWriter`, retencja 90 dni,
  limit 100 MB, usuwanie razem z urządzeniem, uszkodzony plik odkładany.
- Panel: karta „Historia temperatury” z wykresem SVG (przybliżanie,
  przesuwanie, zaznaczanie, klawiatura), podsumowaniem, tabelą i eksportem
  CSV; ekran S3 ładowany przy pierwszym wejściu (budżet pierwszego ładowania).
- Kafel pokazuje następną zmianę harmonogramu; paleta tetradyczna programów
  i czerwona ramka „teraz” w harmonogramie.
- `UNVERIFIED`: zużycie dysku i pamięci przez historię na NAS po kilku
  tygodniach pracy.

### Kreator „Nowe urządzenie” w panelu (2026-12-17, wydanie 0.1.6)

- Ekran S8 (`#/new-device`, `#/new-device/{id}`), wejścia z S7 („Nowy
  model”) i z narzędzi S5. Sześć kroków: wyszukanie w sieci (UDP, tylko
  nasłuch), dodanie z `diagnostic-only`, połączenie, rozpoznanie (dopasowanie
  do znanych profili, `gateway/profiles/matching.py`), lista funkcji z sesji
  capture, zapis profilu w `data/profiles/` i przełączenie urządzenia,
  zanonimizowany raport JSON.
- API: `POST /discovery`, `GET /diagnostics/{id}/onboarding`,
  `GET /diagnostics/{id}/report`, `POST /diagnostics/capture/{id}/profile`,
  `POST /devices/{id}/profile` (wszystkie wymagają hasła); rdzeń:
  `save_profile`, `change_profile`, `device_hashes`, `ProfileLibrary.reload`.
- Zmiana decyzji projektowej: panel może wywołać `discover` (odczyt) z C5;
  NFR3.19 nadal zabrania `raw_write`. `DeviceBusyError` → `409 busy`.
- Przełączenie profilu tylko dla urządzenia z panelu na `diagnostic-only`
  (bez kanałów SUPLA); urządzenie z `gateway.yaml` zmienia profil w pliku.
- Testy: `tests/test_profile_matching.py`, `tests/panel/test_new_device.py`,
  testy JS kreatora, axe dla S8 (2 motywy × 2 szerokości).
- `UNVERIFIED` / `REQUIRES_PHYSICAL_DEVICE`: wyszukiwanie UDP z kontenera na
  NAS (`network_mode: host`) i pełna ścieżka na nowym fizycznym modelu;
  pojawienie się kanałów w SUPLA Cloud po przełączeniu bez restartu.

### Narzędzia diagnostyczne działającego urządzenia (2026-12-17, wydanie 0.1.7)

- Ekran S9 (`#/diagnostics/{id}/health`, karta w S5): jakość połączenia
  (`CallStats` w nadzorcy: czasy wywołań, błędy według rodzaju, połączenia;
  pasek dostępności z dziennika), sprawdzenie połączenia (odczyt C7 albo
  `reset_device`), nowy `local_key` / identyfikator Tuya / adres urządzenia
  z panelu bez zmiany kanałów (`StateSync.replace_transport`; rozłączone
  urządzenie najpierw testowane), porównanie urządzenia, bramki i SUPLI
  (pola potwierdzone, oczekiwane, opublikowane; kanały planowane wobec
  `channels-registered.json`) i dziennik urządzenia.
- Dziennik: `gateway/journal.py` (subskrypcja zdarzeń rdzenia z surowymi
  DP i obserwator zakończonych komend w StateSync), tabela `events` w
  `data/history.sqlite3`, 7 dni, wyłączany razem z historią.
- Paczka dla zgłoszenia: `GET /diagnostics/bundle` (ZIP; `anonymize` +
  redakcja).
- API (wszystkie w `PASSWORD_ONLY`): `/devices/{id}/journal`,
  `/journal/export`, `/quality`, `/comparison`, `/check-connection`,
  `/connection`, `/diagnostics/bundle`.
- Testy: `tests/test_journal.py`, `tests/panel/test_device_health.py`, testy
  JS S9, axe dla S9.
- `REQUIRES_PHYSICAL_DEVICE`: wymiana klucza po ponownym parowaniu na
  prawdziwym klimatyzatorze; stan kanałów wobec działającego procesu SUPLA.

### Nazwa i zdjęcie klimatyzatora, Diagnostyka, testy (2026-12-18, wydanie 0.1.8)

- S7: „Ustawienia” pod wierszem urządzenia (nazwa, zdjęcie). Urządzenie z
  panelu dostaje nazwę w `devices.panel.yaml`; urządzenie z `gateway.yaml`
  (plik tylko do odczytu) w `data/device-settings.json`
  (`gateway/device_settings.py`) z „Przywróć nazwę z pliku”. Nazwa zmienia
  się na żywo (`StateSync.update_config`, zdarzenie `DeviceUpdated` tylko dla
  panelu); podpisy kanałów w SUPLA Cloud zostają.
- Zdjęcie: JPG/PNG po pierwszych bajtach, SVG sprawdzany (bez DOCTYPE,
  skryptów, `on*`, `foreignObject`, animacji, zewnętrznych odnośników), DXF
  zamieniany na SVG własnym konwerterem (`gateway/media.py`; bez ezdxf, by
  nie dokładać numpy, fonttools i Pillow do obrazu); `data/device-images/`;
  serwowane z `IMAGE_CSP` (sandbox); pokazywane w S3 i S5.
- API: `POST /devices/{id}/name`, `GET/POST/DELETE /devices/{id}/image`
  (zmiany w `PASSWORD_ONLY`), wysyłka strumieniowo do 5 MB w 15 s.
- S5: baner „Nowe urządzenie”, paczka jako narzędzie całej bramki, kafle
  urządzeń (radiogroup).
- Testy po audycie pokrycia: luki rdzenia (historia, porównanie, profile,
  połączenie), obserwator komend, dowody capture, `ApiClient`, przepływy w
  przeglądarce S9, S5, S7 (nazwa, zdjęcie), S8 (przełączenie profilu),
  linia harmonogramu na kafelku, sterowanie wykresem historii.
- Pomiar zasobów (tylko raport): CPU 2,03 % przy budżecie 2 % na 8
  urządzeniach w 60 s.

### Układ S3 i S7 (2026-12-18, wydanie 0.1.9)

- S3: zdjęcie urządzenia jako kafel na lewo od głównej karty (`.detail-top`,
  klasa `has-picture`; od 1100 px obok, węziej nad kartą).
- S7: przycisk „Ustawienia” bez ikony w osobnej kolumnie `devices.col_settings`.
---

### Profil Teta z sesji T1 (2026-12-18, wydanie 0.1.10)

- `profiles/AC-like-Teta.yaml` przepisany z sesji capture T1 (discover,
  Smart Life, protokół 3.5): tryb DP 4 (cyfry), wentylator DP 5, wachlowanie
  DP 31/34, temperatury × 100, eco DP 8, tryb cichy DP 126 do zapisu
  (`device_read`); podświetlenie, dźwięk, health i samoczyszczenie tylko do
  odczytu. Zapis bramki niesprawdzony (`REQUIRES_PHYSICAL_DEVICE`): następna
  jest sesja weryfikacji z zapisem.

### Kopia zapasowa, zmiana DP, kanały SUPLA z panelu (2026-12-18, wydanie 0.1.11)

- Zaszyfrowana kopia `/data` (`gateway/backup.py`, format GWBK 1) z panelu
  S5 i z `gateway backup create | list | verify | restore`; odtworzenie
  przy następnym starcie, zastąpione dane w `restore-previous-<czas>`.
  Dotychczasowe `make backup-data` / `restore-data` zostają.
- Wykrywanie zmiany zestawu DP albo protokołu (`gateway/dp_watch.py`,
  `data/device-dps.json`, trzy równe odczyty): ostrzeżenie w S3, link do
  weryfikacji, „Przyjmij zmianę”.
- S7 „Kanały w SUPLA”: funkcja dodatkowa z kanałem albo tylko w panelu,
  osobno dla urządzenia; `local_only` w profilu jest wartością domyślną.
- Kreator: kroki światła, dźwięku, health, czyszczenia, łagodnego nawiewu i
  „inna funkcja” (każdy model); weryfikacja tylko wybranych funkcji;
  pomiary jako „measured”.
- `UNVERIFIED`: czy SUPLA Cloud przyjmuje nowy kanał znanego urządzenia bez
  włączonej rejestracji; odtworzenie kopii na prawdziwym NAS-ie.

### Poprawki po 0.1.11 (2026-12-18, wydanie 0.1.12)

- Wzorzec DP z dziesięciu odczytów: pierwszy odczyt Fresha po połączeniu
  miał jeden DP i dawał fałszywe ostrzeżenie. Brak DP po ok. godzinie,
  inny protokół po trzech odczytach, nowe DP dołączają same.
- Strumień zdarzeń panelu odbiera wynik przy zamknięciu (koniec wpisów
  „Task exception was never retrieved” w ostatnich błędach).
- S5 w kartach („Cała bramka” nad „Urządzenie”), S7 w trzech sekcjach.
- `.kiro/steering/panel-design.md`: zasady układu i zrzuty 1280/390 px.

### Hipotezy z tuya-local (2026-12-18, wydanie 0.1.13)

- Porównanie profili z 1820 opisami urządzeń tuya-local: Fresh pasuje do
  opisów rodziny „fresh”, Teta do opisów z tym samym identyfikatorem
  produktu (szczegóły w `docs/research/dps-evidence-table.md`).
- Znaczenia z tych opisów są w profilach jako ukryte funkcje
  (`hypothesis`): bez kafla i kanału SUPLA, z nazwą w tabeli surowych DP.
- Krok kreatora „tryb snu”; w S6 karta „Hipotezy do potwierdzenia”
  uruchamia sesję tylko ich kroków i wymienia DP do obserwacji.
- `UNVERIFIED`: każda hipoteza do czasu sesji capture na urządzeniu autora;
  DP 126 Teta (tryb cichy czy tryb snu), DP 16 Teta (odwrócony dźwięk),
  eco Fresha jako bit DP 123.

### Miejsca na kanały SUPLA (2026-12-18, wydanie 0.1.14)

- Zakres urządzenia ma `range_size - 4` miejsc na kanały `features.*`
  (12 przy domyślnym 16); raz dane miejsce zostaje na stałe, także po
  wyłączeniu kanału albo zmianie nazwy funkcji w profilu.
- S7 pokazuje wolne miejsca; przy pełnej puli nowego kanału nie da się
  włączyć (409 `channel_range_full`), a funkcja profilu bez miejsca jest
  błędem w „Ostatnich błędach” S1.
- Potwierdzona hipoteza (`propose-profile --base`) dostaje `local_only:
  true`: kanał w SUPLI to świadomy wybór w S7.

### Wstrzymanie połączenia i przejęcie klimatyzatora (2026-12-19, wydanie 0.1.15)

- S7 „Wstrzymanie połączenia”: bramka zwalnia jedyne lokalne połączenie
  klimatyzatora na 15 min do 2 h (API 1-720 min, `POST
  /devices/{id}/pause`) i łączy się sama; stan tylko w pamięci.
- `tools/dev-takeover.sh api` wstrzymuje urządzenie na NAS-ie na czas
  lokalnego polecenia i oddaje je na końcu; tryb `ssh` zatrzymuje cały
  kontener (dla NAS-a sprzed 0.1.15).
- `UNVERIFIED`: tryb `ssh` i praca z prawdziwym NAS-em; sprawdzone tylko
  testami z lokalnym panelem.
- Waga panelu: zapas ok. 0,5 KB do budżetu 250 KiB; następny krok to
  słowniki ładowane per ekran.

### Tryb TV i słowniki per ekran (2026-12-19, wydanie 0.1.16)

- `#/tv`: pełny ekran z jedną dużą kartą na klimatyzator, obsługa samym
  pilotem (strzałki, OK, +/-, Wstecz); style w `tv.css` ładowanym z ekranem.
- Słowniki: rdzeń `i18n/<język>.json` w pierwszym ładowaniu, teksty ekranów
  S3-S9 w `i18n/<język>/<część>.json`; pierwsze ładowanie lżejsze o ok. 40 KB.
- `UNVERIFIED`: tryb TV na prawdziwym telewizorze; aplikacja Android TV
  czeka na decyzję autora.
- Niestabilny przy obciążeniu: `test_a_changed_dp_set_is_shown_on_the_device_and_accepted`
  (raz w pełnym `make check`; osobno 5/5, pakiet przeglądarki 2 × 30/30).

### Zapisy Fresh i Teta potwierdzone (2026-12-20, wydanie 0.1.17)

- Sprawdzenie autora z 2026-12-19: bramka zapisała każdą zapisywalną
  funkcję Fresh (temperatura, tryb, wentylator, wachlowanie, świeże
  powietrze) i Teta (zasilanie, temperatura, tryb, wentylator, wachlowanie,
  eco, tryb cichy), a klimatyzator się zmienił.
- Profile: `device_confirmed_change` z `physical_confirmation: write`;
  README (pl/en) i `docs/research/dps-evidence-table.md` zgodne.
- Kanały SUPLA i pliki danych bez zmian.

### Bity flag, eco i tryb snu Fresha, ciche komendy (2026-12-20, wydanie 0.1.18)

- Profil: `mask` opisuje jeden bit DP z napisem szesnastkowym flag (DP 123
  rodziny B); zapis zmienia tylko ten bit ostatniej odczytanej wartości.
- AC-like-Fresh: eco (bit `0x0001`) jako przełącznik w panelu i tryb snu
  (DP 105) jako odczyt, z sesji capture 2026-12-20; pozostałe bity DP 123
  z tuya-local (Royal Clima Fresh) jako ukryte hipotezy.
- S7 „Ciche komendy”: każdy zapis czyści też bit dźwięku `0x0010`.
- S3: „niepotwierdzona” tylko przy funkcji bez dowodu poziomu 1-3.
- `UNVERIFIED`: zapis eco przez bramkę.
- Sesja capture 2026-12-21: podświetlenie (`0x0008`), dźwięk (`0x0010`),
  UV (`0x0020`) i łagodny nawiew (`0x8000`, tylko chłodzenie) w profilu
  jako funkcje panelu; ich zapis przez bramkę `UNVERIFIED`.
- Czujniki z tuya-local (kod błędu, filtry, jakość powietrza, PM2.5,
  temperatura eco) jako kafle „niepotwierdzona” w panelu (decyzja autora
  2026-12-21); żaluzje i bity DP 123 jako hipotezy z krokami kreatora.
  `UNVERIFIED`: znaczenie każdego z nich do czasu sesji capture.
- Ciche komendy potwierdzone przez autora 2026-12-21: z włączonym
  ustawieniem klimatyzator nie piszczy przy komendzie z panelu.

### Podświetlenie, UV i łagodny nawiew Fresha, czujniki z tuya-local (2026-12-21, wydanie 0.1.19)

- AC-like-Fresh: podświetlenie (`0x0008`), lampa UV (`0x0020`) i łagodny
  nawiew (`0x8000`, tylko chłodzenie) jako przełączniki w panelu, dźwięk
  (`0x0010`) jako odczyt; z sesji capture 2026-12-21.
- Czujniki z tuya-local (DP 20, 131, 103, 125, 101, 130) jako kafle do
  odczytu z etykietą „niepotwierdzona” (wybór autora); bez kanału SUPLA,
  nie liczą się przy dopasowaniu profilu.
- Kreator capture: kroki dla automatycznej jasności, ochrony przed pleśnią,
  ochrony przed zamarzaniem i położeń żaluzji (DP 126/127).
- S3: kolejność przełączniki, odczyty, odczyty niepotwierdzone; układ na
  telefonie poprawiony.
- Ciche komendy potwierdzone na urządzeniu.
- `UNVERIFIED`: zapis eco, podświetlenia, UV i łagodnego nawiewu przez
  bramkę.

### Czujniki Tety z tuya-local (2026-12-21, wydanie 0.1.20)

- AC-like-Teta: filtr (DP 110), temperatura na zewnątrz (DP 116, × 100),
  wentylator jednostki zewnętrznej (DP 117) i częstotliwość sprężarki
  (DP 119, Hz) jako kafle do odczytu z etykietą „niepotwierdzona” (wybór
  autora); bez kanału SUPLA, poza dopasowaniem profilu.
- `UNVERIFIED`: czy te DP znaczą to, co mówi tuya-local; kasowanie
  komunikatu o brudnym filtrze (tuya-local nie ma takiego DP).

### Wersja bramki w nagłówku panelu (2026-12-21, wydanie 0.1.21)

- Nagłówek panelu pokazuje wersję bramki z `GET /status` obok nazwy (pod
  nią poniżej 1100 px); panel z hasłem pokazuje ją po zalogowaniu.
- Zrzuty 1280, 1100, 800 i 390 px obejrzane; łamanie nagłówka przy 800 i
  1100 px bez zmian względem 0.1.20.

### Osobna karta „Odczyty” na ekranie urządzenia (2026-12-21, wydanie 0.1.22)

- S3: „Funkcje” (obok ustawień) mają przełączniki i stany funkcji tylko do
  odczytu; „Odczyty” na całą szerokość pod nimi mają liczby, teksty i
  wartości „niepotwierdzona” w kolumnach (`isReading` w `device.js`).
- Zrzuty Fresha i Tety w 1280 i 390 px obejrzane.

### Ochrona przed pleśnią i łagodny nawiew Tety (2026-12-21, wydanie 0.1.23)

- AC-like-Teta: ochrona przed pleśnią (DP 9) i łagodny nawiew (DP 123,
  widziany w chłodzeniu) jako przełączniki w panelu (`device_read`,
  `local_only`), z sesji capture 2026-12-21.
- Ta sama sesja: tryb snu ze Smart Life zmienia DP 126; nazwa
  `features.quiet` i kanał SUPLA 5 zostają (decyzja autora). Ukryta
  hipoteza `features.sleep` usunięta.
- `UNVERIFIED`: zapis DP 9 i 123 przez bramkę; DP 110, 116, 117 i 119
  dalej hipotezy.

### Poprawki po przeglądzie projektu (2026-12-22, wydanie 0.1.24)

- Start procesu SUPLA nie wysyła komendy: `StartCloud` po `Begin` ponownie
  stosuje stan potwierdzony (`supla/tests/hvac_restart_test.cc`).
- Harmonogram zostaje włączony po restarcie (`<kanał>_gw_sched_on` w
  `data/supla/config.json`); odliczanie przeżywa potwierdzenie komendy, ale
  nie restart bramki.
- Wykładnik odstępu ponownych prób jest ograniczony (klimatyzator wraca po
  dowolnie długiej przerwie). Zerwanie połączenia zgłasza `on_lost`; zapis
  jest powtarzany raz i tylko po `TransportNotSentError`.
- `gateway health` ładuje tylko `gateway/healthcheck.py`; obraz ma
  skompilowane moduły Pythona.
- Panel S3: stałe miejsce każdej funkcji (`FEATURES` w `device.js`).
- `UNVERIFIED`: restart, harmonogram i odliczanie na prawdziwym
  klimatyzatorze.

### Dalsze poprawki po przeglądzie (2026-12-22, wydanie 0.1.25)

- Zmiany urządzeń i ich plików idą kolejno (`_one_change_at_a_time` w
  `gateway/core.py`; `tests/core/test_concurrent_changes.py`).
- Historia: pełny dysk lub błąd wolumenu nie odkłada pliku; próbki czekają w
  pamięci (do 20 000), otwarcie jest ponawiane co 5 minut. Wynik
  `quick_check` jest sprawdzany.
- Linia logu procesu SUPLA powyżej 64 KiB jest pomijana z ostrzeżeniem i nie
  przerywa nadzoru.
- Panel bez hasła obsługuje tylko adresy lokalne i hosty z
  `GATEWAY_PANEL_PUBLIC_ORIGIN` (DNS rebinding).

### Trzecia grupa poprawek po przeglądzie (2026-12-22, wydanie 0.1.26)

- Przywracanie kopii odkłada stare pliki `history.sqlite3-wal`, `-shm` i
  `-journal`; kopia ponad limity przywracania jest odrzucana przy tworzeniu;
  rodzaj magazynu sekretów jest czytany z `store.enc`.
- Brak `identity` przy zarejestrowanych kanałach zatrzymuje proces SUPLA
  (`identity_missing`). Nowe urządzenie wymaga usunięcia także
  `channels-registered.json`.
- Częściowo wysłany komunikat do rdzenia kończy połączenie i proces łączy
  się ponownie.
- Historia: zły zegar usuwa najwyżej jeden dzień próbek na godzinę.
- DXF: ogromny kąt łuku nie zawiesza konwersji.
- Podgląd surowych wartości: ping liczony od ostatniego zapisu do klienta.
- `release.yml` publikuje obraz dopiero po kontrolach z `ci.yml`
  (`workflow_call`).

### Obraz arm64 i zrzuty w README (2026-12-22, wydanie 0.1.27)

- `release.yml` buduje i testuje amd64 i arm64 na maszynach o tej
  architekturze (`ubuntu-24.04`, `ubuntu-24.04-arm`), wysyła `X.Y.Z-<arch>`,
  a `X.Y.Z` i `latest` łączą oba obrazy. `ci.yml` sprawdza obie architektury.
- Na płytce ARM z prawdziwym klimatyzatorem nie sprawdzono
  (`REQUIRES_PHYSICAL_DEVICE`).
- Zrzuty panelu (`docs/img/`) powstały na symulowanych urządzeniach.

### Zakres temperatur i szukanie urządzeń 3.5 (2026-12-22, wydanie 0.1.28)

- Kanał HVAC dostaje zakres z profilu (`GatewayHvac::SetRange`); to parametr
  tylko do odczytu, więc biblioteka poprawia go w SUPLA Cloud po rejestracji.
- Biblioteka odrzuca cały harmonogram z jednym programem spoza zakresu,
  dlatego programy z chmury i z pliku są przesuwane do granicy.
- W trybie auto obie nastawy mieszczą się w zakresie; z SUPLI da się ustawić
  17–30 °C.
- `discover` wysyła co 2 s zapytanie na port 7000 (`REQ_DEVINFO`), na które
  czekają urządzenia z protokołem 3.5.
- `release.yml` zostawia na ghcr.io cztery najnowsze wersje
  (`tools/prune_images.py`).
- `UNVERIFIED`: zakres i harmonogram w aplikacji SUPLA, szukanie urządzenia
  3.5 w prawdziwej sieci, pierwsze sprzątanie obrazów.

### Informacja o nowej wersji (2026-12-22, wydanie 0.1.29)

- `gateway/updates.py`: minutę po starcie, a potem raz dziennie (po błędzie co
  godzinę) lista wersji obrazu z ghcr.io, bez logowania i bez danych bramki.
  `GATEWAY_UPDATE_CHECK=false` wyłącza sprawdzanie.
- Panel: karta „Wersja bramki” na ekranie Status, kropka w menu, pomoc „Jak
  zaktualizować bramkę?”.
- SUPLA Cloud: `check_update` / `update_info` w C3 i
  `supla/src/update_check.cc`. Ustawiana jest tylko flaga urządzenia, bez
  polityki aktualizacji; protokół zostaje w wersji 27. „Zaktualizuj firmware”
  w SUPLA Cloud jest odrzucane.
- Niesprawdzone na żywo: przyciski na stronie bramki w SUPLA Cloud.
- Etap 2 (aktualizacja przyciskiem przez pomocnika na NAS-ie): niezaczęty.

### Plan na później: termometr z pokoju i SupLAN (2026-12-22)

- `docs/next-steps/suplan-and-room-sensor.md`: termometr spoza
  klimatyzatora mówi mu „grzej” albo „nie grzej” (dwa progi), źródła
  temperatury, stan SupLAN i etapy. Niezaczęte; wersja bez kodu to reakcje w SUPLA Cloud.

### Ciche komendy Tety (2026-12-22, wydanie 0.1.30)

- AC-like-Teta: `quiet_command` z DP 16 = `false`; ustawienie „Ciche komendy”
  w S7, domyślnie wyłączone.
- `UNVERIFIED`: czy Teta wtedy milknie. Jeden opis w tuya-local podaje
  odwrotne znaczenie DP 16; wtedy w profilu trzeba ustawić `value: true`.

### Położenie żaluzji, rysunki w ustawieniach i drugie zdjęcie (2026-12-22, wydanie 0.1.31)

- AC-like-Fresh (DP 126 i 127) i AC-like-Teta (DP 31 i 34, wspólne z
  wachlowaniem): po pięć położeń góra–dół i lewo–prawo, `local_only`, bez
  kanału SUPLA. Pole profilu `read_as` sprawia, że na Tecie położenie czyta
  się jako wachlowanie wyłączone i odwrotnie.
- `UNVERIFIED` na obu urządzeniach: czy żaluzje ustawiają się zgodnie z
  opisem. Na Freshu tuya-local nazywa osie odwrotnie niż sprawdzenie autora.
- Drugie, niewymagane zdjęcie urządzenia „gdy wyłączony” (`image_off`,
  `POST /devices/{id}/image?power=off`); jedyne zdjęcie widać zawsze.
- Panel S3: rysunki na kaflach „Ustawień” (`option-picture.js`), „Odczyty”
  pod „Funkcjami” na szerokim ekranie.

### Łagodna zmiana zdjęcia i odświeżanie panelu (2026-12-23, wydanie 0.1.32)

- Dwa zdjęcia urządzenia przenikają się przez 0,8 s (`components/picture.js`,
  `plus-lighter`: wspólna część nie przygasa); bez animacji przy ograniczeniu
  ruchu w systemie.
- `services/version.js`: gdy `GET /status` poda inną wersję niż przy starcie
  strony, panel wczytuje się od nowa; nie podczas wpisywania, w oknie
  dialogowym, w S7 ani w kreatorach. Działa od następnej aktualizacji.

### Ustawienia przy wyłączonym klimatyzatorze (2026-12-23, wydanie 0.1.33)

- Zgłoszenie autora: świeże powietrze ustawione w panelu przy wyłączonym
  Freshu uruchomiło urządzenie i pokazało E0. `FACT` (log bramki): zapisany
  został tylko DP 102, a DP 1 został `false`. Przyczyna E0: `UNVERIFIED`.
- Decyzja autora: wszystkie ustawienia czekają na włączenie. `StateSync`
  zapamiętuje je (`HeldValue`, `data/held-settings.json`) i zapisuje 2 s po
  odczycie `power` = `true`; SUPLA pokazuje zapamiętane wartości.
- Do sprawdzenia na urządzeniach: Fresh i Teta, włączenie z panelu, SUPLI i
  pilota.

### Języki panelu (2026-12-23, wydanie 0.1.34)

- Jedna lista języków: `services/languages.js`; język z `complete: false`
  dostaje angielskie teksty tam, gdzie brakuje własnych; przy ponad trzech
  językach przełącznik jest listą. Przepis: `docs/dev/how-to.pl.md`.
- Obrazy 0.1.32 i 0.1.33 nie trafiły na `ghcr.io`: zawiodły testy zależne od
  czasu (limit 50 ms na serwerze GitHuba, odpowiedź `docker exec` z zabijanego
  kontenera), oba poprawione.

### Zużycie energii Tety i nazwy DP (2026-12-23, wydanie 0.1.35)

- `gateway/energy.py` sumuje okna pomiaru z DP 127–129 (`profile.energy`):
  dzisiaj, wczoraj i 30 dni w „Odczytach”; historia ma widok energii (średnia
  moc, zużycie na godzinę albo dzień, CSV). `HYPOTHESIS`: skala DP 127, do
  porównania z licznikiem energii (`REQUIRES_PHYSICAL_DEVICE`).
- Kafle częstotliwości sprężarki i wentylatora zewnętrznego ukryte: urządzenie
  nie odnawia tych wartości podczas pracy.
- `profile.known_dps`: nazwy DP, które nie są funkcjami, w tabeli surowych DP.
- Brak DP w odczycie wyłączonej jednostki nie jest już zmianą zestawu DP.

## Dokumentacja (poza AI-DLC)

Nowe dokumenty (EN i PL): `README.md`, `docs/user/` (index, install, tuya-keys, device-discovery-and-capture, supla, panel, operations, troubleshooting), `docs/dev/` (index, development, how-to, rules) i pliki steering Kiro `.kiro/steering/{project-rules,architecture-map,testing-and-checks,device-profiles,panel-ui}.md`.

---

## Szablon podsumowania A–G

Po każdej fazie autor dostaje podsumowanie w tym układzie (pierwsze zadanie
w opisie projektu):

```text
A. Podsumowanie ustaleń
B. Potwierdzony model SUPLA
C. Proponowana architektura
D. Utworzone pliki
E. Wyniki buildów i testów
F. Ryzyka i UNVERIFIED
G. Plan następnej fazy
```

Zasady wypełniania:

- A–C: tylko twierdzenia z etykietą `FACT` (ze źródłem) albo jawnie
  oznaczone `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.
- D: ścieżki plików utworzonych albo zmienionych w fazie.
- E: polecenia i ich wynik (liczba testów, pokrycie, kroki pominięte z
  powodem).
- F: ryzyka, otwarte pytania i wszystko, co ma wpływ na kolejną fazę.
- G: zakres następnej fazy i warunek startu (np. zgoda autora).
