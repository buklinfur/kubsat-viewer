"""Object analysis tab: runs on the open session by button, marks itself outdated."""

from __future__ import annotations

from pathlib import Path

from pytestqt.qtbot import QtBot

from kubsat_viewer.core.events import ItemAdded
from kubsat_viewer.core.objects import Sighting
from kubsat_viewer.modes.objects import ObjectsMode
from kubsat_viewer.modes.objects.mode import SightingRole
from kubsat_viewer.ui.main_window import MainWindow
from tests.core.test_objects import board
from tests.factories import photo
from tests.gui.test_main_window import load


def objects_mode(window: MainWindow) -> ObjectsMode:
    mode = window.modes["objects"]
    assert isinstance(mode, ObjectsMode)
    return mode


def run(qtbot: QtBot, mode: ObjectsMode) -> None:
    mode.button.click()
    qtbot.waitUntil(lambda: mode.button.isEnabled(), timeout=10000)
    assert mode.result is not None


def test_board_photos_are_grouped_and_shown(
    qtbot: QtBot, window: MainWindow, tmp_path: Path
) -> None:
    board([1, 2, 3]).save(tmp_path / "photo_1.jpg", quality=95)
    board([2, 3, 4], x0=40).save(tmp_path / "photo_2.jpg", quality=95)
    board([2, 3, 4], x0=40).save(tmp_path / "photo_2.bin", format="JPEG", quality=95)
    load(qtbot, window, tmp_path)
    mode = objects_mode(window)
    run(qtbot, mode)
    assert mode.result is not None
    assert len(mode.result.frames) == 2  # .jpg and .bin of one shot are analysed once
    assert len(mode.result.confident) == 4
    assert mode.status.text().startswith("Различных объектов: 4 (повторных снимков: 2)")
    assert mode.table.rowCount() == 4
    item = mode.table.item(1, 2)
    assert item is not None and item.text() == "2"  # picture 2 is in both photos

    mode.table.selectRow(1)
    assert mode.tree.topLevelItemCount() == 2
    child = mode.tree.topLevelItem(0)
    assert child is not None and isinstance(child.data(0, SightingRole), Sighting)
    mode.tree.setCurrentItem(child)
    qtbot.waitUntil(lambda: not mode.preview.pixmap().isNull())

    out = mode.export_to(tmp_path / "objects.csv")
    assert out is not None
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0].startswith("object,counted,photo,time")
    assert len(lines) == 1 + 6  # one row per sighting


def test_change_of_the_session_marks_the_result_outdated(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    load(qtbot, window, sample_session)
    mode = objects_mode(window)
    run(qtbot, mode)
    assert not mode.outdated
    window.store.apply(ItemAdded(photo("new.jpg")))
    assert mode.outdated and "устарел" in mode.status.text()
    run(qtbot, mode)
    assert not mode.outdated
