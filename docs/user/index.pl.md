# Instrukcje dla użytkownika

Te instrukcje prowadzą od pustego katalogu do klimatyzatorów w aplikacji
SUPLA. Są pisane dla osób, które nie są programistami; każde polecenie można
skopiować tak, jak jest. Wersja angielska to `docs/user/index.md` i ma te
same sekcje.

<!-- section: order -->
## Proponowana kolejność

Nie masz czasu? [Szybki start](quickstart.pl.md) prowadzi przez wszystko
poniżej w jednej instrukcji, z kreatorem „Nowe urządzenie” w panelu.

1. [Instalacja](install.pl.md): zbudowanie albo skopiowanie obrazu,
   katalogi, konfiguracja i pierwsze uruchomienie.
2. [Identyfikator urządzenia i klucz lokalny](tuya-keys.pl.md): dwie
   wartości, których potrzebuje każdy klimatyzator, i wpisanie ich do `.env`.
3. [Wyszukanie i opisanie urządzenia](device-discovery-and-capture.pl.md):
   znalezienie klimatyzatora w sieci i, dla nowego modelu, zebranie dowodów
   kreatorem capture.
4. [SUPLA](supla.pl.md): połączenie bramki z kontem SUPLA Cloud i
   przełączenie urządzenia na profil roboczy.
5. [Panel lokalny](panel.pl.md): hasło, adres i co robi każdy ekran.
6. [Codzienna obsługa](operations.pl.md): stan, logi, aktualizacje, kopie
   zapasowe.
7. [Rozwiązywanie problemów](troubleshooting.pl.md): objaw, przyczyna i
   naprawa.

<!-- section: words -->
## Słowa używane w instrukcjach

| Słowo | Znaczenie |
|---|---|
| host | komputer, na którym działa Docker (NAS albo komputer z Linuksem) |
| katalog bramki | katalog na hoście z `docker-compose.yml`, `.env`, `config/` i `data/` |
| DP | punkt danych klimatyzatora, numerowana wartość, np. DP 1 = zasilanie |
| profil | plik, który mówi, co znaczy każdy DP i które DP wolno zapisywać |
| capture | prowadzona sesja, która zapisuje, który DP zmienia się po zmianie jednego ustawienia |
| `<host>` | adres hosta, w przykładach np. `192.0.2.20` |

Wszystkie adresy, identyfikatory i klucze w instrukcjach są zmyślone
(`192.0.2.x`, `test-ac-1`, `<local_key>`). Własne wartości wpisuj tylko do
swojego `.env` i `config/gateway.yaml`, nigdy do plików, które komuś
wysyłasz.

<!-- section: more -->
## Więcej informacji

- Techniczny opis panelu: `docs/panel.pl.md`.
- Budowa bramki: `docs/architecture.pl.md`.
- Starsze, bardziej szczegółowe notatki o NAS: `docs/next-steps/nas-deployment.md`.
- Dokumentacja programisty: `docs/dev/index.pl.md`.
