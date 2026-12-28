"""Core library API (contract C7): StateSync, DeviceRegistry, Observability and Admin.

``CoreRuntime.open`` runs the start of the core (WF1): it reads
``gateway.yaml`` and ``devices.panel.yaml``, unlocks the secret store,
reconciles it with both files, loads the profile library, assigns channel
ranges and prepares one ``DeviceSpec`` per device entry. ``start`` starts
the supervisors. The bridge (U5), the panel (U7), the CLI (U3) and the admin
socket use only the methods of this class.

Panel operations (WF5-WF7):

- ``add_device`` refuses an id that has any entry in either file
  (``ConflictActiveIdError``), writes the secrets to the store, the entry
  (with ``secret_ref`` only) to ``devices.panel.yaml`` and the range to
  ``channels.json``, in this order, under the single volume writer; a
  failure undoes the earlier writes. Then the supervisor starts and
  ``DeviceAdded`` is published.
- ``remove_device`` works only for panel entries and keeps the range
  reserved.
- ``test_connection`` probes a new device with a temporary transport and
  writes nothing.

Admin extensions of U3 (BR8.2, BR8.5): ``discover`` listens for Tuya
broadcasts in a worker thread, one discovery at a time; ``list_devices``
and ``read_dps`` carry ``device_hash`` and ``protocol_version``.

Panel extensions of U7 (C7 E3-E7, E9, all additive in ``v1``):
``SecretStoreLockedError`` and ``PanelFileUnusableError`` are subclasses of
the errors raised before, ``list_profiles`` lists the loaded profiles,
``report_problem`` adds a problem of one source to ``status().problems``
and ``precheck_command`` checks a command without side effects.

``CoreRuntime`` is built of parts, one file for each area; a part names the
parts it needs as its base classes: ``base`` (shared state) <- ``history``,
``readings``, ``specs``, ``panel_file``, ``backups`` <- ``views`` <-
``settings``, ``pause``, ``room``, ``diagnostics`` <- ``devices`` <- ``profiles`` <-
``runtime``. The errors and views are in ``model``.

Every view returned here is a type without secret fields (SD-U4-2).
"""

from gateway.core.base import YAML_DEFINED
from gateway.core.model import (
    ChannelRangeFullError,
    ConfirmIdMismatchError,
    ConflictActiveIdError,
    CorePaths,
    CoreValidationError,
    DeviceConfigView,
    NewDevice,
    PanelFileUnusableError,
    PauseRefusedError,
    ProfileSummary,
    Reservation,
    ReservationInUseError,
    SecretStoreLockedError,
    StorageError,
    TestConnectionResult,
)
from gateway.core.pause import PAUSE_MAX_MINUTES, PAUSE_MIN_MINUTES
from gateway.core.runtime import CoreRuntime

__all__ = [
    "PAUSE_MAX_MINUTES",
    "PAUSE_MIN_MINUTES",
    "YAML_DEFINED",
    "ChannelRangeFullError",
    "ConfirmIdMismatchError",
    "ConflictActiveIdError",
    "CorePaths",
    "CoreRuntime",
    "CoreValidationError",
    "DeviceConfigView",
    "NewDevice",
    "PanelFileUnusableError",
    "PauseRefusedError",
    "ProfileSummary",
    "Reservation",
    "ReservationInUseError",
    "SecretStoreLockedError",
    "StorageError",
    "TestConnectionResult",
]
