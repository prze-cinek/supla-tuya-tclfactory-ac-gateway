# Stan projektu

Bramka SUPLA dla klimatyzatorów opartych na Tuya (lokalnie przez Tuya LAN,
bez chmury w normalnej pracy). Ten plik jest aktualizowany po każdej fazie
(FR12.1, BR8.2). Każdy wpis fazy ma te same sekcje: ukończone elementy,
polecenia i testy, wyniki, ograniczenia, `UNVERIFIED`,
`REQUIRES_PHYSICAL_DEVICE` i następny etap. Po każdej fazie powstaje też
podsumowanie A–G według szablonu na końcu pliku.

Oznaczenia w dokumentach badawczych i ADR:

- `FACT`: potwierdzone źródłem (plik i tag albo link).
- `UNVERIFIED`: nie udało się potwierdzić ze źródeł.
- `HYPOTHESIS`: przypuszczenie do sprawdzenia.
- `REQUIRES_PHYSICAL_DEVICE`: da się potwierdzić tylko na fizycznym urządzeniu.

| Faza | Stan | Commit |
|---|---|---|
| Faza 0: szkielet repozytorium, narzędzia, CI | ukończona | `phase-0: repository skeleton, tooling and CI` |
| Faza 1: badania SUPLA i Z2S, licencje, ADR 0001 i 0002 | ukończona, czeka na decyzję autora | `phase-1: SUPLA and Z2S research, licensing, ADR 0001 and 0002` |
| Walking skeleton (część B jednostki U1) | czeka na zgodę autora po Fazie 1 | — |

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
