"""Registry of source types: name -> factory taking a URI and the ``watch`` option.

Invariants: names are unique; built-in sources are registered at import time below, one
line each. Adding a source never requires changes outside its module and that line.
"""

from __future__ import annotations

from kubsat_viewer.sources.base import Source, SourceFactory
from kubsat_viewer.sources.folder import FolderSource

_factories: dict[str, SourceFactory] = {}


def register(name: str, factory: SourceFactory) -> None:
    if name in _factories:
        raise ValueError(f"source {name!r} is already registered")
    _factories[name] = factory


def create(name: str, uri: str, *, watch: bool = False) -> Source:
    """Instantiate a source. Raises ``KeyError`` for an unknown name and lets
    ``SourceOpenError`` from the factory propagate."""
    try:
        factory = _factories[name]
    except KeyError:
        raise KeyError(f"unknown source {name!r}; available: {', '.join(available())}") from None
    return factory(uri, watch=watch)


def available() -> list[str]:
    return sorted(_factories)


# --- built-in sources ----------------------------------------------------------------------
register("folder", FolderSource)
