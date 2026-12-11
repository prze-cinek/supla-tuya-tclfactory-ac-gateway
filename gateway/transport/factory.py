"""Transport selection by ``GATEWAY_TRANSPORT`` (BR2.1).

``fake`` gives every device a ``FakeTuyaTransport``. ``tinytuya`` (the
default) gives every device a ``TinyTuyaTransport`` (unit U3) with the
device's address, protocol version and secrets; a device without secrets
gets a configuration error. ``discover`` runs the UDP discovery of the
selected transport (C5 ``discover``, BR8.2).
"""

from __future__ import annotations

from gateway.observability.redaction import RedactionList
from gateway.registry.config import DeviceConfig, TransportKind
from gateway.secrets.env import DeviceSecrets
from gateway.transport.base import DiscoveredDevice, TuyaTransport
from gateway.transport.discovery import discover
from gateway.transport.fake import FakeDevice, FakeTuyaTransport
from gateway.transport.tinytuya import TinyTuyaTransport
from gateway.validation import ValidationIssue

DEFAULT_TRANSPORT_CALL_S = 5.0


class TransportUnavailableError(Exception):
    """The device cannot get a transport; ``issue`` explains why (no values)."""

    def __init__(self, issue: ValidationIssue) -> None:
        self.issue = issue
        super().__init__(issue.render())


class TransportFactory:
    """Creates one transport instance per device and remembers the simulated ones."""

    def __init__(
        self,
        kind: TransportKind,
        *,
        transport_call_s: float = DEFAULT_TRANSPORT_CALL_S,
        redaction: RedactionList | None = None,
        discovered: list[DiscoveredDevice] | None = None,
    ) -> None:
        self.kind = kind
        self.transport_call_s = transport_call_s
        self.redaction = redaction
        self.discovered = list(discovered or [])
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
        if secrets is None:
            raise TransportUnavailableError(
                ValidationIssue(
                    f"devices.{device.device_id}.connection",
                    "device_id and local_key for GATEWAY_TRANSPORT=tinytuya",
                )
            )
        return TinyTuyaTransport(
            device.device_id,
            device.address,
            secrets.device_id,
            secrets.local_key,
            protocol_version=device.protocol_version,
            transport_call_s=self.transport_call_s,
            redaction=self.redaction,
        )

    def discover(self, timeout_s: float) -> list[DiscoveredDevice]:
        """Devices announcing themselves on the network; the simulated list for ``fake``."""
        if self.kind is TransportKind.FAKE:
            return list(self.discovered)
        return discover(timeout_s)
