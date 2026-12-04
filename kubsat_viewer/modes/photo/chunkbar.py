"""Transfer map ("карта докачки") of a partial frame: received and missing byte ranges.

Invariants: a pure rendering of one ``Photo``; hidden for complete frames. Losses at unknown
positions (``Photo.gaps``) are drawn as breaks with a caption, never as a solid bar. When the
expected size is unknown, the tail is drawn as "unknown", not as "missing".
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from kubsat_viewer.core.models import Photo

RECEIVED, MISSING, UNKNOWN = "received", "missing", "unknown"
_UNKNOWN_TAIL = 0.2  # share of the bar for a tail of unknown size


@dataclass(frozen=True)
class Segment:
    kind: str
    start: int
    end: int


def segments(chunk_map: tuple[tuple[int, int], ...], total: int | None) -> list[Segment]:
    """Received ranges plus what lies between and after them, in byte order."""
    out: list[Segment] = []
    pos = 0
    for start, end in chunk_map:
        if start > pos:
            out.append(Segment(MISSING, pos, start))
        out.append(Segment(RECEIVED, start, end))
        pos = end
    if total is None:
        out.append(Segment(UNKNOWN, pos, pos))
    elif total > pos:
        out.append(Segment(MISSING, pos, total))
    return out


def _bytes(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def expected_size(photo: Photo) -> int | None:
    transfer = photo.meta.transfer
    if transfer is not None and transfer.bytes_expected:
        return transfer.bytes_expected
    return None


def caption(photo: Photo) -> str:
    received = sum(end - start for start, end in photo.chunk_map)
    total = expected_size(photo)
    if photo.completeness is not None:
        text = f"Принято {photo.completeness:.0%}"
        text += f" · {_bytes(received)} из {_bytes(total)} байт" if total else ""
    else:
        text = f"Принято {_bytes(received)} байт · ожидаемый размер неизвестен"
    for gap in photo.gaps:
        text += f"\nПропуск после байта {_bytes(gap)}, позиция в кадре неизвестна"
    return text


class _Bar(QWidget):
    COLORS = {RECEIVED: QColor(70, 160, 90), MISSING: QColor(190, 70, 60)}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(14)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.parts: list[Segment] = []
        self.gaps: tuple[int, ...] = ()

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.parts:
            return
        painter = QPainter(self)
        width, height = float(self.width()), float(self.height())
        known_end = max(s.end for s in self.parts) or 1
        unknown = any(s.kind == UNKNOWN for s in self.parts)
        scale = width * (1 - _UNKNOWN_TAIL if unknown else 1.0) / known_end
        for s in self.parts:
            if s.kind == UNKNOWN:
                rect = QRectF(s.start * scale, 0, width - s.start * scale, height)
                painter.fillRect(rect, QColor(128, 128, 128))
                painter.fillRect(rect, Qt.BrushStyle.BDiagPattern)
            else:
                painter.fillRect(
                    QRectF(s.start * scale, 0, (s.end - s.start) * scale, height),
                    self.COLORS[s.kind],
                )
        pen = QPen(QColor(230, 40, 40))
        pen.setWidth(3)
        painter.setPen(pen)
        for gap in self.gaps:
            x = gap * scale
            painter.fillRect(QRectF(x - 3, 0, 6, height), self.palette().window())
            painter.drawLine(int(x - 3), 0, int(x + 3), int(height))
        painter.end()


class ChunkMapBar(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.bar = _Bar()
        self.label = QLabel()
        self.label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.bar)
        layout.addWidget(self.label)
        self.show_photo(None)

    def show_photo(self, photo: Photo | None) -> None:
        if photo is None or photo.is_complete:
            self.bar.parts, self.bar.gaps = [], ()
            self.label.clear()
            self.setVisible(False)
            return
        self.bar.parts = segments(photo.chunk_map, expected_size(photo))
        self.bar.gaps = photo.gaps
        self.label.setText(caption(photo))
        self.bar.update()
        self.setVisible(True)
