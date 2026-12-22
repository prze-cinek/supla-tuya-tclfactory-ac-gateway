# Rozwiązywanie problemów

Znajdź objaw, sprawdź przyczynę, zastosuj naprawę. Polecenia uruchamiaj w
katalogu bramki na hoście. Wersja angielska to
`docs/user/troubleshooting.md` i ma te same sekcje.

<!-- section: first -->
## Pierwsze spojrzenie

```bash
docker compose ps
docker compose logs --tail 100
docker exec supla-tuya-gateway gateway status --lang pl
```

Linia logu z `ERROR` albo `WARNING` i lista `problems` w `gateway status`
zwykle nazywają przyczynę.

<!-- section: container -->
## Kontener i start

| Objaw | Przyczyna | Naprawa |
|---|---|---|
| Kontener kończy się kodem 78; log mówi `data directory /data is not writable` i `chown -R 10001:10001` | Katalog `data` należy do roota (utworzył go Docker albo został skopiowany) | `docker compose down`, potem `sudo chown -R 10001:10001 data && sudo chmod 0700 data`, potem `docker compose up -d` |
| Kod 78 z komunikatem o `gateway.yaml` | Konfiguracja ma błąd, który zatrzymuje bramkę; komunikat nazywa pole i oczekiwany format | Popraw `config/gateway.yaml` (wcięcia, cudzysłowy, nazwy pól; porównaj z `docs/user/install.pl.md`), potem `docker compose up -d` |
| Kontener nie działa; `ls -l config/gateway.yaml` pokazuje katalog (`d` na początku) | `docker compose up` uruchomiono, zanim plik istniał, więc Docker utworzył katalog | `docker compose down`, `sudo rmdir config/gateway.yaml`, `cp config/gateway.example.yaml config/gateway.yaml`, popraw plik, `docker compose up -d` |
| Kontener nie startuje sam po restarcie hosta | Compose nie ma polityki restartu | `docker compose up -d` |
| Kontener `unhealthy`; `gateway status` pokazuje `supla_process: blocked` | Plik w `data/supla/` jest uszkodzony, brakuje pliku `identity` już zarejestrowanej bramki albo reset tożsamości został przerwany; linia logu nazywa plik | Zrób to, co podpowiada `gateway status`; zwykle przywróć ten plik albo całą kopię (`docs/user/operations.pl.md`), potem `docker compose restart` |

<!-- section: devices -->
## Klimatyzator

| Objaw | Przyczyna | Naprawa |
|---|---|---|
| Urządzenie `auth_error` | Zły `local_key` (urządzenie sparowano ponownie), zły `device_id` albo zła `protocol_version` | Zdobądź klucz ponownie (`docs/user/tuya-keys.pl.md`), sprawdź obie zmienne w `.env` i wersję z `gateway discover`, potem `docker compose up -d` |
| Urządzenie długo `offline` albo `connecting` | Zmienił się adres IP, urządzenie nie ma zasilania albo Wi-Fi, albo inny klient zajmuje połączenie lokalne | Sprawdź adres przez `gateway discover`, ustaw rezerwację DHCP, popraw `connection.address`, `docker compose restart` |
| `auth_error` albo `offline`, gdy aplikacja Smart Life jest otwarta w tej samej sieci | Aplikacja może zajmować połączenie lokalne urządzenia (`HYPOTHESIS`) | Zamknij aplikację na telefonach w sieci domowej, potem `gateway reset-device --device <id>` |
| Urządzenie `config_error` | Brak zmiennej w `.env`, nieznana nazwa profilu albo błędny wpis; komunikat nazywa zmienną albo pole | Popraw `.env` albo `config/gateway.yaml`, potem `docker compose up -d` |
| Zmiana w SUPLI albo w panelu wraca po kilku sekundach | Urządzenie jej nie potwierdziło (wyłączone, niedozwolona wartość, funkcja niezapisywalna w profilu) | Włącz urządzenie; sprawdź `gateway status`; zapisywać można tylko funkcje z dowodem w profilu |

<!-- section: capture -->
## Diagnostyka i capture

| Objaw | Przyczyna | Naprawa |
|---|---|---|
| Krok capture kończy się jako `not_visible_locally` | Urządzenie było wyłączone; zmieniono ustawienie przed pytaniem; wartość z polecenia była już ustawiona (klimatyzator nie był w stanie bazowym); albo ustawienia nie widać w protokole lokalnym | Ustaw stan bazowy, który kreator wypisuje na starcie, trzymaj urządzenie włączone, czekaj na pytanie, zrób jedną zmianę, powtórz funkcję (`--steps <nazwa>`) |
| Prawie każdy DP jest na liście „tła” | Starszy obraz bez scalania częściowych odczytów: na protokole 3.3 odczyt czasem ma tylko część DP | Zaktualizuj obraz (`docs/user/operations.pl.md`) i powtórz capture |
| `gateway capture` o nic nie pyta albo od razu się kończy | `docker exec` bez `-it` | `docker exec -it supla-tuya-gateway gateway capture --device <id>` |
| Weryfikacja: `weryfikacja go wymaga` / w panelu „To urządzenie nie ma używalnego profilu” | Urządzenie ma `diagnostic-only` albo profil został odrzucony | Najpierw `--mode discover`, zbuduj profil, dodaj go do obrazu, potem weryfikuj |
| Weryfikacja zapisu: krok pokazuje `komenda bramki: rejected` | Funkcja nie ma w profilu dowodów zapisu (`unconfirmed_function`) albo wartość jest poza zakresem; nic nie zostało wysłane | Normalne dla funkcji tylko do odczytu; najpierw potwierdź funkcję sprawdzeniem odczytu |
| Energia: „Żaden DP nie śledził obciążenia” | Sprężarka nie pracowała (w pokoju już było chłodno) albo urządzenie nie raportuje energii | Powtórz w cieplejszym pokoju albo w Grzaniu 30 °C; model może nie mieć licznika energii |
| Capture albo diagnostyka w panelu odrzucone z `password_required` | Panel nie ma hasła (tryb open) | Ustaw hasło panelu (`docs/user/panel.pl.md`) |

