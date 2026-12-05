from __future__ import annotations

import gc
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.settings import Settings
from kubsat_viewer.ui.main_window import MainWindow
from tools.make_sample_session import make_session


@pytest.fixture(scope="session")
def sample_session(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("session") / "demo"
    make_session(root)
    return root


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def window(qtbot: QtBot, settings: Settings) -> Iterator[MainWindow]:
    win = MainWindow(settings)
    qtbot.addWidget(win)
    yield win
    win.close()
    win.deleteLater()
    del win
    gc.collect()  # here, not later in some test's source thread: Qt objects die in the GUI thread
