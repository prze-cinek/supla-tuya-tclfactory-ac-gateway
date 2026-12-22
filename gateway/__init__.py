"""SUPLA gateway for Tuya-based air conditioners."""

TYPE_CHECKING = False
if TYPE_CHECKING:
    __version__: str
else:

    def __getattr__(name: str) -> str:
        """``__version__`` on first use: importlib.metadata is slow for ``gateway health``."""
        if name != "__version__":
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        from importlib.metadata import PackageNotFoundError, version

        try:
            value = version("supla-tuya-gateway")
        except PackageNotFoundError:  # pragma: no cover - only when run from a raw checkout
            value = "0.0.0+unknown"
        globals()[name] = value
        return value


__all__ = ["__version__"]
