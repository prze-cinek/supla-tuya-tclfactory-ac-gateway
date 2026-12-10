# ADR 0002: Język integracji z SUPLĄ

- **Status:** zaakceptowany (autor, po podsumowaniu A–G Faz 0 i 1)
- **Data:** 2026-12-10
- **Wymagania:** ograniczenie z `requirements.md` (własna aplikacja C++ na
  `supla-device`), FR5.1, NFR11, `tech-stack-decisions.md` („C++ na
  `supla-device`, potwierdza ADR języka w Fazie 1”)
- **Źródła:** `docs/research/supla-device-analysis.md` („SDA”),
  `docs/research/supla-hvac-model.md` („HVM”),
  `docs/research/licensing.md` („LIC”)

Etykiety: `FACT`, `UNVERIFIED`, `HYPOTHESIS`, `REQUIRES_PHYSICAL_DEVICE`.

Uwaga o numeracji: opis projektu planował w Fazie 3 `0002-process-architecture.md`.
Plan U1 (Step 10) przydziela numer 0002 decyzji o języku; ADR architektury
procesów dostanie kolejny wolny numer w Fazie 3.

## Kontekst

Proces SUPLA musi zarejestrować urządzenie w SUPLA Server, utrzymać
połączenie TLS, wystawić kanał HVAC i podurządzenia (ADR 0001) i rozmawiać z
procesem Pythona przez Unix Domain Socket (C3). Reszta bramki (TinyTuya,
profile, stan) jest w Pythonie.

Fakty:

- `supla-device` jest biblioteką C++, która sama obsługuje sieć, protokół i
  ponowne łączenie; kod urządzenia ma się z nią integrować, a nie ją obchodzić
  (`FACT`, SDA 3.3; `LLM.md`).
- Biblioteka działa na Linuksie i daje funkcje CMake do zbudowania własnej
  aplikacji (`FACT`, SDA 1.3, 2.2).
- Biblioteka ma API podurządzeń, ręcznej numeracji kanałów i HVAC (`FACT`,
  SDA 5.2, 6.1–6.4; `supla-hvac-model.md` 1.1–1.6).
- Biblioteka jest na GPL-2.0 (plik `LICENSE`), z nagłówkami
  GPL-2.0-or-later w plikach (`FACT`, LIC 2.1–2.2).

## Decyzja

Proces SUPLA to własna aplikacja C++17 zbudowana CMake na `supla-device`
`v26.12` (submoduł `third_party/supla-device`), bez zmian w kodzie
biblioteki. Kod własny w `supla/` jest na MIT, a binarka jako całość jest
rozpowszechniana na warunkach GPL (sekcja „Konsekwencje”).

Część B planu (Step 21) może więc zostać w opisanej formie.

## Rozważone alternatywy

### A. C++ na `supla-device` (wybrane)

- Plusy: oficjalna biblioteka SUPLI; pełne API HVAC, podurządzeń i
  numeracji; obsługa TLS i ponownego łączenia; zgodne z ograniczeniem z
  `requirements.md`.
- Minusy: drugi język w repozytorium (CMake, `clang-tidy`, GoogleTest,
  `gcovr`); licencja GPL dla binarki; budowa pobiera zależności przez
  `FetchContent` (SDA 2.3).

### B. sd4linux z konfiguracją YAML i typem `HvacRemote`

Gotowy program `supla-device-linux`, sterowany plikami albo MQTT.

- Plusy: brak własnego kodu C++.
- Minusy: YAML nie daje podurządzeń (`FACT`, SDA 6.5); wymiana danych przez
  pliki albo MQTT, a MQTT nie może być wymagany w działaniu bramki (opis
  projektu); `HvacRemote` nie zna trybów `dry` i `fan` (`FACT`, HVM 1.8);
  tożsamość w magazynie bez zapisu atomowego (SDA 4.6–4.7).
- Odrzucone.

### C. Własna implementacja protokołu SUPLA w Pythonie

- Plusy: jeden język.
- Minusy: brak oficjalnej biblioteki Pythona dla urządzeń
  (`UNVERIFIED`: nie znaleziono w przeczytanych źródłach); trzeba by
  odtworzyć protokół SRPC z `proto.h`, TLS i rejestrację, a każda zmiana
  protokołu wymagałaby ręcznej pracy. Sprzeczne z ograniczeniem z
  `requirements.md`.
- Odrzucone.

### D. Osadzenie Pythona w procesie C++ (jeden proces)

- Plusy: brak IPC.
- Minusy: TinyTuya i reszta Pythona w jednym procesie z kodem GPL utrudnia
  rozdzielenie licencji (LIC 5.4) i izolację awarii; to decyzja o
  architekturze procesów, a nie o języku. Odrzucone w tym ADR; porównanie
  wariantów procesów jest w ADR architektury procesów (Faza 3).

## Konsekwencje

- **Licencje.** Binarka `supla-gateway` łączy kod MIT z kodem GPL, więc przy
  rozpowszechnianiu podlega GPL i trzeba udostępnić jej pełne źródła
  (`HYPOTHESIS`, LIC 3.1–3.3). OpenSSL 3 (Apache-2.0) jest zgodny tylko z
  GPL-3.0, więc korzystamy z klauzuli „or later” z nagłówków plików
  (`HYPOTHESIS`, LIC 4.3). Proces Pythona zostaje na MIT, bo komunikuje się z
  procesem C++ tylko przez socket (`HYPOTHESIS`, LIC 5.4). Dopóki obraz jest
  tylko lokalny, obowiązki z GPL nie powstają (`HYPOTHESIS`, LIC 3.4).
- **Budowa.** Obraz potrzebuje etapu `builder-cpp` z kompilatorem, OpenSSL i
  `yaml-cpp`; etap `runtime` ma tylko biblioteki uruchomieniowe.
- **Zależności z `FetchContent`.** `nlohmann/json`, `cxxopts` i `MQTT-C` są
  pobierane przy konfiguracji CMake i przypięte do tagów, a nie do SHA
  (`FACT`, SDA 2.3). To kłóci się z SD7 (budowa bez sieci do repozytoriów
  źródłowych, przypięcie do niezmiennych wersji). Rozwiązanie przyjęte przez
  autora (`docs/next-steps/part-b-plan-adjustments.md`, punkt 1): te trzy
  biblioteki są submodułami w `third_party/` przypiętymi do SHA tagów, a
  budowa podaje je CMake przez `FETCHCONTENT_SOURCE_DIR_<NAZWA>` z
  `FETCHCONTENT_FULLY_DISCONNECTED=ON`.
- **Jakość.** Kod C++ podlega `clang-format` (Google), `clang-tidy` i progowi
  pokrycia 80% (`gcovr`), zgodnie z `team.md`.
