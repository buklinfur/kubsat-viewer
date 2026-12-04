from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

from kubsat_viewer.app.settings import Settings


def test_defaults_are_none(settings: Settings) -> None:
    assert settings.last_folder is None
    assert settings.window_geometry is None
    assert settings.window_state is None


def test_roundtrip(tmp_path: Path) -> None:
    ini = str(tmp_path / "s.ini")
    first = Settings(QSettings(ini, QSettings.Format.IniFormat))
    first.last_folder = tmp_path / "session"
    first.window_geometry = QByteArray(b"\x01\x02")
    first.sync()
    second = Settings(QSettings(ini, QSettings.Format.IniFormat))
    assert second.last_folder == tmp_path / "session"
    assert second.window_geometry == QByteArray(b"\x01\x02")
