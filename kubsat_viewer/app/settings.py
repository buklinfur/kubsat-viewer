"""User settings persisted between runs via ``QSettings``.

Invariants: reading never fails - a missing, stale or wrong-typed value reads as ``None``.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

ORGANIZATION = "kubsat-viewer"
APPLICATION = "kubsat-viewer"


class Settings:
    def __init__(self, backend: QSettings | None = None) -> None:
        self._s = backend if backend is not None else QSettings(ORGANIZATION, APPLICATION)

    @property
    def last_folder(self) -> Path | None:
        value = self._s.value("session/last_folder")
        return Path(value) if isinstance(value, str) and value else None

    @last_folder.setter
    def last_folder(self, path: Path) -> None:
        self._s.setValue("session/last_folder", str(path))

    def _bytes(self, key: str) -> QByteArray | None:
        value = self._s.value(key)
        return value if isinstance(value, QByteArray) and not value.isEmpty() else None

    @property
    def window_geometry(self) -> QByteArray | None:
        return self._bytes("window/geometry")

    @window_geometry.setter
    def window_geometry(self, value: QByteArray) -> None:
        self._s.setValue("window/geometry", value)

    @property
    def window_state(self) -> QByteArray | None:
        return self._bytes("window/state")

    @window_state.setter
    def window_state(self, value: QByteArray) -> None:
        self._s.setValue("window/state", value)

    def sync(self) -> None:
        self._s.sync()
