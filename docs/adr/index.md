# Rejestr decyzji architektury (ADR)

Każdy ADR ma sekcje: kontekst, decyzja, rozważone alternatywy (co najmniej
dwie), konsekwencje. Twierdzenia mają etykiety `FACT` (ze źródłem),
`UNVERIFIED`, `HYPOTHESIS` albo `REQUIRES_PHYSICAL_DEVICE`.

| Numer | Tytuł | Status | Data |
|---|---|---|---|
| [0001](0001-supla-device-model.md) | Model urządzenia SUPLA dla bramki klimatyzatorów | zaakceptowany | 2026-12-10 |
| [0002](0002-supla-integration-language.md) | Język integracji z SUPLĄ | zaakceptowany | 2026-12-10 |
| [0003](0003-process-architecture.md) | Architektura procesów | zaakceptowany | 2026-12-11 |
| [0004](0004-ipc-protocol.md) | Protokół IPC między rdzeniem a procesem SUPLA | zaakceptowany | 2026-12-11 |
| [0005](0005-device-profile-format.md) | Format profilu urządzenia | zaakceptowany | 2026-12-11 |
| [0006](0006-state-synchronization.md) | Synchronizacja stanu | zaakceptowany | 2026-12-11 |
| [0007](0007-channel-identity.md) | Tożsamość kanałów dodatkowych | zaakceptowany | 2026-12-11 |

Uwaga o numeracji: opis projektu wymieniał `0002-process-architecture.md`.
Plan U1 przydzielił numer 0002 decyzji o języku, więc ADR architektury
procesów ma numer 0003, a kolejne ADR Fazy 3 numery 0004–0007.

Architektura całości: `docs/architecture.pl.md` (wersja angielska
`docs/architecture.md`). Protokół mostu: `docs/ipc-protocol.pl.md` (wersja
angielska `docs/ipc-protocol.md`).
