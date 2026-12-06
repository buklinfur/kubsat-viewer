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


def test_view_choices_roundtrip_and_reject_unknown(tmp_path: Path) -> None:
    ini = str(tmp_path / "s.ini")
    first = Settings(QSettings(ini, QSettings.Format.IniFormat))
    assert (first.theme, first.language) == ("system", "ru")
    first.theme, first.language = "dark", "en"
    first.sync()
    second = Settings(QSettings(ini, QSettings.Format.IniFormat))
    assert (second.theme, second.language) == ("dark", "en")
    second.theme, second.language = "neon", "fr"
    assert (second.theme, second.language) == ("system", "ru")
