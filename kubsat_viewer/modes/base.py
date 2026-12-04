"""The ViewMode port and what a mode receives when it is created.

Invariants: a mode owns its widget and nothing else of the session; everything it shows
comes from ``ModeContext.store`` and is refreshed by ``ModeContext.bridge`` signals.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from PySide6.QtWidgets import QWidget

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.app.images import ImageLoader
from kubsat_viewer.app.settings import Settings
from kubsat_viewer.core.store import SessionStore


@dataclass(frozen=True)
class ModeContext:
    store: SessionStore
    bridge: StoreBridge
    images: ImageLoader
    settings: Settings


class ViewMode(Protocol):
    @property
    def title(self) -> str:
        """Tab title shown to the user."""
        ...

    @property
    def widget(self) -> QWidget: ...
