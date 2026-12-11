"""``gateway test-write``: one controlled write of one DP (BR3.1-BR3.4, NFR3.17).

State machine (functional-spec.md):

- ``validating`` -> ``aborted`` without confirmation (exit 3, nothing sent);
- ``writing`` -> ``write_failed`` when C5 answers ``device_busy``,
  ``device_offline`` or ``not_confirmed`` (no write, nothing to restore);
- ``writing`` -> ``observing`` (a read every second for up to 10 s, until
  the DP changes) -> ``diffed``;
- ``diffed`` -> ``not_needed`` when the DP reads its old value,
  ``kept`` with ``--keep`` or the answer ``n``, otherwise ``restoring`` ->
  ``restored`` or ``restore_failed`` (exit 1);
- an error after ``writing`` (a C5 error such as ``device_busy``,
  ``device_offline`` or ``gateway_timeout`` on the restore write, or a failed
  read while observing or checking): ``restore_failed`` (exit 1); every
  ``restore_failed`` saves and prints the exact restore command;
- Ctrl-C after ``writing``: ``interrupted``; the session file is saved and
  the exact restore command is printed.

This is the only module that creates the writable C5 client, and only after
the confirmation (``--confirm`` or typing the device id).
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

from gateway.diagnostics.context import CliContext
from gateway.diagnostics.errors import (
    EXIT_DEVICE,
    EXIT_OK,
    CliError,
    DeviceError,
    NotConfirmed,
    RemoteError,
)
from gateway.diagnostics.snapshots import (
    Snapshot,
    diff_dps,
    new_file,
    same_dp_value,
    write_document,
)

OBSERVE_S = 10
READ_INTERVAL_S = 1.0
NO_ANSWERS = frozenset({"n", "no", "nie"})


def parse_value(text: str) -> Any:
    """``--value`` as JSON (``true``, ``24``, ``"cold"``); a bare word is text (BR3.2)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def value_kind(value: Any) -> str:
    """``boolean``, ``number``, ``string`` or another JSON type name."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "object" if isinstance(value, dict) else "array" if isinstance(value, list) else "null"


def restore_command(device_id: str, dp: str, value: Any) -> str:
    return (
        f"gateway test-write --device {shlex.quote(device_id)} --dp {shlex.quote(dp)} "
        f"--value {shlex.quote(json.dumps(value))} --confirm --keep"
    )


class TestWrite:
    """One ``test-write`` session (entities.md ``TestWrite``)."""

    __test__ = False  # not a pytest test class

    def __init__(
        self, ctx: CliContext, device_id: str, dp: str, value: Any, *, keep: bool = False
    ) -> None:
        self.ctx = ctx
        self.device_id = device_id
        self.dp = dp
        self.value = value
        self.keep = keep
        self.record: dict[str, Any] = {
            "kind": "testwrite",
            "device_id": device_id,
            "dp": dp,
            "value": value,
            "confirmed": False,
            "outcome": None,
            "restore": None,
        }
        self.path: Path | None = None
        self._announced = False

    def confirm(self, confirmed: bool) -> None:
        """BR3.1: ``--confirm`` or the device id typed at the prompt; else exit 3."""
        if not confirmed:
            answer = self.ctx.prompt("confirm_prompt", device=self.device_id)
            confirmed = answer is not None and answer.strip() == self.device_id
        if not confirmed:
            self.record["outcome"] = "aborted"
            self.ctx.say("write_aborted")
            raise NotConfirmed("not_confirmed")
        self.record["confirmed"] = True

    def run(self, confirmed: bool) -> int:
        self.confirm(confirmed)
        client = self.ctx.writable_client(self.ctx.socket_path)
        before = self._read(client)
        self._check(before)
        self.record["before"] = before.to_dict()
        self.record["device"] = before.device
        self.path = new_file(self.ctx.diagnostics_dir, "testwrite", before.device, self.ctx.now())
        try:
            return self._write_and_restore(client, before)
        except KeyboardInterrupt:
            self.record["outcome"] = "interrupted"
            command = restore_command(self.device_id, self.dp, before.dps[self.dp])
            self.record["restore_command"] = command
            self._save()
            self.ctx.say("interrupted_restore", command=command)
            return EXIT_DEVICE
        except CliError:
            self._save()
            raise

    def _read(self, client: Any) -> Snapshot:
        return Snapshot.from_read(client.read_dps(self.device_id), self.ctx.now())

    def _check(self, before: Snapshot) -> None:
        if self.dp not in before.dps:
            raise DeviceError("unknown_dp", dp=self.dp)
        expected = value_kind(before.dps[self.dp])
        if value_kind(self.value) != expected:
            raise DeviceError("wrong_type", dp=self.dp, expected=expected)

    def _write_and_restore(self, client: Any, before: Snapshot) -> int:
        try:
            client.raw_write(self.device_id, self.dp, self.value)
        except RemoteError as error:
            self.record["outcome"] = "write_failed"
            self.record["error"] = error.code
            self._save()
            if error.code == "not_confirmed":
                raise NotConfirmed("not_confirmed") from error
            self.ctx.say("write_failed", code=error.code)
            return EXIT_DEVICE
        self.record["outcome"] = "written"
        self.ctx.say("write_sent", dp=self.dp, value=json.dumps(self.value))
        try:
            after = self._observe(client, before)
            diff = diff_dps(before.dps, after.dps)
            self.record["after"] = after.to_dict()
            self.record["diff"] = diff.to_dict()
            self._print_diff(diff.to_dict())
            self._save()
            return self._restore(client, before, after)
        except CliError as error:
            return self._restore_error(before, error)

    def _observe(self, client: Any, before: Snapshot) -> Snapshot:
        self.ctx.say("observing", dp=self.dp, seconds=OBSERVE_S)
        old = before.dps[self.dp]
        after = before
        for _ in range(int(OBSERVE_S / READ_INTERVAL_S)):
            self.ctx.sleep(READ_INTERVAL_S)
            after = self._read(client)
            if not same_dp_value(after.dps.get(self.dp), old):
                break
        return after

    def _restore(self, client: Any, before: Snapshot, after: Snapshot) -> int:
        previous = before.dps[self.dp]
        if same_dp_value(after.dps.get(self.dp), previous):
            return self._finish("not_needed", "not_needed")
        if self.keep:
            return self._finish("kept", "kept")
        answer = self.ctx.prompt("restore_prompt")
        if answer is not None and answer.strip().lower() in NO_ANSWERS:
            return self._finish("kept", "kept")
        client.raw_write(self.device_id, self.dp, previous)
        check = self._read(client)
        value = check.dps.get(self.dp)
        self.record["restore_read"] = value
        if same_dp_value(value, previous):
            self._finish("restored", "restored", dp=self.dp, value=json.dumps(value))
            return EXIT_OK
        self._finish_failed(previous, "restore_failed", dp=self.dp, value=json.dumps(value))
        return EXIT_DEVICE

    def _restore_error(self, before: Snapshot, error: CliError) -> int:
        """A C5 or read error after the write (BR3.4): ``restore_failed`` and the command."""
        code = error.code if isinstance(error, RemoteError) else error.key
        self.record["error"] = code
        self._finish_failed(before.dps[self.dp], "restore_error", code=code, dp=self.dp)
        return EXIT_DEVICE

    def _finish_failed(self, previous: Any, key: str, **args: Any) -> None:
        command = restore_command(self.device_id, self.dp, previous)
        self.record["restore_command"] = command
        self._finish("restore_failed", key, **args)
        self.ctx.say("restore_with", command=command)

    def _finish(self, restore: str, key: str, **args: Any) -> int:
        self.record["restore"] = restore
        self._save()
        self.ctx.say(key, **args)
        return EXIT_OK

    def _print_diff(self, diff: dict[str, Any]) -> None:
        if not any(diff.values()):
            self.ctx.say("no_change")
            return
        for label in ("added", "removed", "changed"):
            for dp, value in diff[label].items():
                self.ctx.print(f"  {self.ctx.t('diff_' + label)} {dp}: {json.dumps(value)}")

    def _save(self) -> None:
        path = self.path
        if path is None:
            return
        write_document(path, self.record, self.ctx.redaction)
        if not self._announced:
            self._announced = True
            self.ctx.say("saved", path=str(path))


def run_test_write(
    ctx: CliContext, device_id: str, dp: str, value_text: str, *, confirm: bool, keep: bool
) -> int:
    """Entry point of ``gateway test-write``."""
    return TestWrite(ctx, device_id, dp, parse_value(value_text), keep=keep).run(confirm)
