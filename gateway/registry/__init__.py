"""DeviceRegistry: configuration, stable channel ranges and the data volume (U4).

- ``gateway.registry.config``: ``gateway.yaml`` and ``devices.panel.yaml`` (C6).
- ``gateway.registry.channels``: ``channels.json`` with ranges, ``subdevice_id`` and
  reservations (BR1.1-BR1.4, BR1.11, BR1.12).
- ``gateway.registry.storage``: atomic writes and the single volume writer (RD-U4-3).
"""

from gateway.registry.channels import (
    CHANNEL_LIMIT,
    CHANNELS_FILE,
    AllocationStatus,
    ChannelAllocation,
    ChannelStore,
    ChannelStoreError,
    ConfirmMismatchError,
    DeviceRegistry,
    RegisteredDevice,
    ReservationActiveError,
    ReservedReason,
    UnknownReservationError,
    allocate,
    assign_ranges,
    list_reservations,
    release_reservation,
    reserve,
    subdevice_ids,
)
from gateway.registry.storage import VolumeWriter, ensure_data_dirs, write_atomic

__all__ = [
    "CHANNELS_FILE",
    "CHANNEL_LIMIT",
    "AllocationStatus",
    "ChannelAllocation",
    "ChannelStore",
    "ChannelStoreError",
    "ConfirmMismatchError",
    "DeviceRegistry",
    "RegisteredDevice",
    "ReservationActiveError",
    "ReservedReason",
    "UnknownReservationError",
    "VolumeWriter",
    "allocate",
    "assign_ranges",
    "ensure_data_dirs",
    "list_reservations",
    "release_reservation",
    "reserve",
    "subdevice_ids",
    "write_atomic",
]
