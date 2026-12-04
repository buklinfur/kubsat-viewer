"""Registry of source types: name -> factory taking a URI.

Invariants: names are unique; built-in sources are registered at import time below, one
line each. Adding a source never requires changes outside its module and that line.
"""

from __future__ import annotations

from collections.abc import Callable

from kubsat_viewer.sources.base import Source
from kubsat_viewer.sources.folder import FolderSource

SourceFactory = Callable[[str], Source]

_factories: dict[str, SourceFactory] = {}


def register(name: str, factory: SourceFactory) -> None:
    if name in _factories:
        raise ValueError(f"source {name!r} is already registered")
    _factories[name] = factory


def create(name: str, uri: str) -> Source:
    """Instantiate a source. Raises ``KeyError`` for an unknown name and lets
    ``SourceOpenError`` from the factory propagate."""
    try:
        factory = _factories[name]
    except KeyError:
        raise KeyError(f"unknown source {name!r}; available: {', '.join(available())}") from None
    return factory(uri)


def available() -> list[str]:
    return sorted(_factories)


# --- built-in sources ----------------------------------------------------------------------
register("folder", FolderSource)
