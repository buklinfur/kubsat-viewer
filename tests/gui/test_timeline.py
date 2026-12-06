from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from pytestqt.qtbot import QtBot

from kubsat_viewer.modes.photo.timeline import COMPLETE, EMPTY, PARTIAL, status_of
from kubsat_viewer.ui.main_window import MainWindow
from tests.factories import photo
from tests.gui.test_main_window import load


def test_timeline_has_a_mark_per_listed_photo_and_follows_selection(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    mode = load(qtbot, window, sample_session)
    window.show()
    strip = mode.photo_timeline
    qtbot.waitUntil(lambda: len(strip.marks) == mode.proxy.rowCount() == 14)
    assert strip.coverage.getData()[0] is not None  # the sample has telemetry
    assert not strip.cursor.isVisible()
    mark = strip.marks[3]
    assert mode.select(mark.photo_id)
    assert strip.cursor.isVisible() and strip.cursor.value() == mark.time


def test_click_on_a_mark_selects_its_photo(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    mode = load(qtbot, window, sample_session)
    window.show()
    strip = mode.photo_timeline
    qtbot.waitUntil(lambda: len(strip.marks) == 14)
    qtbot.waitExposed(strip)
    mark = strip.marks[5]
    scene = strip.getViewBox().mapViewToScene(QPointF(mark.time, 1.0))
    pos = strip.mapFromScene(scene)
    qtbot.mouseClick(strip.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: mode.current_photo is not None)
    assert mode.current_photo is not None and mode.current_photo.id == mark.photo_id


def test_status_of_a_mark() -> None:
    assert status_of(photo()) == COMPLETE
    partial = photo(complete=False, chunk_map=((0, 100),))
    assert status_of(partial) == PARTIAL
    assert status_of(replace(partial, completeness=0.0)) == EMPTY
    assert status_of(photo(complete=False)) == EMPTY  # nothing received
