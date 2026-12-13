# Identyfikator urządzenia i klucz lokalny

Każdy klimatyzator potrzebuje do lokalnego protokołu Tuya dwóch wartości:
`device_id` i `local_key`. Bramka używa ich tylko w Twojej sieci; nigdy nie
opuszczają hosta. Wersja angielska to `docs/user/tuya-keys.md` i ma te same
sekcje.

<!-- section: what -->
## Czym są te wartości

- `device_id`: identyfikator urządzenia w systemie Tuya (ok. 20 liter i
  cyfr).
- `local_key`: klucz, który szyfruje połączenie lokalne (16 znaków). Kto go
  ma, może sterować klimatyzatorem w Twojej sieci.

Klimatyzator musi być najpierw sparowany z aplikacją Tuya Smart albo Smart
Life. Wartości odczytuje się potem raz z platformy deweloperskiej Tuya.

<!-- section: get -->
## Jak je zdobyć

Typowy sposób to darmowe konto na platformie deweloperskiej Tuya i kreator
`tinytuya`. Ekrany platformy Tuya co jakiś czas się zmieniają; aktualne
kroki opisuje README projektu `tinytuya`
(<https://github.com/jasonacox/tinytuya>, sekcja „Setup Wizard”).

1. Sparuj klimatyzator z aplikacją Smart Life (albo Tuya Smart) i sprawdź,
   że w niej działa.
2. Załóż konto na <https://platform.tuya.com>, utwórz projekt chmurowy
   „Smart Home” w swoim regionie (dla Polski Central Europe) i połącz z
   projektem konto aplikacji Smart Life (Devices, „Link App Account”,
   zeskanuj kod QR aplikacją).
3. Zapisz Access ID i Access Secret projektu. To też są sekrety.
4. Uruchom kreator w prywatnym katalogu **poza** tym repozytorium, bo
   zapisuje on pliki z kluczami (`devices.json`, `tinytuya.json`,
   `tuya-raw.json`):

   ```bash
   python3 -m venv ~/tuya-tools
   ~/tuya-tools/bin/pip install tinytuya
   mkdir -p ~/tuya-private && chmod 700 ~/tuya-private && cd ~/tuya-private
   ~/tuya-tools/bin/python -m tinytuya wizard
   ```

5. Kreator pyta o Access ID, Access Secret i region, a potem wypisuje każde
   urządzenie z polami `id` i `key`. `id` to `device_id`, `key` to
   `local_key`.

Katalog `~/tuya-private` trzymaj prywatnie. Usuń pliki kreatora, gdy nie są
już potrzebne. Nie wkładaj ich do repozytorium, do katalogu `data` ani do
kopii, którą komuś przekazujesz.

<!-- section: env -->
## Wpisanie do `.env`

`config/gateway.yaml` tylko nazywa zmienne; wartości trafiają do `.env` w
katalogu bramki:

```yaml
    connection:
      address: 192.0.2.10
      protocol_version: "3.3"
      device_id_env: TEST_AC_1_DEVICE_ID
      local_key_env: TEST_AC_1_LOCAL_KEY
```

```bash
TEST_AC_1_DEVICE_ID=<device_id>
TEST_AC_1_LOCAL_KEY=<local_key>
```

- Nazwy zmiennych: wielkie litery, cyfry i `_`, jedna para na klimatyzator.
- Zamiast wartości `<NAZWA>_FILE=<ścieżka>` może wskazać plik z wartością,
  albo może ją zawierać sekret Dockera `/run/secrets/<nazwa małymi literami>`
  (przykład w `docker-compose.yml`; plik musi mieć właściciela 10001 i prawa
  0400).
- Po zmianie `.env` uruchom `docker compose up -d`; Compose odtworzy kontener
  z nowymi wartościami.
- Urządzenie dodane w panelu (ekran „Klimatyzatory”) trzyma klucze w
  zaszyfrowanym magazynie w `data/secrets/` (zob. `docs/user/panel.pl.md`).

Zasady:

- nigdy nie commituj `.env` i nie wklejaj klucza do czatu, zgłoszenia ani
  logu;
- bramka nigdy nie zapisuje klucza w logach ani w plikach diagnostyki;
- gdy udostępniasz plik diagnostyki, udostępniaj tylko zanonimizowane pliki,
  które zapisuje bramka (zob. `docs/user/device-discovery-and-capture.pl.md`).

<!-- section: ip -->
## Stały adres IP (rezerwacja DHCP)

Bramka łączy się z adresem z `config/gateway.yaml`. Gdy router da
klimatyzatorowi nowy adres, urządzenie przechodzi w stan `offline`. W
routerze zarezerwuj obecny adres dla klimatyzatora (rezerwacja DHCP, często
w menu „LAN”, „DHCP” albo „Rezerwacja adresów”). Obecny adres pokaże
`gateway discover` (zob. `docs/user/device-discovery-and-capture.pl.md`)
albo lista urządzeń w routerze.

<!-- section: repair -->
## Gdy klucz się zmieni

`local_key` zmienia się, gdy klimatyzator zostanie usunięty z aplikacji i
sparowany ponownie albo przywrócony do ustawień fabrycznych. Bramka pokazuje
wtedy urządzenie jako `auth_error` (albo `offline`). Uruchom kreator jeszcze
raz, wpisz nowy klucz do `.env` i uruchom `docker compose up -d`.
`device_id` zwykle zostaje ten sam, ale też go sprawdź.
