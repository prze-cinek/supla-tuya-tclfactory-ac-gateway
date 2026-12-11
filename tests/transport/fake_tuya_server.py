"""Local Tuya LAN simulator for the transport tests (plan Step 2; RD-U3-4).

``FakeTuyaServer`` listens on ``127.0.0.1`` on a port chosen by the system
and speaks the Tuya LAN protocol 3.3 (or 3.4, with session key
negotiation) with the fake test key ``TEST_LOCAL_KEY``. Frames are packed
and encrypted with TinyTuya's own helpers, so the tests run the real
``tinytuya.Device`` against it. No device and no network beyond
``localhost`` are needed; no real key or device id is used.

Modes (``Mode``):

- ``ANSWER``: status queries get the DPS, a write gets an empty
  acknowledgement and then a status frame with the written DPS;
- ``SILENT``: frames are read and never answered;
- ``CLOSE``: the connection is closed at the first frame;
- ``EMPTY_ACK``: every request gets an empty acknowledgement, then silence.

A frame encrypted with another key (a wrong ``local_key``) is never
answered. A frame of another protocol version is ignored or, with
``foreign="close"``, closes the connection. ``push`` sends a status change
to every open connection; ``push_damaged`` sends a frame whose content is
not JSON.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256
from typing import Any, cast

import tinytuya

TEST_LOCAL_KEY = "simulatorkey0001"
"""The fake 16-character key of the simulator (allow-listed for gitleaks in Step 10)."""
WRONG_LOCAL_KEY = "simulatorkey9999"
TEST_DEVICE_ID = "sim-tuya-device-01"

PREFIX_55AA = 0x000055AA
PREFIX_6699_BIN = b"\x00\x00\x66\x99"
NO_HEADER_COMMANDS = frozenset({3, 4, 5, 9, 10, 16, 18, 64})
CONTROL, STATUS, HEART_BEAT, DP_QUERY, CONTROL_NEW, DP_QUERY_NEW = 7, 8, 9, 10, 13, 16
SESS_KEY_NEG_START, SESS_KEY_NEG_RESP, SESS_KEY_NEG_FINISH = 3, 4, 5


class Mode(StrEnum):
    ANSWER = "answer"
    SILENT = "silent"
    CLOSE = "close"
    EMPTY_ACK = "empty_ack"


def _cipher(key: bytes) -> Any:
    return tinytuya.AESCipher(key)


def _encrypt(key: bytes, raw: bytes) -> bytes:
    return cast("bytes", _cipher(key).encrypt(raw, False))


def _decrypt(key: bytes, data: bytes) -> bytes:
    return cast("bytes", _cipher(key).decrypt(data, False, decode_text=False, verify_padding=True))


@dataclass
class _Session:
    """One TCP connection of a client."""

    conn: socket.socket
    send_lock: threading.Lock = field(default_factory=threading.Lock)
    local_nonce: bytes = b""
    remote_nonce: bytes = b""
    session_key: bytes | None = None
    seqno: int = 1
    open: bool = True


class FakeTuyaServer:
    """One simulated Tuya device on a local TCP port."""

    def __init__(
        self,
        *,
        version: str = "3.3",
        local_key: str = TEST_LOCAL_KEY,
        dps: dict[str, Any] | None = None,
        mode: Mode = Mode.ANSWER,
        foreign: str = "silent",
    ) -> None:
        if version not in ("3.3", "3.4"):
            raise ValueError("the simulator speaks 3.3 and 3.4 only")
        self.version = version
        self.key = local_key.encode("latin1")
        self.dps: dict[str, Any] = dict(dps if dps is not None else {"1": True, "2": 230})
        self.mode = mode
        self.foreign = foreign
        self.writes: list[dict[str, Any]] = []
        self.commands: list[int] = []
        self.connections = 0
        self._sessions: list[_Session] = []
        self._lock = threading.Lock()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(16)
        self._listener.settimeout(0.1)
        self._running = False
        self._threads: list[threading.Thread] = []

    @property
    def port(self) -> int:
        return int(self._listener.getsockname()[1])

    # --- lifecycle -------------------------------------------------------------------

    def start(self) -> FakeTuyaServer:
        self._running = True
        self._spawn(self._accept)
        return self

    def stop(self) -> None:
        self._running = False
        with self._lock:
            sessions = list(self._sessions)
        for session in sessions:
            self._close(session)
        self._listener.close()
        for thread in self._threads:
            thread.join(2)

    def __enter__(self) -> FakeTuyaServer:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    def _spawn(self, target: Any, *args: Any) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _accept(self) -> None:
        while self._running:
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            conn.settimeout(0.1)
            session = _Session(conn)
            with self._lock:
                self._sessions.append(session)
                self.connections += 1
            self._spawn(self._serve, session)

    def _close(self, session: _Session) -> None:
        session.open = False
        with contextlib.suppress(OSError):
            session.conn.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            session.conn.close()
        with self._lock:
            if session in self._sessions:
                self._sessions.remove(session)

    # --- receiving -------------------------------------------------------------------

    def _serve(self, session: _Session) -> None:
        buffer = b""
        while self._running and session.open:
            try:
                chunk = session.conn.recv(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            if not chunk:
                break
            buffer += chunk
            buffer = self._frames(session, buffer)
        self._close(session)

    def _frames(self, session: _Session, buffer: bytes) -> bytes:
        while len(buffer) >= 16:
            if buffer.startswith(PREFIX_6699_BIN):
                self._on_foreign(session)
                return b""
            try:
                header = tinytuya.parse_header(buffer)
            except Exception:
                self._on_foreign(session)
                return b""
            if len(buffer) < header.total_length:
                return buffer
            frame, buffer = buffer[: header.total_length], buffer[header.total_length :]
            self._frame(session, frame)
            if not session.open:
                return b""
        return buffer

    def _on_foreign(self, session: _Session) -> None:
        if self.foreign == "close":
            self._close(session)

    def _frame_key(self, session: _Session) -> bytes | None:
        if self.version == "3.3":
            return None
        return session.session_key or self.key

    def _frame(self, session: _Session, frame: bytes) -> None:
        try:
            message = tinytuya.unpack_message(
                frame, hmac_key=self._frame_key(session), no_retcode=True
            )
        except Exception:
            self._on_foreign(session)
            return
        if not message.crc_good:
            self._on_foreign(session)
            return
        self.commands.append(int(message.cmd))
        if self.mode is Mode.CLOSE:
            self._close(session)
            return
        if self.version == "3.4" and message.cmd in (SESS_KEY_NEG_START, SESS_KEY_NEG_FINISH):
            self._negotiate(session, int(message.cmd), bytes(message.payload))
            return
        content = self._plaintext(session, int(message.cmd), bytes(message.payload))
        if content is None:
            return  # another key: a device does not answer
        self._answer(session, int(message.cmd), content)

    def _plaintext(self, session: _Session, cmd: int, payload: bytes) -> dict[str, Any] | None:
        key = session.session_key if self.version == "3.4" else self.key
        if key is None:
            return None
        try:
            if self.version == "3.3" and payload.startswith(b"3.3"):
                payload = payload[15:]
            raw = _decrypt(key, payload)
            if raw.startswith(self.version.encode()):
                raw = raw[15:]
            document = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            return None
        return document if isinstance(document, dict) else None

    # --- 3.4 session key -------------------------------------------------------------

    def _negotiate(self, session: _Session, cmd: int, payload: bytes) -> None:
        try:
            plain = _decrypt(self.key, payload)
        except ValueError:
            return
        if cmd == SESS_KEY_NEG_START:
            session.local_nonce = plain[:16]
            session.remote_nonce = os.urandom(16)
            proof = hmac.new(self.key, session.local_nonce, sha256).digest()
            content = _encrypt(self.key, session.remote_nonce + proof)
            self._send(session, SESS_KEY_NEG_RESP, content, hmac_key=self.key)
            return
        mixed = bytes(a ^ b for a, b in zip(session.local_nonce, session.remote_nonce, strict=True))
        session.session_key = cast("bytes", _cipher(self.key).encrypt(mixed, False, pad=False))

    # --- answering -------------------------------------------------------------------

    def _answer(self, session: _Session, cmd: int, request: dict[str, Any]) -> None:
        if self.mode is Mode.SILENT:
            return
        if self.mode is Mode.EMPTY_ACK:
            self._send(session, cmd, b"")
            return
        if cmd in (DP_QUERY, DP_QUERY_NEW):
            self._send(session, cmd, self._seal(session, {"dps": dict(self.dps)}, header=False))
        elif cmd in (CONTROL, CONTROL_NEW):
            data = request.get("data")
            values = request.get("dps") or (data.get("dps") if isinstance(data, dict) else None)
            changed = dict(values) if isinstance(values, dict) else {}
            self.writes.append(changed)
            self.dps.update(changed)
            self._send(session, cmd, b"")
            self._send(session, STATUS, self._seal(session, {"dps": changed}, header=True))
        elif cmd == HEART_BEAT:
            self._send(session, HEART_BEAT, b"")

    def _seal(self, session: _Session, document: dict[str, Any], *, header: bool) -> bytes:
        document = {**document, "t": int(time.time())}
        raw = json.dumps(document, separators=(",", ":")).encode("utf-8")
        return self._seal_raw(session, raw, header=header)

    def _seal_raw(self, session: _Session, raw: bytes, *, header: bool) -> bytes:
        version_header = self.version.encode() + b"\x00" * 12
        if self.version == "3.4":
            key = session.session_key or self.key
            return _encrypt(key, (version_header if header else b"") + raw)
        encrypted = _encrypt(self.key, raw)
        return (version_header + encrypted) if header else encrypted

    def _send(
        self, session: _Session, cmd: int, content: bytes, *, hmac_key: bytes | None = None
    ) -> None:
        if self.version == "3.4" and hmac_key is None:
            hmac_key = session.session_key or self.key
        with session.send_lock:
            message = tinytuya.TuyaMessage(
                session.seqno, cmd, 0, struct.pack(">I", 0) + content, 0, True, PREFIX_55AA, None
            )
            session.seqno += 1
            data = cast("bytes", tinytuya.pack_message(message, hmac_key=hmac_key))
            with contextlib.suppress(OSError):
                session.conn.sendall(data)

    # --- test controls -----------------------------------------------------------------

    def _ready_sessions(self) -> list[_Session]:
        with self._lock:
            sessions = list(self._sessions)
        if self.version == "3.4":
            return [session for session in sessions if session.session_key is not None]
        return sessions

    def push(self, dps: dict[str, Any]) -> int:
        """Change DPS as a remote control would and report them; returns the receivers."""
        self.dps.update(dps)
        sessions = self._ready_sessions()
        for session in sessions:
            self._send(session, STATUS, self._seal(session, {"dps": dict(dps)}, header=True))
        return len(sessions)

    def push_damaged(self) -> int:
        """A status frame whose decrypted content is not JSON."""
        sessions = self._ready_sessions()
        for session in sessions:
            self._send(session, STATUS, self._seal_raw(session, b"not json at all!", header=True))
        return len(sessions)

    def drop_connections(self) -> None:
        """Close every open connection, as a device that resets."""
        with self._lock:
            sessions = list(self._sessions)
        for session in sessions:
            self._close(session)

    def open_connections(self) -> int:
        with self._lock:
            return len(self._sessions)
