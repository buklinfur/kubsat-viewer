"""Registry of view modes: name -> factory taking a ``ModeContext``.

Invariants: names are unique; tabs appear in registration order; built-in modes are
registered at import time below, one line each.
"""

from __future__ import annotations

from collections.abc import Callable

from kubsat_viewer.modes.base import ModeContext, ViewMode
from kubsat_viewer.modes.objects import ObjectsMode
from kubsat_viewer.modes.photo import PhotoMode
from kubsat_viewer.modes.telemetry import TelemetryMode

ModeFactory = Callable[[ModeContext], ViewMode]

_factories: dict[str, ModeFactory] = {}


def register(name: str, factory: ModeFactory) -> None:
    if name in _factories:
        raise ValueError(f"mode {name!r} is already registered")
    _factories[name] = factory


def available() -> list[str]:
    return list(_factories)


def create_all(context: ModeContext) -> list[tuple[str, ViewMode]]:
    return [(name, factory(context)) for name, factory in _factories.items()]


# --- built-in modes ------------------------------------------------------------------------
register("photo", PhotoMode)
register("telemetry", TelemetryMode)
register("objects", ObjectsMode)
