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
wersje protokołu. Wpisz adres do `connection.address`, a wersję do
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

Kreator capture zapisuje krok po kroku, który DP zmienia się, gdy zmienisz
jedno ustawienie pilotem i aplikacją Smart Life. Wynik to dowody, z których
powstaje profil.

```bash
docker exec -it supla-tuya-gateway gateway capture --device test-ac-1 --lang pl
```

`-it` jest potrzebne: kreator zadaje pytania. Jak to działa:

1. **Pomiar tła, 30 sekund: niczego nie dotykaj.** Kreator zapisuje, które
   DP zmieniają się same (zegary, liczniki). Trafiają na listę „tła” i są
   później pomijane.
2. **Kroki.** Dla każdej funkcji (zasilanie, temperatura zadana, tryb,
   wentylator, swing, turbo, eco, quiet, i_feel, fresh, fresh_fan) kreator
   pyta dwa razy: raz o pilota, raz o aplikację Smart Life.
3. **Zmieniaj ustawienie dopiero po pojawieniu się pytania.** Kreator
   odczytuje urządzenie tuż przed pokazaniem pytania. Zmiana zrobiona
   wcześniej jest już w tym odczycie i krok kończy się jako
   `not_visible_locally`.
4. Rób **jedną zmianę na krok**, naciśnij Enter i odczekaj 15 sekund, gdy
   kreator zbiera zmiany.
5. Dla trybu, wentylatora, swingu i fresh_fan kreator powtarza krok dla
   każdej wartości: ustaw jedną wartość, wpisz jej nazwę (np. `cool`,
   `heat`, `dry`, `fan`, `auto` dla trybu, `low` albo `high` dla
   wentylatora) i naciśnij Enter; pusta odpowiedź kończy funkcję. Dla
   temperatury zadanej wpisz ustawioną temperaturę w °C.
6. **Klimatyzator ma być WŁĄCZONY** w krokach temperatury, trybu,
   wentylatora i swingu. Wiele urządzeń nie raportuje tych ustawień, gdy są
   wyłączone.
7. `s` pomija bieżący krok (np. gdy nie masz aplikacji Smart Life), `q`
   kończy sesję. To, co zebrano, jest zapisywane po każdym kroku.

Każdy krok kończy się statusem:

| Status | Znaczenie |
|---|---|
| `single_dp` | zmienił się dokładnie jeden DP: dobry dowód |
| `multiple_dps` | zmieniło się kilka DP naraz (np. tryb i wentylator) |
| `not_visible_locally` | nic się nie zmieniło: urządzenie było wyłączone, zmianę zrobiono przed pytaniem albo ustawienia nie widać w protokole lokalnym |

Tylko wybrane funkcje: `--steps power,mode,fan_speed` (nazwy z listy w
punkcie 2, rozdzielone przecinkami). Krótsze albo dłuższe czekanie:
`--baseline 30` i `--window 15` (sekundy).

Plik sesji to `data/diagnostics/capture-*.json`.

<!-- section: panel-capture -->
## Capture z panelu

Panel ma ten sam kreator na ekranie S6 („Kreator capture”), z tymi samymi krokami i
tym samym formatem pliku. Wymaga hasła panelu: w trybie otwartym bez hasła
capture jest odrzucane. Zob. `docs/user/panel.pl.md`.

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
- `validate-profile` sprawdza plik; `--snapshot <plik>` sprawdza go też
  względem zapisanego zrzutu.
- Profile są częścią obrazu. Nowy albo zmieniony profil działa po
  `make image` i aktualizacji kontenera (zob. `docs/user/operations.pl.md`,
  a dla programistów `docs/dev/how-to.pl.md`).

<!-- section: share -->
## Co możesz udostępnić

Możesz udostępniać pliki, które bramka zapisuje w `data/diagnostics/`
(`snapshot-*.json`, `capture-*.json`): nie zawierają `local_key`, pełnego
`device_id`, adresów IP ani MAC; urządzenie występuje jako `dev-<hash>`.

Nigdy nie udostępniaj `.env`, `config/gateway.yaml` (są w nim Twoje adresy
IP), plików kreatora `tinytuya`, kopii `data/` ani zrzutu ekranu z kluczem.
