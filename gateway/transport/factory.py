"""Transport selection by ``GATEWAY_TRANSPORT`` (BR2.1).

``fake`` gives every device a ``FakeTuyaTransport``. ``tinytuya`` (the
default) needs the TinyTuya transport from unit U3; until then each device
gets a configuration error that says so.
"""

from __future__ import annotations

from gateway.registry.config import DeviceConfig, TransportKind
from gateway.secrets.env import DeviceSecrets
from gateway.transport.base import TuyaTransport
from gateway.transport.fake import FakeDevice, FakeTuyaTransport
from gateway.validation import ValidationIssue


class TransportUnavailableError(Exception):
    """The device cannot get a transport; ``issue`` explains why (no values)."""

    def __init__(self, issue: ValidationIssue) -> None:
        self.issue = issue
        super().__init__(issue.render())


class TransportFactory:
    """Creates one transport instance per device and remembers the simulated ones."""

    def __init__(self, kind: TransportKind) -> None:
        self.kind = kind
        self.fakes: dict[str, FakeTuyaTransport] = {}

    def create(
        self, device: DeviceConfig, secrets: DeviceSecrets | None, *, register: bool = True
    ) -> TuyaTransport:
        """A new transport instance; ``register=False`` for a temporary one (test_connection)."""
        if self.kind is TransportKind.FAKE:
            transport = FakeTuyaTransport(FakeDevice(device_id=device.device_id))
            if register:
                self.fakes[device.device_id] = transport
            return transport
        raise TransportUnavailableError(
            ValidationIssue(
                "GATEWAY_TRANSPORT",
                "fake (the TinyTuya transport arrives in unit U3)",
            )
        )
