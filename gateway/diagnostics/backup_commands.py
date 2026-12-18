"""``gateway backup create | list | verify | restore`` (encrypted backup of ``/data``).

The commands work on files and need no running gateway: ``create`` reads
``/data`` as it is (every file there is written atomically; the history is
copied with SQLite's backup API), ``restore`` only stages the backup in
``/data/restore-pending`` and the next start of the gateway puts it in place.
The password comes from ``--password-file`` (its first line) or is asked
without echo; it is never an argument and never printed.
"""

from __future__ import annotations

from pathlib import Path

from gateway import __version__
from gateway.backup import (
    BACKUPS_DIR,
    PASSWORD_MAX,
    PASSWORD_MIN,
    BackupError,
    BackupOptions,
    Manifest,
    backup_name,
    check_password,
    create_backup,
    list_backups,
    prune_backups,
    stage_restore,
    verify_backup,
)
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_OK, DeviceError, UsageError
from gateway.diagnostics.snapshots import DEFAULT_DATA_DIR


def data_dir(ctx: CliContext) -> Path:
    return Path(ctx.environ.get("GATEWAY_DATA_DIR", str(DEFAULT_DATA_DIR)))


def _password(ctx: CliContext, password_file: Path | None, *, twice: bool) -> str:
    if password_file is not None:
        try:
            text = password_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            raise UsageError("backup_password_file", path=str(password_file)) from None
        password = text.splitlines()[0] if text else ""
    else:
        answer = ctx.ask_secret(ctx.t("backup_password_prompt"))
        if answer is None:
            raise UsageError("backup_password_needed")
        password = answer
        if twice:
            again = ctx.ask_secret(ctx.t("backup_password_again"))
            if again != password:
                raise UsageError("backup_password_mismatch")
    try:
        check_password(password)
    except BackupError:
        raise UsageError(
            "backup_password_length", minimum=PASSWORD_MIN, maximum=PASSWORD_MAX
        ) from None
    ctx.redaction.add(password)
    return password


def _failed(error: BackupError) -> DeviceError:
    return DeviceError(f"backup_{error.reason}", detail=error.detail or "-")


def _describe(ctx: CliContext, manifest: Manifest) -> None:
    ctx.say(
        "backup_contents",
        created=manifest.created_at,
        version=manifest.gateway_version,
        files=len(manifest.files),
        size=manifest.size,
    )
    ctx.say("backup_entries", entries=", ".join(manifest.entries) or "-")
    ctx.say(f"backup_store_{manifest.secret_store}")


def backup_create(
    ctx: CliContext,
    *,
    history: bool,
    diagnostics: bool,
    output: Path | None,
    password_file: Path | None,
) -> int:
    """An encrypted backup in ``/data/backups`` (or ``--output``)."""
    folder = data_dir(ctx)
    password = _password(ctx, password_file, twice=True)
    target = output or folder / BACKUPS_DIR / backup_name(ctx.now())
    try:
        info = create_backup(
            folder,
            target,
            password,
            BackupOptions(history=history, diagnostics=diagnostics),
            version=__version__,
            now=ctx.now(),
        )
    except BackupError as error:
        raise _failed(error) from None
    if output is None:
        prune_backups(folder)
    ctx.say("backup_created", path=str(info.path), size=info.size)
    _describe(ctx, info.manifest)
    ctx.say("backup_keep_safe")
    return EXIT_OK


def backup_list(ctx: CliContext) -> int:
    found = list_backups(data_dir(ctx))
    if not found:
        ctx.say("backup_none")
    for path in found:
        ctx.print(f"{path}  {path.stat().st_size}")
    return EXIT_OK


def backup_verify(ctx: CliContext, source: Path, password_file: Path | None) -> int:
    password = _password(ctx, password_file, twice=False)
    try:
        manifest = verify_backup(source, password, data_dir(ctx))
    except BackupError as error:
        raise _failed(error) from None
    ctx.say("backup_ok")
    _describe(ctx, manifest)
    return EXIT_OK


def backup_restore(
    ctx: CliContext, source: Path, password_file: Path | None, *, confirm: bool
) -> int:
    """Check the backup and stage it; the gateway puts it in place at its next start."""
    if not confirm:
        raise UsageError("backup_restore_confirm")
    password = _password(ctx, password_file, twice=False)
    try:
        manifest = stage_restore(data_dir(ctx), source, password)
    except BackupError as error:
        raise _failed(error) from None
    ctx.say("backup_staged")
    _describe(ctx, manifest)
    ctx.say("backup_restart")
    return EXIT_OK
