# Transport Tuya LAN na TinyTuya (Fazy 2 i 4)

Ten dokument opisuje, jak bramka rozmawia lokalnie z klimatyzatorami Tuya
przez bibliotekę TinyTuya 1.21.1 (komponent TuyaTransport, kontrakt C1).
Etykiety: `FACT` (ze źródłem), `UNVERIFIED`, `HYPOTHESIS`,
`REQUIRES_PHYSICAL_DEVICE`. Dokument nie zawiera identyfikatorów urządzeń,
kluczy, adresów IP, adresów MAC ani danych konta (BR9.1, NFR3.21).

Źródła:
- pierwszy odczyt lokalny `status()` z 2026-12-11 (dane zanonimizowane w
  rekordzie U3, `functional-design-questions.md`);
- test wyłączenia z 2026-12-11 (jeden zapis DP 1 = `false`, potwierdzony
  przez autora na miejscu);
- kod i dokumentacja TinyTuya 1.21.1 (pakiet przypięty w `uv.lock`);
- testy z symulatorem `tests/transport/fake_tuya_server.py` (prawdziwa klasa
  TinyTuya, lokalny serwer TCP protokołu 3.3 z fałszywym kluczem).

## 1. Wersje protokołu

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 1.1 | Klimatyzator „Fresh” (rodzina B) odpowiada na protokole 3.3 i zwraca 30 DP. | FACT | odczyt lokalny 2026-12-11 |
| 1.2 | Ten sam klimatyzator na protokole 3.5 odpowiada błędem 914 („Check device key or version”). | FACT | odczyt lokalny 2026-12-11 |
| 1.3 | Pierwotny skrypt autora ustawiał protokół 3.5, dlatego nie dostawał odczytu. | FACT | odczyt lokalny 2026-12-11 |
| 1.4 | Przy `protocol_version: auto` transport próbuje kolejno: wersję wykrytą wcześniej w tym procesie, potem 3.3, 3.4, 3.5 i 3.1, każdą raz. 3.3 jest pierwsza, bo tak odpowiada Fresh. | FACT | `gateway/transport/tinytuya.py`, BR1.2 |
| 1.5 | Każda próba to `status()` z limitem operacji gniazda p = min(1 s, T/10), gdzie T to `transport_call_s`; pełny cykl czterech prób mieści się w 1,5 × T. | FACT | `gateway/transport/tinytuya.py`, test T15 |
| 1.6 | Wersja podana w konfiguracji (3.1, 3.3, 3.4, 3.5) jest używana sama, bez prób innych wersji. | FACT | `gateway/transport/tinytuya.py`, test T1a |
| 1.7 | Urządzenia rodziny A odpowiadają na tej samej wersji co rodzina B. | HYPOTHESIS | brak odczytu rodziny A; `REQUIRES_PHYSICAL_DEVICE` |
| 1.8 | Wykryta wersja jest widoczna w `health_check`, w `list-devices` i w wyniku `inspect` (pole `protocol_version`). | FACT | BR8.5, `tests/core/test_raw_monitor.py` |

## 2. Kody błędów TinyTuya i ich mapowanie

TinyTuya nie rzuca wyjątków przy błędach urządzenia, tylko zwraca słownik z
polem `Err` (kod jako tekst) albo `None`. `classify()` w
`gateway/transport/tinytuya_adapter.py` mapuje każdy wynik na jedną klasę.

| Wynik TinyTuya | Klasa | Wyjątek C1 | Etykieta |
|---|---|---|---|
| słownik z `dps` | `OK` | brak | FACT (symulator i Fresh) |
| `Err = 914` na każdej próbowanej wersji (albo na wersji z konfiguracji) | `AUTH` | `TransportAuthError` | FACT dla 3.5 na Fresh; dla 3.4 UNVERIFIED |
| `None`, `902` albo `904` po udanym połączeniu TCP | `AUTH_SUSPECTED` | `TransportTimeoutError`, a trzeci raz z rzędu `TransportAuthError` z podpowiedzią | FACT (symulator); na urządzeniu UNVERIFIED |
| `901`, `905` (brak połączenia TCP) | `NETWORK` | `TransportError` od razu | FACT (TinyTuya 1.21.1); na urządzeniu UNVERIFIED |
| inny kod | `NETWORK` | `TransportError` z kodem w komunikacie | FACT (kod bramki) |

- `FACT` (kod bramki): komunikat wyjątku zawiera kod TinyTuya i opis, nigdy
  klucz ani `device_id`.
- `FACT` (kod bramki): przy timeoutach na części wersji i 914 na pozostałych
  wynik to `TransportTimeoutError`, a nie błąd klucza. Fałszywy `auth_error`
  zablokowałby ponowienie na 300 s.
- `UNVERIFIED`: zachowanie tych urządzeń przy kodach innych niż 914.

