"""Photo timeline: one mark per photo at the time it was taken, over the telemetry coverage.

Invariants: the strip shows exactly the marks and coverage last given to ``set_marks``; a click
on a mark emits its photo id and nothing else changes the selection. Only the time axis
zooms and pans; the view refits to all marks until the user zooms, and on a double click.
A mark from the file time (end of reception, not the shot) is hollow.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QWidget

from kubsat_viewer.app.theme import ThemedPlot
from kubsat_viewer.core.i18n import tr
from kubsat_viewer.core.models import Photo

COMPLETE, PARTIAL, EMPTY = "complete", "partial", "empty"
COLORS = {COMPLETE: (70, 170, 90), PARTIAL: (230, 140, 40), EMPTY: (200, 70, 60)}
SELECTED = (60, 140, 230)
MIN_SPAN_S = 60.0


@dataclass(frozen=True)
class Mark:
    time: float  # POSIX seconds
    photo_id: str
    name: str
    status: str  # COMPLETE, PARTIAL or EMPTY
    approximate: bool


class PhotoTimeline(ThemedPlot):
    photo_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, axisItems={"bottom": pg.DateAxisItem()})
        self.setFixedHeight(96)
        self.hideAxis("left")
        self.showGrid(x=True, y=False, alpha=0.15)
        self.setMouseEnabled(x=True, y=False)
        self.setMenuEnabled(False)
        self.hideButtons()
        self.setYRange(-0.8, 1.6, padding=0)
        self.marks: list[Mark] = []
        self._zoomed = False
        self.coverage = pg.PlotDataItem(pen=pg.mkPen((128, 128, 128, 140), width=6))
        self.coverage.setToolTip(tr("ТМИ есть; разрывы - паузы (передача снимка)"))
        self.addItem(self.coverage)
        self.points = pg.ScatterPlotItem(
            size=11, hoverable=True, hoverSize=15, tip=self._tip, pxMode=True
        )
        self.points.sigClicked.connect(self._on_clicked)
        self.addItem(self.points)
        self.cursor = pg.InfiniteLine(angle=90, pen=pg.mkPen(SELECTED, width=2))
        self.cursor.setVisible(False)
        self.addItem(self.cursor)
        self.getViewBox().sigRangeChangedManually.connect(self._on_manual_zoom)

    def set_marks(
        self, marks: list[Mark], coverage: list[tuple[float, float]], selected: str | None
    ) -> None:
        self.marks = marks
        self.points.setData(
            [
                {
                    "pos": (m.time, 1.0),
                    "data": m.photo_id,
                    "brush": (
                        pg.mkBrush(0, 0, 0, 0) if m.approximate else pg.mkBrush(*COLORS[m.status])
                    ),
                    "pen": pg.mkPen(COLORS[m.status], width=2),
                    "symbol": "o",
                }
                for m in marks
            ]
        )
        xs = np.array([t for run in coverage for t in run], dtype=float)
        self.coverage.setData(xs, np.zeros_like(xs), connect="pairs")
        self.select(selected)
        if not self._zoomed:
            self.fit()

    def select(self, photo_id: str | None) -> None:
        mark = next((m for m in self.marks if m.photo_id == photo_id), None)
        self.cursor.setVisible(mark is not None)
        if mark is not None:
            self.cursor.setValue(mark.time)

    def fit(self) -> None:
        times = [m.time for m in self.marks] or self.coverage.getData()[0]
        if times is None or len(times) == 0:
            return
        lo, hi = float(min(times)), float(max(times))
        pad = max((hi - lo) * 0.05, MIN_SPAN_S / 2)
        self.setXRange(lo - pad, hi + pad, padding=0)
        self._zoomed = False

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.fit()
        event.accept()

    def _on_manual_zoom(self, *_args: object) -> None:
        self._zoomed = True

    def _on_clicked(self, _item: object, points: list[pg.SpotItem], *_args: object) -> None:
        if len(points):
            self.photo_clicked.emit(str(points[0].data()))

    def _tip(self, x: float, y: float, data: object) -> str:
        mark = next((m for m in self.marks if m.photo_id == data), None)
        if mark is None:
            return ""
        when = datetime.fromtimestamp(mark.time).strftime("%H:%M:%S")
        return f"{mark.name}  {'≈ ' if mark.approximate else ''}{when}"


def status_of(photo: Photo) -> str:
    if photo.is_complete:
        return COMPLETE
    if not photo.received_bytes or photo.completeness == 0.0:
        return EMPTY
    return PARTIAL
