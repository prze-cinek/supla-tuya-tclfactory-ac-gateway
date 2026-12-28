# Szkic posta na forum SUPLI

Do wklejenia po akceptacji autora. Zrzuty do dołączenia:
`docs/img/control.pl.png`, `docs/img/device.pl.png`, `docs/img/energy.pl.png`
(dane na nich są wymyślone). Przed wysłaniem popraw numer wersji i usuń z listy
„Czego jeszcze nie wiem” to, co już sprawdzono (`PROJECT_STATUS.md`).

---

**Temat:** Klimatyzatory Tuya (Rotenso Fresh i Teta) w SUPLI, lokalnie i bez chmury Tuya

Cześć,

chcę pokazać projekt, którego używam w domu: bramkę, która dodaje do SUPLI
klimatyzatory z modułem Wi-Fi Tuya. Działa w Dockerze na NAS-ie albo małym
komputerze z Linuksem i rozmawia z klimatyzatorem tylko w sieci domowej. Chmura
Tuya jest potrzebna raz, do odczytania klucza urządzenia.

**Co widać w SUPLI**

- termostat: grzanie, chłodzenie, auto, temperatura zadana i harmonogram
  tygodniowy
- temperatura w pokoju
- prędkość wentylatora i wachlowanie jako suwaki
- zależnie od modelu: świeże powietrze, eco, tryb cichy

**Co jest poza tym**

- lokalny panel WWW po polsku i angielsku, także na telefon i telewizor:
  żaluzje, historia temperatury, zużycie energii (Teta), dziennik komend, kopie
  zapasowe
- można wyłączyć pikanie przy każdej komendzie (Fresh i Teta)
- zmiana z pilota też jest widoczna w SUPLI

**Na czym to działa**

Sprawdzone u mnie na Rotenso Fresh i Rotenso Teta. Inne klimatyzatory, które da
się dodać do Smart Life, można podłączyć w trybie samego odczytu. Kreator w
panelu pomaga wtedy ustalić, co znaczą dane urządzenia, i przygotowuje raport
bez kluczy i adresów. Na jego podstawie da się zrobić profil nowego modelu.

**Ograniczenia**

- W trybie osuszania i samego wentylatora SUPLA pokazuje termostat jako
  wyłączony, bo biblioteka `supla-device` jeszcze tych trybów nie obsługuje.
- Trzeba założyć darmowe konto deweloperskie Tuya, żeby odczytać klucz. To
  najdłuższa część instalacji, w instrukcji jest krok po kroku.
- Potrzebny jest komputer z Dockerem, który działa cały czas (x86_64 albo
  64-bitowy ARM).

**Czego jeszcze nie wiem**

- jak bramka działa na Raspberry Pi (obraz jest, ale testowany tylko na serwerze)

To hobbystyczny, nieoficjalny projekt, niezwiązany z SUPLĄ, Tuya ani Rotenso.
Kod jest otwarty: mój na licencji MIT, a gotowy program łączący się z SUPLĄ na
GPL, bo używa biblioteki `supla-device`:

- projekt: https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway
- instrukcja krok po kroku: https://github.com/prze-cinek/supla-tuya-tclfactory-ac-gateway/blob/main/docs/user/quickstart.pl.md

Najbardziej pomogą mi osoby z innym klimatyzatorem Tuya, które uruchomią kreator
i przyślą raport, oraz uwagi do instrukcji: w którym miejscu utknęliście. Nie
wklejajcie tylko na forum pliku `.env`, Device ID ani Local key.
