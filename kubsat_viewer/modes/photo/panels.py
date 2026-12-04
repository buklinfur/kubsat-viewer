"""Metadata panel and summary panel of the photo mode.

Invariants: both panels are pure renderings of what they are given; they keep no session
state and can be refreshed at any time.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Mapping

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kubsat_viewer.core.analysis import Summary, TransferTotals, received_bytes, transfer_rate
from kubsat_viewer.core.models import Photo, Position
from kubsat_viewer.modes.photo.model import status_text

log = logging.getLogger(__name__)


def _fmt(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, tuple):
        return ", ".join(_fmt(v) for v in value)
    return str(value)


def format_position(pos: Position) -> str:
    return f"{pos.lat:.4f}, {pos.lon:.4f}"


def format_bytes(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def format_duration(seconds: float) -> str:
    total = round(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} ч {minutes} мин {secs} с"
    return f"{minutes} мин {secs} с" if minutes else f"{secs} с"


def format_transfer_totals(t: TransferTotals) -> str:
    """One line for the presentation: how fast and how lossy the radio link was."""
    if t.photos == 0:
        text = "Передача: нет данных о времени"
    else:
        rate = f"{t.rate:.0f} Б/с" if t.rate is not None else "скорость —"
        text = (
            f"Передача: {t.photos} сн. · {format_bytes(t.bytes)} байт за "
            f"{format_duration(t.seconds)} · {rate}"
        )
    if t.retry_ratio is not None:
        text += f" · повторов {t.retry_ratio:.0%}"
    return text


def reveal_in_file_manager(photo: Photo) -> None:
    """Open the system file manager at the photo (selected where the OS supports it)."""
    path = photo.path.resolve()
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class MetaPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._photo: Photo | None = None
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Поле", "Значение"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setWordWrap(True)
        self.reveal_button = QPushButton("Показать в проводнике")
        self.reveal_button.clicked.connect(self._reveal)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tree)
        layout.addWidget(self.reveal_button)
        self.show_photo(None)

    @property
    def photo(self) -> Photo | None:
        return self._photo

    def show_photo(self, photo: Photo | None) -> None:
        self._photo = photo
        self.tree.clear()
        self.reveal_button.setEnabled(photo is not None)
        if photo is None:
            return
        meta = photo.meta
        self._section(
            "Снимок",
            {
                "Файл": photo.id,
                "Время": meta.taken_at.isoformat() if meta.taken_at else None,
                "Цель": meta.target,
                "Статус": status_text(photo),
                "Версия контракта": meta.contract,
            },
        )
        pos = meta.position
        self._section(
            "Позиция",
            {"Широта": pos.lat, "Долгота": pos.lon, "Высота, м": pos.alt_m} if pos else {},
        )
        s = meta.sensors
        self._section(
            "Датчики",
            (
                {
                    "Вектор на Солнце": s.sun_vector,
                    "Маховик, об/мин": s.wheel_rpm,
                    "Ориентация №": s.orientation_no,
                }
                if s
                else {}
            ),
        )
        t = meta.transfer
        rate = transfer_rate(photo)
        self._section(
            "Передача",
            (
                {
                    "Ожидалось, байт": t.bytes_expected,
                    "Принято, байт": received_bytes(photo),
                    "Начало": t.started_at.isoformat() if t.started_at else None,
                    "Конец": t.finished_at.isoformat() if t.finished_at else None,
                    "Длительность": (
                        format_duration(t.duration_s) if t.duration_s is not None else None
                    ),
                    "Скорость, Б/с": f"{rate:.1f}" if rate is not None else None,
                    "Запросов кусков": t.chunks_sent,
                    "Из них повторов": t.chunks_retried,
                    "Доля повторов": (
                        f"{t.retry_ratio:.1%}" if t.retry_ratio is not None else None
                    ),
                }
                if t
                else {}
            ),
        )
        self._section("Дополнительно", meta.extra)
        warnings = self._section(
            "Предупреждения", {str(i + 1): w for i, w in enumerate(photo.warnings)}
        )
        if photo.warnings:
            warnings.setForeground(0, Qt.GlobalColor.darkYellow)
        self.tree.expandAll()

    def _section(self, title: str, rows: Mapping[str, object]) -> QTreeWidgetItem:
        top = QTreeWidgetItem(self.tree, [title, "" if rows else "нет данных"])
        for key, value in rows.items():
            child = QTreeWidgetItem(top, [key, _fmt(value)])
            child.setToolTip(1, _fmt(value))
        return top

    def rows(self) -> dict[str, dict[str, str]]:
        """Displayed content as ``{section: {field: value}}``; used by tests and copy-paste."""
        out: dict[str, dict[str, str]] = {}
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is None:
                continue
            children = (top.child(j) for j in range(top.childCount()))
            out[top.text(0)] = {c.text(0): c.text(1) for c in children if c is not None}
        return out

    def _reveal(self) -> None:
        if self._photo is not None:
            try:
                reveal_in_file_manager(self._photo)
            except OSError as exc:
                log.error("Cannot open file manager: %s", exc)


class SummaryPanel(QWidget):
    export_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.label = QLabel()
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.transfer_label = QLabel()
        self.transfer_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.export_button = QPushButton("Экспорт CSV…")
        self.export_button.clicked.connect(self.export_requested)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Цель", "Снимков", "Полных", "Координаты"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setMaximumHeight(160)
        top = QHBoxLayout()
        top.addWidget(self.label, 1)
        top.addWidget(self.export_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        layout.addWidget(self.transfer_label)
        layout.addWidget(self.table)

    def show_summary(self, s: Summary) -> None:
        self.label.setText(
            f"Снимков: {s.total} · полных: {s.complete} · частичных: {s.partial} · "
            f"с координатами: {s.with_position} · без ТМИ: {s.without_telemetry} · "
            f"объектов: {s.targets}"
            + (f" · без цели: {s.without_target}" if s.without_target else "")
        )
        self.transfer_label.setText(format_transfer_totals(s.transfer))
        self.export_button.setEnabled(s.total > 0)
        self.table.setRowCount(len(s.by_target))
        for row, t in enumerate(s.by_target):
            coords = "; ".join(format_position(p) for p in t.positions) or "—"
            for col, text in enumerate([t.target, str(t.photos), str(t.complete), coords]):
                item = QTableWidgetItem(text)
                if col == 3:
                    item.setToolTip(coords.replace("; ", "\n"))
                self.table.setItem(row, col, item)
