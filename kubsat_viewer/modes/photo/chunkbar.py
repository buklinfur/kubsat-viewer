"""Transfer map ("карта докачки") of a partial frame: received and missing byte ranges.

Invariants: a pure rendering of one ``Photo``; hidden for complete frames. Holes at known
positions (between ``chunk_map`` ranges, the OFFSETS format) are red parts of the bar and
listed in the caption. Losses at unknown positions (a ``Photo.gaps`` offset inside a
received range, the raw UART format) are drawn as breaks with a caption, never as a solid
bar. When the expected size is unknown, the tail is drawn as "unknown", not as "missing".
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from kubsat_viewer.core.i18n import tr
from kubsat_viewer.core.models import Photo

RECEIVED, MISSING, UNKNOWN = "received", "missing", "unknown"
_UNKNOWN_TAIL = 0.2  # share of the bar for a tail of unknown size
_LISTED_HOLES = 3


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


def unknown_position_gaps(
    chunk_map: tuple[tuple[int, int], ...], gaps: tuple[int, ...]
) -> tuple[int, ...]:
    """Gaps that lie inside a received range: data lost there, but where it belongs is unknown.

    A gap at the end of a range starts a hole that ``chunk_map`` already shows in place.
    """
    return tuple(g for g in gaps if any(start <= g < end for start, end in chunk_map))


def holes(parts: list[Segment]) -> list[Segment]:
    """Missing parts followed by received data (the not-yet-received tail is not a hole)."""
    return [s for s, nxt in zip(parts, parts[1:]) if s.kind == MISSING and nxt.kind == RECEIVED]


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
    # A plain JPEG cut in its header has completeness 0 but no expected size (D-021).
    if photo.completeness is not None and (total is not None or photo.completeness > 0):
        text = tr("Принято {p}").format(p=f"{photo.completeness:.0%}")
        if total:
            text += " · " + tr("{a} из {b} байт").format(a=_bytes(received), b=_bytes(total))
    else:
        text = tr("Принято {n} байт · ожидаемый размер неизвестен").format(n=_bytes(received))
    inner = holes(segments(photo.chunk_map, total))
    if inner:
        listed = ", ".join(f"{_bytes(h.start)}-{_bytes(h.end)}" for h in inner[:_LISTED_HOLES])
        more = len(inner) - _LISTED_HOLES
        text += "\n" + tr("Нет байт: {list}").format(list=listed)
        text += tr(" и ещё {n}").format(n=more) if more > 0 else ""
    for gap in unknown_position_gaps(photo.chunk_map, photo.gaps):
        text += "\n" + tr("Пропуск после байта {n}, позиция в кадре неизвестна").format(
            n=_bytes(gap)
        )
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
        self.bar.gaps = unknown_position_gaps(photo.chunk_map, photo.gaps)
        self.label.setText(caption(photo))
        self.bar.update()
        self.setVisible(True)
