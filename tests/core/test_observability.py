"""Tests for redaction, logs, recent errors, status and health (plan Step 7; S10 part, S16).

Every secret here is a fake test value.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import stat
import sys
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from core.conftest import FakeClock
from gateway.observability import (
    REDACTED,
    DeviceStatus,
    ErrorKind,
    ErrorLog,
    ErrorLogHandler,
    HealthInputs,
    HealthWriter,
    RedactingFormatter,
    RedactionList,
    StatusBoard,
    add_file_handler,
    configure_logging,
    evaluate_health,
    install_exception_hooks,
    install_library_log_redaction,
    read_health,
)

FAKE_LOCAL_KEY = "test-local-key-0001"
FAKE_DEVICE_ID = "test-device-id-0001"
FAKE_GUID = "test-guid-0001"


@pytest.fixture(autouse=True)
def restore_gateway_logger() -> Iterator[None]:
    logger = logging.getLogger("gateway")
    handlers, level, propagate = list(logger.handlers), logger.level, logger.propagate
    yield
    for handler in logger.handlers:
        if handler not in handlers:
            handler.close()
    logger.handlers[:] = handlers
    logger.setLevel(level)
    logger.propagate = propagate


def secrets_list() -> RedactionList:
    return RedactionList([FAKE_LOCAL_KEY, FAKE_DEVICE_ID, FAKE_GUID, "abc"])


async def test_redaction_in_log_lines_tracebacks_and_exception_hooks() -> None:
    redaction = secrets_list()
    stream = io.StringIO()
    configure_logging("INFO", redaction, stream)
    log = logging.getLogger("gateway.test")
    log.info("connect key=%s id=%s", FAKE_LOCAL_KEY, FAKE_DEVICE_ID)
    try:
        raise RuntimeError(f"bad key {FAKE_LOCAL_KEY}\nsecond line")
    except RuntimeError:
        log.exception("failed")
    restore = install_exception_hooks(asyncio.get_running_loop())
    try:
        thread = threading.Thread(target=lambda: _raise(FAKE_GUID), name="worker")
        thread.start()
        thread.join()
        sys.excepthook(ValueError, ValueError(FAKE_DEVICE_ID), None)
        loop = asyncio.get_running_loop()
        loop.call_exception_handler({"message": "task failed", "exception": KeyError(FAKE_GUID)})
    finally:
        restore()
    output = stream.getvalue()
    lines = output.splitlines()
    assert len(lines) == 5
    assert lines[0].split(" ")[1:4] == ["core", "INFO", "gateway.test"]
    assert lines[0].endswith(f"connect key={REDACTED} id={REDACTED}")
    assert "thread=worker" in lines[2]
    assert "task failed" in lines[4]
    for secret in (FAKE_LOCAL_KEY, FAKE_DEVICE_ID, FAKE_GUID):
        assert secret not in output


def _raise(value: str) -> None:
    raise ValueError(value)


def test_short_values_are_replaced_as_whole_words_and_objects_recursively() -> None:
    redaction = secrets_list()
    assert redaction.redact("abc abcd xabc (abc)") == f"{REDACTED} abcd xabc ({REDACTED})"
    document: dict[str, Any] = {
        "devices": [{"name": f"key {FAKE_LOCAL_KEY}", "count": 3}],
        FAKE_GUID: (FAKE_DEVICE_ID, None),
    }
    assert redaction.redact_obj(document) == {
        "devices": [{"name": f"key {REDACTED}", "count": 3}],
        REDACTED: [REDACTED, None],
    }
    assert len(redaction) == 4
    redaction.add(None, "")
    assert len(redaction) == 4


def test_log_file_rotates_with_mode_0600(tmp_path: Path) -> None:
    redaction = secrets_list()
    configure_logging("INFO", redaction, io.StringIO())
    path = tmp_path / "logs" / "gateway.log"
    handler = add_file_handler(path, max_bytes=400, backups=2, redaction=redaction)
    assert handler is not None
    log = logging.getLogger("gateway.test")
    for index in range(30):
        log.info("line %d key=%s", index, FAKE_LOCAL_KEY)
    handler.flush()
    files = sorted(item.name for item in path.parent.iterdir())
    assert files == ["gateway.log", "gateway.log.1", "gateway.log.2"]
    for name in files:
        file = path.parent / name
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        assert FAKE_LOCAL_KEY not in file.read_text(encoding="utf-8")
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_s16_unusable_log_directory_keeps_only_the_container_output(tmp_path: Path) -> None:
    stream = io.StringIO()
    redaction = RedactionList()
    configure_logging("INFO", redaction, stream)
    blocker = tmp_path / "logs"
    blocker.write_text("not a directory", encoding="utf-8")
    assert add_file_handler(blocker / "gateway.log", 1024, 1, redaction) is None
    assert "log file disabled, logging to the container output only" in stream.getvalue()
    logging.getLogger("gateway.test").info("still logged")
    assert "still logged" in stream.getvalue()


def test_error_log_keeps_the_last_100_redacted_entries() -> None:
    errors = ErrorLog(secrets_list())
    for index in range(105):
        errors.add(ErrorKind.DEVICE, f"error {index} key={FAKE_LOCAL_KEY}", scope="salon")
    assert len(errors) == 100
    newest = errors.recent(3)
    assert [entry.message for entry in newest] == [
        f"error {index} key={REDACTED}" for index in (104, 103, 102)
    ]
    assert errors.recent(1000)[-1].message.startswith("error 5 ")
    assert newest[0].to_dict()["kind"] == "device"
    assert errors.recent(-1) == []


def test_error_records_from_logging_reach_the_error_log() -> None:
    errors = ErrorLog(secrets_list())
    configure_logging("INFO", errors.redaction, io.StringIO())
    logger = logging.getLogger("gateway")
    handler = ErrorLogHandler(errors)
    logger.addHandler(handler)
    log = logging.getLogger("gateway.test")
    log.warning("not an error")
    log.error("store locked", extra={"error_kind": "secret_store"})
    log.error("device lost", extra={"error_kind": "unknown-kind", "error_scope": "salon"})
    try:
        raise OSError(FAKE_LOCAL_KEY)
    except OSError:
        log.exception("write failed")
    entries = errors.recent()
    assert [(entry.kind, entry.scope) for entry in entries] == [
        (ErrorKind.INTERNAL, "gateway"),
        (ErrorKind.INTERNAL, "salon"),
        (ErrorKind.SECRET_STORE, "gateway"),
    ]
    assert entries[0].message == f"write failed (OSError: {REDACTED})"


def test_status_has_every_field_and_no_secrets() -> None:
    redaction = secrets_list()
    board = StatusBoard()
    assert board.report_supla_status(
        {"cloud_connection": "connected", "registration": "registered", "guid": FAKE_GUID}
    )
    assert not board.report_supla_status(
        {"cloud_connection": "connected", "registration": "registered"}
    )
    board.bridge_connected = True
    devices = [
        DeviceStatus(
            "salon",
            "Salon",
            "yaml",
            "offline",
            protocol_version="3.3",
            last_read_at="2026-12-11T09:00:00.000Z",
            next_retry_at="2026-12-11T09:00:04.000Z",
            error_kind="timeout",
            hint=f"note {FAKE_LOCAL_KEY}",
            abandoned_threads=2,
        ),
        DeviceStatus("kitchen", "Kitchen", "panel", "config_error", validation_error="x"),
    ]
    settings = {"gateway.timeouts.poll_interval_s": {"value": 60.0, "source": "default"}}
    reason = "wrong_password"
    status = board.build(devices, "locked", settings, secret_store_reason=reason)
    document = status.to_dict(redaction)
    assert document["supla"] == {"cloud_connection": "connected", "registration": "registered"}
    assert document["bridge_connected"] is True
    assert document["secret_store"] == "locked"  # noqa: S105 - a store state
    assert document["abandoned_threads"] == 2
    assert document["devices"][0]["next_retry_at"] == "2026-12-11T09:00:04.000Z"
    assert document["devices"][0]["hint"] == f"note {REDACTED}"
    assert document["effective_config"] == settings
    assert document["version"]
    text = json.dumps(document)
    for secret in (FAKE_LOCAL_KEY, FAKE_DEVICE_ID, FAKE_GUID):
        assert secret not in text


def health(**changes: Any) -> dict[str, Any]:
    document = {
        "supla_process": "running",
        "bridge_connection": "connected",
        "bridge_gap_s": 0.0,
        "started_at": "2026-12-11T09:00:00.000Z",
        "checked_at": "2026-12-11T09:05:00.000Z",
        "devices": {"salon": "offline", "kitchen": "auth_error"},
    }
    document.update(changes)
    return document


@pytest.mark.parametrize(
    ("changes", "seconds_after_check", "reasons"),
    [
        ({}, 1, []),
        ({"supla_process": "down"}, 1, ["supla process is down"]),
        ({"bridge_gap_s": 31.0}, 1, ["no bridge session for more than 30s"]),
        ({"bridge_gap_s": 30.0}, 1, []),
        (
            {"bridge_gap_s": 55.0, "checked_at": "2026-12-11T09:00:55.000Z"},
            1,
            [],
        ),
        ({}, 31, ["health file older than 30s"]),
        ({"checked_at": "never"}, 1, ["health file has no valid checked_at or started_at"]),
    ],
)
def test_evaluate_health_conditions(
    changes: dict[str, Any], seconds_after_check: float, reasons: list[str]
) -> None:
    document = health(**changes)
    checked = datetime.fromisoformat("2026-12-11T09:05:00.000Z")
    if changes.get("checked_at", "").startswith("2026"):
        checked = datetime.fromisoformat(str(changes["checked_at"]))
    healthy, found = evaluate_health(document, checked + timedelta(seconds=seconds_after_check))
    assert found == reasons
    assert healthy is (not reasons)


async def test_health_writer_writes_every_five_seconds_with_the_start_time(
    tmp_path: Path, clock: FakeClock
) -> None:
    path = tmp_path / "health.json"
    connected = {"value": False}

    def inputs() -> HealthInputs:
        return HealthInputs(
            supla_process="running",
            bridge_connected=connected["value"],
            last_bridge_session=None,
            devices={"salon": "offline"},
        )

    writer = HealthWriter(path, clock, inputs)
    task = asyncio.create_task(writer.run())
    try:
        await _wait_for(lambda: path.exists())
        first = json.loads(path.read_text(encoding="utf-8"))
        assert first["healthy"] is True  # start period: no bridge yet is fine
        assert first["started_at"] == first["checked_at"]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        for _ in range(13):  # 65 s; the time moves only once the writer waits again
            await _wait_for(lambda: clock.sleepers == 1)
            clock.advance(5)
        await _wait_for(lambda: json.loads(path.read_text(encoding="utf-8"))["uptime_s"] >= 65)
        late = json.loads(path.read_text(encoding="utf-8"))
        assert late["healthy"] is False
        assert late["bridge_gap_s"] >= 65
        assert read_health(path, clock.now())[0] == 1
        connected["value"] = True
        await _wait_for(lambda: clock.sleepers == 1)
        clock.advance(5)
        await _wait_for(lambda: json.loads(path.read_text(encoding="utf-8"))["healthy"])
        assert read_health(path, clock.now())[0] == 0
    finally:
        task.cancel()
    code, missing = read_health(tmp_path / "absent.json", clock.now())
    assert code == 1
    assert "missing or unreadable" in missing["reasons"][0]


async def _wait_for(predicate: Any, attempts: int = 200) -> None:
    for _ in range(attempts):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


# --- library loggers (U3 plan Step 5; NFR3.19, SD-U3-4; T5) ------------------------------


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_t5_tinytuya_and_other_library_logs_are_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    last_resort = _Collect()
    monkeypatch.setattr(logging, "lastResort", last_resort)
    stream = io.StringIO()
    extra_stream = io.StringIO()
    extra = logging.StreamHandler(extra_stream)
    redaction = RedactionList([FAKE_LOCAL_KEY])
    extra.setFormatter(RedactingFormatter(redaction))  # as the log file of gateway run
    remove = install_library_log_redaction(redaction, stream)
    remove = install_library_log_redaction(redaction, stream, (extra,))  # replaces, no doubles
    try:
        library = logging.getLogger("tinytuya")
        assert library.propagate is False
        library.debug("debug is never shown key=%s", FAKE_LOCAL_KEY)
        library.warning("socket error with key %s", FAKE_LOCAL_KEY)
        logging.getLogger("urllib3.connectionpool").error("retry with %s", FAKE_LOCAL_KEY)
    finally:
        remove()
    text = stream.getvalue()
    assert FAKE_LOCAL_KEY not in text
    assert text.count(REDACTED) == 2
    assert "debug is never shown" not in text
    assert "core WARNING tinytuya socket error with key [REDACTED]" in text
    assert "tinytuya socket error with key [REDACTED]" in extra_stream.getvalue()
    assert FAKE_LOCAL_KEY not in extra_stream.getvalue()
    assert last_resort.records == []
    assert all(
        not getattr(handler, "_gateway_library_redaction", False)
        for handler in logging.getLogger("tinytuya").handlers + logging.getLogger().handlers
    )
