"""Test bridge client that plays the SUPLA process inside the container (plan Step 24).

Run inside the container: ``docker exec -i <container> python - < bridge_test_client.py``.
Standard library only. It connects to ``/run/gateway/bridge.sock`` as a second
bridge session, runs the skeleton scenario (WF7 step 5) against the simulated
device through the fake control socket, and prints one JSON object with the
results and every line it sent and received, so the caller can search the
traffic for test secrets.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from typing import Any

RUN_DIR = os.environ.get("GATEWAY_RUN_DIR", "/run/gateway")
BRIDGE = os.path.join(RUN_DIR, "bridge.sock")
CONTROL = os.path.join(RUN_DIR, "fake-control.sock")
DEVICE = "test-sim"


class LineSocket:
    """Blocking JSON Lines connection with a receive timeout."""

    def __init__(self, path: str, log: list[str] | None = None) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.buffer = b""
        self.log = log

    def send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message) + "\n"
        if self.log is not None:
            self.log.append("> " + line.strip())
        self.sock.sendall(line.encode())

    def receive(self, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("no message in time")
            self.sock.settimeout(remaining)
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        text = line.decode()
        if self.log is not None:
            self.log.append("< " + text)
        message = json.loads(text)
        if not isinstance(message, dict):
            raise ValueError("not a JSON object")
        return message


class Client:
    def __init__(self) -> None:
        self.traffic: list[str] = []
        self.bridge = LineSocket(BRIDGE, self.traffic)
        self.control = LineSocket(CONTROL)
        self.updates: list[dict[str, Any]] = []
        self.counter = 0

    def handshake(self) -> dict[str, Any]:
        self.bridge.send({"v": 2, "type": "hello", "client": "e2e-test", "supported_versions": [2]})
        welcome = self.bridge.receive(5)
        rooms = self.bridge.receive(5)
        snapshot = self.bridge.receive(5)
        return {"welcome": welcome, "room_sensors": rooms, "snapshot": snapshot}

    def wait_for(self, message_type: str, timeout: float, **fields: Any) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            message = self.bridge.receive(max(deadline - time.monotonic(), 0.01))
            if message.get("type") == "state_update":
                self.updates.append(message)
            if message.get("type") == message_type and all(
                message.get(key) == value for key, value in fields.items()
            ):
                return message

    def control_request(self, request: dict[str, Any]) -> dict[str, Any]:
        self.control.send({"device_id": DEVICE, **request})
        return self.control.receive(5)

    def command(self, changes: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.counter += 1
        command_id = f"e2e-{os.getpid()}-{self.counter}"
        writes_before = len(self.control_request({"action": "writes"})["writes"])
        sent_at = time.monotonic()
        self.bridge.send(
            {
                "v": 2,
                "type": "command",
                "command_id": command_id,
                "device_id": DEVICE,
                "changes": changes,
            }
        )
        result = self.wait_for("command_result", timeout, command_id=command_id)
        writes = self.control_request({"action": "writes"})["writes"][writes_before:]
        write_delay = writes[0]["monotonic"] - sent_at if writes else None
        return {"result": result, "write_delay_s": write_delay, "writes": len(writes)}


def run() -> dict[str, Any]:
    client = Client()
    report: dict[str, Any] = client.handshake()
    confirm_s = float(report["welcome"]["timeouts"]["command_confirm_s"])
    wait = confirm_s + 3
    report["power"] = client.command({"power": True}, wait)
    report["temperature"] = client.command({"target_temperature": 21}, wait)
    client.control_request({"action": "set_failure_mode", "failure_mode": "drop_writes"})
    report["dropped"] = client.command({"target_temperature": 25}, wait)
    client.control_request({"action": "set_failure_mode", "failure_mode": "none"})
    report["mode"] = client.command({"mode": "heat"}, wait)
    client.control_request({"action": "inject_external_change", "dps": {"2": 19}})
    report["external"] = client.wait_for("state_update", 5, device_id=DEVICE)
    report["updates"] = client.updates
    report["traffic"] = client.traffic
    return report


if __name__ == "__main__":
    json.dump(run(), sys.stdout)
    sys.stdout.write("\n")
