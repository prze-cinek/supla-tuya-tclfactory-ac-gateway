"""SecretStore: device secrets from variables, files and the encrypted store (BR2.1-BR2.6).

- ``gateway.secrets.env``: secret references and their sources (variable,
  ``<NAME>_FILE``, ``/run/secrets``).
- ``gateway.secrets.store``: the encrypted store ``/data/secrets/store.enc`` (SD-U4-3).
"""

from gateway.secrets.env import (
    DeviceSecrets,
    SecretReference,
    SecretResolution,
    resolve_device_secrets,
    resolve_name,
    resolve_reference,
)
from gateway.secrets.store import (
    KeyMode,
    LockReason,
    SecretStore,
    SecretStoreError,
    SecretStoreLockedError,
    StoredSecret,
    StoreStatus,
    password_from_environment,
    reconcile,
)

__all__ = [
    "DeviceSecrets",
    "KeyMode",
    "LockReason",
    "SecretReference",
    "SecretResolution",
    "SecretStore",
    "SecretStoreError",
    "SecretStoreLockedError",
    "StoreStatus",
    "StoredSecret",
    "password_from_environment",
    "reconcile",
    "resolve_device_secrets",
    "resolve_name",
    "resolve_reference",
]
