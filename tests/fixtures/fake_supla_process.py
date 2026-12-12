"""Stand-in for the SUPLA process in runtime tests (unit-test-instructions.md, "Mockowanie").

Usage: ``python fake_supla_process.py <mode>``

- ``env``: print the environment as one JSON line and exit 0.
- ``exit``: exit with code 1 at once (an unexpected exit: backoff).
- ``exit3``: exit with code 3 at once (the channel set changed: restart now).
- ``exit4``: write ``blocked-reason`` (``identity_corrupt``) in
  ``$GATEWAY_DATA_DIR/supla`` when set, then exit with code 4 (blocked).
- ``ignore-term``: ignore SIGTERM and sleep (to test SIGKILL after the grace time).
- ``bridge``: connect to ``GATEWAY_BRIDGE_SOCKET``, send ``hello``, a
  ``supla_status`` and a heartbeat every 0.2 s; exit 0 on SIGTERM.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import time


def bridge() -> int:
    stopping = False

    def on_term(signum: int, frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, on_term)
    path = os.environ["GATEWAY_BRIDGE_SOCKET"]
    for _ in range(100):
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(path)
            break
        except OSError:
            time.sleep(0.05)
    else:
        return 2
    hello = {"v": 2, "type": "hello", "client": "test-supla", "supported_versions": [2]}
    status = {
        "v": 2,
        "type": "supla_status",
        "cloud_connection": "disconnected",
        "registration": "error",
        "last_error": "not_configured: SUPLA_EMAIL",
    }
    client.sendall((json.dumps(hello) + "\n" + json.dumps(status) + "\n").encode())
    print("supla INFO test stand-in connected", flush=True)
    while not stopping:
        beat = {"v": 2, "type": "heartbeat", "ts": "2026-12-10T00:00:00Z"}
        try:
            client.sendall((json.dumps(beat) + "\n").encode())
        except OSError:
            return 1
        time.sleep(0.2)
    print("supla INFO test stand-in stopping", flush=True)
    return 0


def main(mode: str) -> int:
    if mode == "env":
        print(json.dumps(dict(os.environ)), flush=True)
        return 0
    if mode == "exit":
        return 1
    if mode == "exit3":
        return 3
    if mode == "exit4":
        data_dir = os.environ.get("GATEWAY_DATA_DIR")
        if data_dir:
            supla = os.path.join(data_dir, "supla")
            os.makedirs(supla, mode=0o700, exist_ok=True)
            with open(os.path.join(supla, "blocked-reason"), "w", encoding="ascii") as handle:
                handle.write("identity_corrupt\n")
        return 4
    if mode == "ignore-term":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        print("ready", flush=True)
        time.sleep(30)
        return 0
    return bridge()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
