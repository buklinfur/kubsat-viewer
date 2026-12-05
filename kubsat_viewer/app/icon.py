"""Application icon: the PS-1 silhouette whose sphere is a frame growing tile by tile.

Invariants: every size is a hand-tuned raster from ``kubsat_viewer/resources`` (small sizes
use fewer tiles and thicker antennas), so Qt never downscales the 256 px image to 16 px.
A missing resource yields an empty icon, never an exception.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QIcon

RESOURCES = Path(__file__).resolve().parent.parent / "resources"
SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
# Groups the taskbar button under our icon instead of python.exe's when run from source.
WINDOWS_APP_ID = "kubsat.viewer"


def app_icon() -> QIcon:
    icon = QIcon()
    for size in SIZES:
        path = RESOURCES / f"icon-{size}.png"
        if path.is_file():
            icon.addFile(str(path))
    return icon


def set_windows_app_id() -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
