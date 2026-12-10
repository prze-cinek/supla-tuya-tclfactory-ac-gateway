"""SUPLA gateway for Tuya-based air conditioners."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__: str = version("supla-tuya-gateway")
except PackageNotFoundError:  # pragma: no cover - only when run from a raw checkout
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
