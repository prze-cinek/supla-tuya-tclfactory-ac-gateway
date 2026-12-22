"""Command-line entry point for the ``gateway`` command.

- ``gateway run``: the core process of the container (started by ``tini``).
- ``gateway health``: read ``/run/gateway/health.json``; exit 0 when healthy,
  1 when not, and print the JSON (used by the Docker ``HEALTHCHECK``).
- Diagnostics (U3, FR7.1): ``discover``, ``list-devices``, ``inspect``,
  ``monitor``, ``test-read``, ``test-write``, ``reset-device`` and
  ``capture`` talk to the running gateway through the admin socket C5
  (decision Q2); ``compare-snapshots``, ``propose-profile`` and
  ``validate-profile`` work on files without it.
- ``gateway status`` (U5 BR4.1): the bridge link, the SUPLA Cloud status
  with the instruction for a rejected registration, and the devices; U6 adds
  the state of the SUPLA process and the note on limitation 1B.
- ``gateway supla-identity reset --confirm <gateway.name>`` (U6 BR5.4): a
  new SUPLA identity after SUPLA Cloud rejected the gateway.
- ``gateway backup create | list | verify | restore``: an encrypted backup
  of ``/data`` and its restore at the next start (``gateway.backup``).

Messages are English by default and Polish with ``--lang pl`` or
``GATEWAY_CLI_LANG=pl`` (BR2.1). Exit codes: 0 success, 1 device or
validation error, 2 wrong usage or no gateway, 3 write not confirmed
(BR2.5).

Paths come from ``GATEWAY_CONFIG``, ``GATEWAY_DATA_DIR``, ``GATEWAY_RUN_DIR``,
``GATEWAY_PROFILES_DIR`` and ``GATEWAY_SUPLA_COMMAND``; the defaults are the
container layout. Every command other than ``run`` sends library log
records (e.g. TinyTuya) to stderr through the redacting formatter
(NFR3.19); ``run`` does the same for the container output and the log file.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from gateway import __version__
from gateway.diagnostics import commands
from gateway.diagnostics.backup_commands import (
    backup_create,
    backup_list,
    backup_restore,
    backup_verify,
)
from gateway.diagnostics.capture import (
    DEFAULT_BASELINE_S,
    DEFAULT_WINDOW_S,
    build_options,
    parse_mode,
    parse_steps,
    run_capture,
)
from gateway.diagnostics.capture_script import DEFAULT_ENERGY_LOAD_S, DEFAULT_ENERGY_OFF_S
from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import EXIT_DEVICE, CliError, UsageError
from gateway.diagnostics.messages import LANGUAGES, Messages, resolve_language
from gateway.diagnostics.proposal import ProposeOptions, run_propose
from gateway.diagnostics.testwrite import run_test_write
from gateway.diagnostics.validate import run_validate
from gateway.healthcheck import main_health
from gateway.observability.logs import install_library_log_redaction
from gateway.observability.redaction import RedactionList
from gateway.runtime import RuntimePaths, run_gateway

ContextFactory = Callable[[Messages, RedactionList, Mapping[str, str]], CliContext]
DISCOVER_DEFAULT_S = 10.0
DISCOVER_MAX_S = 60.0


def _language_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--lang", choices=LANGUAGES, default=argparse.SUPPRESS, help="message language (en, pl)"
    )
    return parent


def _device(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--device", required=True, help="device id from gateway.yaml")


def _add_device_commands(commands_: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parent = [_language_parent()]
    discover = commands_.add_parser("discover", parents=parent, help="list devices broadcasting")
    discover.add_argument("--timeout", type=float, default=DISCOVER_DEFAULT_S, help="seconds")
    discover.add_argument("--json", action="store_true")
    listing = commands_.add_parser("list-devices", parents=parent, help="configured devices")
    listing.add_argument("--json", action="store_true")
    _device(commands_.add_parser("inspect", parents=parent, help="raw read of one device"))
    monitor = commands_.add_parser("monitor", parents=parent, help="raw DPS changes")
    _device(monitor)
    monitor.add_argument("--duration", type=float, default=None, help="seconds (default: Ctrl-C)")
    read = commands_.add_parser("test-read", parents=parent, help="raw read, optionally of DPs")
    _device(read)
    read.add_argument("--dp", action="append", default=[], help="DP number (repeatable)")
    write = commands_.add_parser("test-write", parents=parent, help="write one DP with restore")
    _device(write)
    write.add_argument("--dp", required=True, help="DP number")
    write.add_argument("--value", required=True, help='JSON value: true, 24, "cold"')
    write.add_argument("--confirm", action="store_true", help="confirm the write")
    write.add_argument("--keep", action="store_true", help="do not offer to restore")
    _device(commands_.add_parser("reset-device", parents=parent, help="fresh supervisor"))
    status = commands_.add_parser("status", parents=parent, help="gateway, SUPLA and devices")
    status.add_argument("--json", action="store_true")
    identity = commands_.add_parser(
        "supla-identity", parents=parent, help="SUPLA identity of the gateway"
    )
    identity_commands = identity.add_subparsers(dest="identity_command")
    reset = identity_commands.add_parser(
        "reset", parents=parent, help="new SUPLA identity after SUPLA Cloud rejected the gateway"
    )
    reset.add_argument("--confirm", required=True, help="gateway.name from gateway.yaml")
    capture = commands_.add_parser("capture", parents=parent, help="evidence wizard")
    _device(capture)
    capture.add_argument(
        "--steps",
        default=None,
        help="comma separated subset of steps; verify: of the profile's functions",
    )
    capture.add_argument("--mode", default="discover", help="discover (default), verify or energy")
    capture.add_argument(
        "--source", default=None, help="smart_life (default), remote, both; verify: also none"
    )
    capture.add_argument(
        "--write", action="store_true", help="verify: the gateway also writes each value"
    )
    capture.add_argument("--confirm", action="store_true", help="verify --write: no prompt")
    capture.add_argument("--energy-off", type=float, default=DEFAULT_ENERGY_OFF_S, help="seconds")
    capture.add_argument("--energy-load", type=float, default=DEFAULT_ENERGY_LOAD_S, help="seconds")
    capture.add_argument("--window", type=float, default=DEFAULT_WINDOW_S, help="seconds")
    capture.add_argument("--baseline", type=float, default=DEFAULT_BASELINE_S, help="seconds")


def _add_file_commands(commands_: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parent = [_language_parent()]
    compare = commands_.add_parser("compare-snapshots", parents=parent, help="diff two snapshots")
    compare.add_argument("first", type=Path)
    compare.add_argument("second", type=Path)
    compare.add_argument("--json", action="store_true")
    propose = commands_.add_parser("propose-profile", parents=parent, help="profile from evidence")
    propose.add_argument("--capture", type=Path, nargs="+", required=True, action="extend")
    propose.add_argument("--schema", type=Path, default=None, help="cloud schema (host only)")
    propose.add_argument("--profile-id", default=None, help="required without --base")
    propose.add_argument(
        "--base", type=Path, default=None, help="compare with this profile; writes a merged copy"
    )
    propose.add_argument("--display-name", default=None)
    propose.add_argument("--out", type=Path, default=None, help="default profiles/<id>.yaml")
    propose.add_argument("--force", action="store_true", help="replace an existing file")
    validate = commands_.add_parser("validate-profile", parents=parent, help="check a profile")
    validate.add_argument("profile", type=Path)
    validate.add_argument("--snapshot", type=Path, default=None)
    _add_backup_commands(commands_)


def _add_backup_commands(commands_: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parent = [_language_parent()]
    backup = commands_.add_parser("backup", parents=parent, help="encrypted backup of /data")
    actions = backup.add_subparsers(dest="backup_command")
    password = argparse.ArgumentParser(add_help=False)
    password.add_argument(
        "--password-file", type=Path, default=None, help="first line is the password"
    )
    create = actions.add_parser("create", parents=[*parent, password], help="make a backup")
    create.add_argument("--history", action="store_true", help="with the temperature history")
    create.add_argument("--diagnostics", action="store_true", help="with /data/diagnostics")
    create.add_argument("--output", type=Path, default=None, help="default /data/backups/")
    actions.add_parser("list", parents=parent, help="backups in /data/backups")
    verify = actions.add_parser("verify", parents=[*parent, password], help="check a backup")
    verify.add_argument("--file", type=Path, required=True)
    restore = actions.add_parser(
        "restore", parents=[*parent, password], help="stage a backup for the next start"
    )
    restore.add_argument("--file", type=Path, required=True)
    restore.add_argument("--confirm", action="store_true", help="replace the gateway data")


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="gateway",
        description="SUPLA gateway for Tuya-based air conditioners.",
    )
    parser.add_argument("--version", action="version", version=f"gateway {__version__}")
    parser.add_argument("--lang", choices=LANGUAGES, default=None, help="message language")
    commands_ = parser.add_subparsers(dest="command")
    commands_.add_parser("run", help="run the gateway (container entry point)")
    commands_.add_parser("health", help="print the health state; exit 0 when healthy")
    _add_device_commands(commands_)
    _add_file_commands(commands_)
    return parser


def default_context(
    messages: Messages, redaction: RedactionList, environ: Mapping[str, str]
) -> CliContext:
    socket_path = RuntimePaths.from_environment(environ).admin_socket
    return CliContext(t=messages, environ=environ, redaction=redaction, socket_path=socket_path)


def dispatch(arguments: argparse.Namespace, ctx: CliContext) -> int:
    """Run one diagnostic command; ``CliError`` carries the exit code."""
    command = arguments.command
    if command == "discover":
        if not 1 <= arguments.timeout <= DISCOVER_MAX_S:
            raise UsageError("timeout_range", maximum=int(DISCOVER_MAX_S))
        return commands.discover(ctx, arguments.timeout, as_json=arguments.json)
    if command == "list-devices":
        return commands.list_devices(ctx, as_json=arguments.json)
    if command == "inspect":
        return commands.inspect(ctx, arguments.device)
    if command == "monitor":
        return commands.monitor(ctx, arguments.device, arguments.duration)
    if command == "test-read":
        return commands.read_device(ctx, arguments.device, arguments.dp)
    if command == "test-write":
        return run_test_write(
            ctx,
            arguments.device,
            arguments.dp,
            arguments.value,
            confirm=arguments.confirm,
            keep=arguments.keep,
        )
    if command == "reset-device":
        return commands.reset_device(ctx, arguments.device)
    if command == "status":
        return commands.show_status(ctx, as_json=arguments.json)
    if command == "supla-identity":
        if getattr(arguments, "identity_command", None) != "reset":
            raise UsageError("unknown_command")
        return commands.supla_identity_reset(ctx, arguments.confirm)
    if command == "capture":
        mode = parse_mode(arguments.mode)
        verifying = mode == "verify"
        options = build_options(
            ctx,
            arguments.device,
            mode=mode,
            source=arguments.source,
            write=arguments.write,
            steps=parse_steps(None if verifying else arguments.steps),
            functions=arguments.steps if verifying else None,
            window_s=arguments.window,
            baseline_s=arguments.baseline,
            energy_off_s=arguments.energy_off,
            energy_load_s=arguments.energy_load,
        )
        return run_capture(ctx, options, confirmed=arguments.confirm)
    return _dispatch_files(arguments, ctx)


def _dispatch_files(arguments: argparse.Namespace, ctx: CliContext) -> int:
    command = arguments.command
    if command == "compare-snapshots":
        return commands.compare_snapshots(
            ctx, arguments.first, arguments.second, as_json=arguments.json
        )
    if command == "propose-profile":
        options = ProposeOptions(
            captures=tuple(arguments.capture),
            profile_id=arguments.profile_id,
            schema=arguments.schema,
            out=arguments.out,
            force=arguments.force,
            display_name=arguments.display_name,
            base=arguments.base,
        )
        return run_propose(ctx, options)
    if command == "validate-profile":
        return run_validate(ctx, arguments.profile, arguments.snapshot)
    if command == "backup":
        return _dispatch_backup(arguments, ctx)
    raise UsageError("unknown_command")


def _dispatch_backup(arguments: argparse.Namespace, ctx: CliContext) -> int:
    action = getattr(arguments, "backup_command", None)
    if action == "create":
        return backup_create(
            ctx,
            history=arguments.history,
            diagnostics=arguments.diagnostics,
            output=arguments.output,
            password_file=arguments.password_file,
        )
    if action == "list":
        return backup_list(ctx)
    if action == "verify":
        return backup_verify(ctx, arguments.file, arguments.password_file)
    if action == "restore":
        return backup_restore(
            ctx, arguments.file, arguments.password_file, confirm=arguments.confirm
        )
    raise UsageError("unknown_command")


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    make_context: ContextFactory = default_context,
) -> int:
    """Parse arguments and run the selected command; return the exit code."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    if arguments.command == "run":
        return run_gateway(environ)  # installs its own library log redaction
    redaction = RedactionList()
    remove = install_library_log_redaction(redaction, sys.stderr)
    try:
        if arguments.command == "health":
            return main_health(environ)
        if arguments.command is None:
            parser.print_help(sys.stdout)
            return 0
        messages = Messages(resolve_language(getattr(arguments, "lang", None), environ))
        ctx = make_context(messages, redaction, environ)
        try:
            return dispatch(arguments, ctx)
        except CliError as error:
            ctx.err.write(redaction.redact(f"gateway: {messages(error.key, **error.args_)}") + "\n")
            return error.exit_code
        except KeyboardInterrupt:
            ctx.err.write(f"gateway: {messages('interrupted')}\n")
            return EXIT_DEVICE
    finally:
        remove()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