<!-- section: supla -->
## SUPLA

| Objaw | Przyczyna | Naprawa |
|---|---|---|
| `gateway status` pokazuje rejestrację `error` z `not_configured` | `SUPLA_EMAIL` albo `SUPLA_SERVER` jest puste | Ustaw obie w `.env`, `docker compose up -d` |
| Rejestracja `rejected_*`; bramka się nie łączy, także po restarcie | Rejestracja nowych urządzeń była wyłączona w SUPLA Cloud albo urządzenie tam usunięto; bramka trzyma znacznik odrzucenia | Włącz rejestrację w SUPLA Cloud, potem `gateway supla-identity reset --confirm "<gateway.name>"` (`docs/user/supla.pl.md`, punkt 8) |
| Brak kanałów w SUPLI dla klimatyzatora | Urządzenie dalej ma `diagnostic-only` | Ustaw profil roboczy i uruchom ponownie (`docs/user/supla.pl.md`, punkt 3) |
| Kanały nie mają nazw | Obraz sprzed domyślnych nazw kanałów albo SUPLA Cloud zachował wcześniejszą pustą nazwę | Zaktualizuj obraz; nadaj nazwy w aplikacji SUPLA; nazwy nadane tam zostają |
| Termostat pokazuje `OFF`, choć urządzenie działa | Tryb osuszania albo wentylatora (nieobsługiwany przez bibliotekę SUPLA) | Tak ma być; wybierz inny tryb, potem `OFF` (`docs/user/supla.pl.md`, punkt 7) |
| Harmonogram startuje godzinę albo dwie za wcześnie | Kontener liczy w UTC | `TZ=Europe/Warsaw` (Twoja strefa) w `.env`, `docker compose up -d` |

<!-- section: panel -->
## Panel

| Objaw | Przyczyna | Naprawa |
|---|---|---|
| Panel otwiera się na komputerze z WSL, ale nie z tabletu | WSL 2 w trybie NAT nie jest osiągalny z sieci | Sieć lustrzana albo `netsh interface portproxy` (`docs/user/install.pl.md`, punkt 8) |
| Panel nie otwiera się z żadnego urządzenia | Panel wyłączony, port zajęty albo w `GATEWAY_PANEL_BIND` adres, którego host nie ma; `gateway status` pokazuje `panel: start_failed kind=<powód>` | Sprawdź `GATEWAY_PANEL_ENABLED`, `ss -ltnp \| grep 9040`, popraw `GATEWAY_PANEL_BIND`, `docker compose up -d` |
| Pasek „brak hasła” na każdym ekranie | Tryb open bez hasła | Ustaw hasło (`docs/user/panel.pl.md`, punkt 1) |
| Ostrzeżenie `password_short` | Hasło ma mniej niż 8 znaków | Użyj dłuższego hasła |
| Panel wszędzie odpowiada 503 | Tryb `misconfigured`: pliku z hasłem nie da się przeczytać albo jest pusty | Popraw plik (właściciel 10001, prawa 0400, niepusty), `docker compose restart` |
| Ostrzeżenie `tls_fallback_http kind=<powód>` | Plików TLS nie da się użyć: `missing_variable`, `unreadable_file`, `mismatched_pair`, `encrypted_key` albo `invalid_file` | Popraw pliki albo zmienne (`docs/user/panel.pl.md`, punkt 4), `docker compose up -d` |
| Panel bez hasła otwiera się, ale nie pokazuje urządzeń (403) pod nazwą typu `nas.example.com` | Bez hasła działają tylko adresy lokalne | Ustaw hasło, otwórz panel po adresie IP albo dopisz adres do `GATEWAY_PANEL_PUBLIC_ORIGIN` |
| Zmiany przez reverse proxy kończą się 403 | Brak albo zła wartość `GATEWAY_PANEL_PUBLIC_ORIGIN` (`public_origin_invalid`) | Ustaw dokładnie ten adres, którego używa przeglądarka, `docker compose up -d` |
| Pasek „Brak połączenia z bramką” | Przeglądarka straciła strumień na żywo (Wi-Fi, buforowanie proxy, restart) | Poczekaj; połączy się sama. Za proxy nie buforuj `/events` |