## 3. Zły klucz na protokole 3.3

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 3.1 | Na 3.3 zły `local_key` nie daje 914: urządzenie przyjmuje połączenie TCP, a potem milczy albo zamyka połączenie. | FACT dla symulatora; HYPOTHESIS dla Fresh | test T2 z symulatorem; RD-U3-1 |
| 3.2 | Trzy takie wyniki z rzędu w jednej instancji transportu dają `TransportAuthError` z podpowiedzią „sprawdź `local_key`”. | FACT | `SuspicionCounter`, test T2 |
| 3.3 | Udany odczyt zeruje licznik podejrzeń. | FACT | `gateway/transport/tinytuya_adapter.py` |

Jak to sprawdzić na urządzeniu (`REQUIRES_PHYSICAL_DEVICE`): autor ustawia w
zmiennej z `local_key_env` (w `.env`) celowo błędny klucz dla urządzenia z
profilem `diagnostic-only`, restartuje bramkę i patrzy, po ilu próbach `gateway list-devices` pokazuje
`auth_error`. Potem przywraca dobry klucz.

## 4. Ustawienia TinyTuya w bramce

| Ustawienie | Wartość | Po co | Etykieta |
|---|---|---|---|
| `persist` | `True` | jedno trwałe połączenie na urządzenie | FACT (kod) |
| `connection_retry_limit` | 1 | jedna próba połączenia; ponawia nadzorca U4 z backoffem | FACT (kod) |
| `connection_retry_delay` | 0 | bez czekania w bibliotece | FACT (kod) |
| `send_retry_limit` | 0 | bez ponownego wysłania tej samej ramki | FACT (kod) |
| `set_socketTimeout` | `transport_call_s` dla wywołań nadzorcy, 0,5 s na odbiór w wątku monitoringu | pierwszeństwo nadzorcy (BR1.1) | FACT (kod) |
| `set_socketRetryLimit(0)` | w monitoringu | wątek monitoringu nigdy sam nie łączy się od nowa | FACT (kod) |
| `heartbeat(nowait=True)` | co 10 s | podtrzymanie połączenia | FACT (kod) |
| tryb debug | wyłączony | biblioteka nie wypisuje ramek ani klucza | FACT (kod) |
| redagowanie logów | handler z formatterem redagującym dla loggera `tinytuya` i root | klucz i `device_id` nigdy nie trafiają do logu (BR1.8, test T5) | FACT (kod) |

- `FACT` (kod): brak ramki przez 25 s albo zamknięte gniazdo kończą wątek
  monitoringu; następne wywołanie nadzorcy zgłasza `TransportError`, a
  nadzorca łączy się od nowa.
- `FACT` (kod): `abandon()` wywołuje strażnik U4 przy zawieszonym
  wywołaniu. Zatrzymuje monitoring, zabrania ponownego łączenia i zamyka
  gniazdo przez `shutdown`, co przerywa trwający `recv` na Linuksie.
- `FACT` (test z 8 instancjami): jedno milczące urządzenie nie opóźnia
  komend do pozostałych powyżej 1 s (NFR10.7).

## 5. Jedno połączenie lokalne naraz

| # | Twierdzenie | Etykieta | Źródło |
|---|---|---|---|
| 5.1 | Wiele urządzeń Tuya przyjmuje tylko jedno połączenie lokalne naraz; drugie połączenie może zerwać pierwsze albo się nie udać. | REQUIRES_PHYSICAL_DEVICE | dokumentacja TinyTuya; nie sprawdzone na Fresh |
| 5.2 | Aplikacja Smart Life w tej samej sieci może zajmować połączenie lokalne. | HYPOTHESIS | REQUIRES_PHYSICAL_DEVICE |
| 5.3 | CLI diagnostyczne działa tylko przez działającą bramkę (socket C5), więc samo nie otwiera drugiego połączenia. | FACT | decyzja Q2, BR2.2, test T6 |

## 6. Skąd wziął się pierwszy odczyt

- `FACT`: pierwszy odczyt z 2026-12-11 zrobił prywatny skrypt autora
  (`dump.py`) z kluczem lokalnym. Skrypt nie trafia do repozytorium
  (decyzja Q6), bo zawiera dane wrażliwe.
- `FACT`: jego funkcję przejmuje `gateway inspect` przez działającą bramkę.
  Urządzenie bez profilu działa z wbudowanym profilem `diagnostic-only`:
  bramka łączy się z nim i pokazuje surowe DPS, ale nie tworzy kanałów SUPLA.
- `FACT`: wynik `inspect` jest zanonimizowany: zamiast `device_id` jest skrót
  `dev-<8 znaków sha256>`, a adres IP jest zastąpiony `<ip>`.

## 7. Otwarte punkty

- `REQUIRES_PHYSICAL_DEVICE`: wersja protokołu i odpowiedź rodziny A.
- `REQUIRES_PHYSICAL_DEVICE`: czy zmiany z pilota przychodzą jako ramki push
  w monitoringu (sesja P1 kreatora `capture`).
- `UNVERIFIED`: discovery (UDP 6666, 6667, 7000) na sieci autora; w
  testach działa tylko z lokalnym nadawcą.
