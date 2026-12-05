"""The application icon ships with the package and has a hand-drawn image for every size."""

from __future__ import annotations

from PIL import Image
from PySide6.QtCore import QSize
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.icon import RESOURCES, SIZES, app_icon


def test_icon_has_every_size(qtbot: QtBot) -> None:
    icon = app_icon()
    assert not icon.isNull()
    available = {(s.width(), s.height()) for s in icon.availableSizes()}
    assert {(s, s) for s in SIZES} <= available
    assert icon.actualSize(QSize(16, 16)) == QSize(16, 16)


def test_ico_holds_windows_sizes() -> None:
    with Image.open(RESOURCES / "icon.ico") as ico:
        assert {16, 24, 32, 48, 256} <= {w for w, _ in ico.info["sizes"]}
