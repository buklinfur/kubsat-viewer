from __future__ import annotations

import gc
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtGui import QGuiApplication, QPalette
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.theme import is_dark
from kubsat_viewer.core import i18n
from kubsat_viewer.ui.main_window import MainWindow, rebuild
from tests.gui.test_main_window import load


def menu_titles(window: MainWindow) -> list[str]:
    return [a.text() for a in window.menuBar().actions()]


def test_view_menu_sits_between_file_and_help(window: MainWindow) -> None:
    assert menu_titles(window) == ["&Файл", "&Вид", "&Справка"]
    assert window.theme_actions["system"].isChecked()
    assert window.language_actions["ru"].isChecked()


def test_theme_applies_at_once_and_is_saved(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    mode = load(qtbot, window, sample_session)
    window.show()
    window.theme_actions["dark"].trigger()
    assert window.settings.theme == "dark" and is_dark()
    base = QGuiApplication.palette().color(QPalette.ColorRole.Base)
    assert pg.getConfigOption("background") == base
    qtbot.waitUntil(lambda: mode.photo_timeline.backgroundBrush().color() == base)
    window.theme_actions["light"].trigger()
    assert window.settings.theme == "light" and not is_dark()
    qtbot.waitUntil(lambda: mode.photo_timeline.backgroundBrush().color().lightness() > 200)


def test_language_rebuilds_the_window_with_the_same_session(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    load(qtbot, window, sample_session)
    window.tabs.setCurrentIndex(1)
    with qtbot.waitSignal(window.rebuild_requested):
        window.language_actions["en"].trigger()
    assert window.settings.language == "en"
    new = rebuild(window)
    qtbot.addWidget(new)
    try:
        assert i18n.language() == "en" and new.language_actions["en"].isChecked()
        assert menu_titles(new) == ["&File", "&View", "&Help"]
        assert new.tabs.tabText(0) == "Photos" and new.tabs.currentIndex() == 1
        assert new.runner.uri == str(sample_session)
        qtbot.waitUntil(lambda: len(new.store.photos()) == 15)
        assert not window.isVisible()
    finally:
        i18n.set_language("ru")
        new.close()
        gc.collect()
