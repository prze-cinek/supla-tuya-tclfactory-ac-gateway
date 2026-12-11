"""Admin socket client for the container end-to-end test (contract C5, plan Step 14 of U4).

Run inside the container: ``docker exec -i <container> python - < admin_test_client.py``
(``docker exec`` runs as the image user 10001, so ``SO_PEERCRED`` lets it in).
Standard library only. Environment: ``E2E_DEVICES`` (comma-separated device
ids, the first is read, the last is reset). Prints one JSON object with the
answers and every line sent and received, so the caller can search the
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
ADMIN = os.path.join(RUN_DIR, "admin.sock")


class AdminClient:
    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(ADMIN)
        self.buffer = b""
        self.traffic: list[str] = []
        self.counter = 0

    def _receive(self, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("no answer in time")
            self.sock.settimeout(remaining)
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        text = line.decode()
        self.traffic.append("< " + text)
        message = json.loads(text)
        if not isinstance(message, dict):
            raise ValueError("not a JSON object")
        return message

    def request(self, kind: str, timeout: float = 10, **fields: Any) -> dict[str, Any]:
        self.counter += 1
        request_id = f"e2e-admin-{self.counter}"
        line = json.dumps({"v": 1, "type": kind, "request_id": request_id, **fields})
        self.traffic.append("> " + line)
        self.sock.sendall(line.encode() + b"\n")
        deadline = time.monotonic() + timeout
        while True:
            message = self._receive(max(deadline - time.monotonic(), 0.01))
            if message.get("request_id") == request_id and message.get("type") != "event":
                return message


def wait_online(client: AdminClient, device_ids: list[str], timeout: float) -> dict[str, str]:
    """Connection state per device once all are online, or the last states seen."""
    deadline = time.monotonic() + timeout
    states: dict[str, str] = {}
    while time.monotonic() < deadline:
        answer = client.request("list_devices")
        devices = answer.get("data", {}).get("devices", [])
        states = {item["device_id"]: item["connection_state"] for item in devices}
        if all(states.get(device_id) == "online" for device_id in device_ids):
            break
        time.sleep(0.5)
    return states


def run() -> dict[str, Any]:
    device_ids = [item for item in os.environ.get("E2E_DEVICES", "").split(",") if item]
    first, last = device_ids[0], device_ids[-1]
    client = AdminClient()
    report: dict[str, Any] = {}
    report["states_before"] = wait_online(client, device_ids, 20)
    report["list_devices"] = client.request("list_devices")
    report["read_dps"] = client.request("read_dps", device_id=first)
    report["raw_write_unconfirmed"] = client.request(
        "raw_write", device_id=first, dp="1", value=True
    )
    report["reset_device"] = client.request("reset_device", device_id=last)
    report["states_after"] = wait_online(client, device_ids, 20)
    report["read_dps_others"] = {
        device_id: client.request("read_dps", device_id=device_id) for device_id in device_ids
    }
    report["traffic"] = client.traffic
    return report


if __name__ == "__main__":
    json.dump(run(), sys.stdout)
    sys.stdout.write("\n")
