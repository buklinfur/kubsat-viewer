"""ObjectsMode: the "how many objects were shot" analysis, run on demand.

Invariants: the analysis reads only the open session (store photos and telemetry logs),
never the folder, and writes nothing. It runs in a worker of the mode's ``QThreadPool`` on a
snapshot of the photos taken in the GUI thread; the result is shown only if no newer run
was started meanwhile. Any change of the session after a run marks the result outdated
(it stays visible until the next run). One photo per variant group (.jpg/.bin) is analysed.
The table has one row per object (counted ones first); selecting a row lists its sightings
with the nearest telemetry below, and a click on a sighting shows its photo with the boxes of
every picture found in it. The CSV export writes one row per sighting.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kubsat_viewer.app.images import FULL, image_source
from kubsat_viewer.core.models import Photo
from kubsat_viewer.core.objects import Analysis, SceneObject, Sighting, analyse, export_csv
from kubsat_viewer.core.store import variant_key
from kubsat_viewer.core.telemetry import Timeline
from kubsat_viewer.modes.base import ModeContext

log = logging.getLogger(__name__)

SightingRole = Qt.ItemDataRole.UserRole + 1
ICON = 48
PREVIEW = 480
PHOTOS_WIDTH = 220
TABLE_COLUMNS = ["№", "Объект", "Снимков", "Снимки", "Первый снимок", "Место в кадре", "ТМИ рядом"]


def representatives(photos: list[Photo]) -> list[Photo]:
    """One photo per variant group: the most complete, the first on a tie."""
    best: dict[str, Photo] = {}
    for photo in photos:
        key = variant_key(photo.id)
        held = best.get(key)
        if held is None or (photo.completeness or 0.0) > (held.completeness or 0.0):
            best[key] = photo
    return list(best.values())


def _open(photo: Photo) -> Image.Image | str:
    try:
        source = image_source(photo)
        image = Image.open(io.BytesIO(source) if isinstance(source, bytes) else source)
        image.load()
        return image
    except Exception as exc:  # Pillow raises many types for broken data
        return f"не декодируется: {exc}"


class _Signals(QObject):
    progress = Signal(int, int, int)  # run, done, total
    finished = Signal(int, object)  # run, Analysis


class _Task(QRunnable):
    def __init__(self, signals: _Signals, run: int, photos: list[Photo]) -> None:
        super().__init__()
        self._signals, self._run, self._photos = signals, run, photos

    def run(self) -> None:
        try:
            images = [(p.id, _open(p)) for p in self._photos]
            result = analyse(images, lambda d, t: self._signals.progress.emit(self._run, d, t))
        except Exception:
            log.exception("Object analysis failed")
            result = Analysis((), ())
        self._signals.finished.emit(self._run, result)


def _crop_image(s: Sighting) -> QImage:
    w, h = s.crop_size
    return QImage(s.crop, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class ObjectsMode:
    title = "Анализ объектов"

    def __init__(self, context: ModeContext) -> None:
        self._ctx = context
        self.result: Analysis | None = None
        self.outdated = False
        self._run = 0
        self._photos: dict[str, Photo] = {}
        self._shown: Sighting | None = None
        self._timeline = Timeline(())
        self._widget = QWidget()
        # Parented to the widget: the pool waits for a running analysis when the tab dies.
        self._pool = QThreadPool(self._widget)
        self._pool.setMaxThreadCount(1)
        self._signals = _Signals(self._widget)
        self._signals.progress.connect(self._on_progress)
        self._signals.finished.connect(self._on_finished)
        self.button = QPushButton("Анализировать")
        self.button.clicked.connect(self.start)
        self.export_button = QPushButton("Экспорт CSV…")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_dialog)
        self.status = QLabel("Нажмите «Анализировать»: найти картинки на снимках и сгруппировать")
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(TABLE_COLUMNS))
        self.table.setHorizontalHeaderLabels(TABLE_COLUMNS)
        self.table.setIconSize(QSize(ICON, ICON))
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(ICON + 6)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.currentCellChanged.connect(lambda row, *_: self._show_object(row))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Снимок", "Время", "Место в кадре", "ТМИ"])
        self.tree.setIconSize(QSize(ICON, ICON))
        self.tree.setColumnWidth(0, 200)
        self.tree.currentItemChanged.connect(lambda item, _prev: self._select(item))
        self.preview = QLabel("Выберите снимок объекта")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumWidth(320)

        top = QHBoxLayout()
        top.addWidget(self.button)
        top.addWidget(self.status, 1)
        top.addWidget(self.export_button)
        left = QSplitter(Qt.Orientation.Vertical)
        left.addWidget(self.table)
        left.addWidget(self.tree)
        left.setSizes([400, 300])
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(self.preview)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([800, 500])
        layout = QVBoxLayout(self._widget)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)

        bridge = context.bridge
        for signal in (bridge.item_added, bridge.item_updated, bridge.item_removed):
            signal.connect(lambda *_: self._mark_outdated())
        bridge.cleared.connect(self._mark_outdated)
        context.images.ready.connect(self._on_image)

    @property
    def widget(self) -> QWidget:
        return self._widget

    # --- running -------------------------------------------------------------------------

    def start(self) -> None:
        photos = representatives(self._ctx.store.photos())
        self._run += 1
        self._photos = {p.id: p for p in photos}
        self.outdated = False
        self.button.setEnabled(False)
        self.status.setText(f"Анализ: 0 из {len(photos)}…")
        self._pool.start(_Task(self._signals, self._run, photos))

    def wait(self) -> None:
        """Block until a running analysis is done (for tests and shutdown)."""
        self._pool.waitForDone()

    def _on_progress(self, run: int, done: int, total: int) -> None:
        if run == self._run:
            self.status.setText(f"Анализ: {done} из {total}…")

    def _on_finished(self, run: int, result: Analysis) -> None:
        if run != self._run:
            return
        self.result = result
        self.button.setEnabled(True)
        self.export_button.setEnabled(bool(result.objects))
        self._fill(result)
        self._update_status()

    def _mark_outdated(self) -> None:
        if self.result is not None and not self.outdated:
            self.outdated = True
            self._update_status()

    def _update_status(self) -> None:
        r = self.result
        if r is None:
            return
        found = sum(f.regions > 0 for f in r.frames)
        dark = len(r.objects) - len(r.confident)
        text = (
            f"Различных объектов: {len(r.confident)} (повторных снимков: {r.repeats}). "
            f"Снимков: {len(r.frames)}, с найденными картинками: {found}."
        )
        if dark:
            text += f" Ещё {dark} — слишком тёмные, в счёт не идут."
        if self.outdated:
            text += " Сессия изменилась — результат устарел, запустите анализ снова."
        self.status.setText(text)

    # --- showing -------------------------------------------------------------------------

    def _fill(self, result: Analysis) -> None:
        self._timeline = Timeline(self._ctx.store.telemetry_logs())
        self.tree.clear()
        self.table.setRowCount(0)
        self.table.setRowCount(len(result.objects))
        for row, obj in enumerate(result.objects):
            first = self._describe(obj.sightings[0])
            best = max(obj.sightings, key=lambda s: s.contrast)
            preview = QTableWidgetItem("" if obj.confident else "тёмный, не засчитан")
            preview.setIcon(QIcon(QPixmap.fromImage(_crop_image(best))))
            cells = [
                QTableWidgetItem(str(obj.number)),
                preview,
                QTableWidgetItem(str(len(obj.sightings))),
                QTableWidgetItem(", ".join(obj.photo_ids)),
                QTableWidgetItem(first[0]),
                QTableWidgetItem(first[1]),
                QTableWidgetItem(first[2]),
            ]
            for col, cell in enumerate(cells):
                if not obj.confident:
                    cell.setForeground(QColor("gray"))
                self.table.setItem(row, col, cell)
        self.table.resizeColumnsToContents()
        # Long lists of file names would push the time and telemetry columns off screen.
        self.table.setColumnWidth(3, min(self.table.columnWidth(3), PHOTOS_WIDTH))
        if result.objects:
            self.table.selectRow(0)

    def _show_object(self, row: int) -> None:
        self.tree.clear()
        if self.result is None or not 0 <= row < len(self.result.objects):
            return
        obj: SceneObject = self.result.objects[row]
        for s in obj.sightings:
            self.tree.addTopLevelItem(self._sighting_item(s))
        first = self.tree.topLevelItem(0)
        if first is not None:
            self.tree.setCurrentItem(first)

    def _describe(self, s: Sighting) -> tuple[str, str, str]:
        """Time, place in the frame and nearest telemetry of a sighting, as shown."""
        photo = self._photos.get(s.photo_id)
        when = self._timeline.photo_time(photo) if photo is not None else None
        cx, cy = s.center
        time_text, tmi = "", "нет данных"
        if when is not None:
            time_text = when.time.astimezone().strftime("%d.%m %H:%M:%S")
            if when.approximate:
                time_text += " ≈"
            nearest = self._timeline.nearest(when.time)
            if nearest:
                tmi = ", ".join(f"{n.record.type} {n.offset_s:+.0f} с" for n in nearest)
        return time_text, f"x {cx:.0%}, y {cy:.0%}", tmi

    def _sighting_item(self, s: Sighting) -> QTreeWidgetItem:
        time_text, place, tmi = self._describe(s)
        item = QTreeWidgetItem([s.photo_id, time_text, place, tmi])
        item.setIcon(0, QIcon(QPixmap.fromImage(_crop_image(s))))
        item.setData(0, SightingRole, s)
        photo = self._photos.get(s.photo_id)
        when = self._timeline.photo_time(photo) if photo is not None else None
        for n in self._timeline.nearest(when.time) if when is not None else []:
            data = json.dumps(n.record.data, default=dict, ensure_ascii=False)
            child = QTreeWidgetItem(["", n.record.type, f"{n.offset_s:+.0f} с", data])
            child.setToolTip(3, data)
            item.addChild(child)
        return item

    def export_dialog(self) -> Path | None:
        if self.result is None:
            return None
        folder = self._ctx.settings.last_folder
        start = str(folder / "objects.csv") if folder else "objects.csv"
        name, _ = QFileDialog.getSaveFileName(
            self._widget, "Экспорт объектов", start, "CSV (*.csv)"
        )
        return self.export_to(Path(name)) if name else None

    def export_to(self, path: Path) -> Path | None:
        if self.result is None:
            return None
        try:
            export_csv(self.result, self._timeline, self._photos, path)
        except OSError as exc:
            log.error("Objects CSV export to %s failed: %s", path, exc)
            QMessageBox.warning(
                self._widget, "Экспорт объектов", f"Не удалось записать {path}:\n{exc}"
            )
            return None
        return path

    def _select(self, item: QTreeWidgetItem | None) -> None:
        sighting = item.data(0, SightingRole) if item is not None else None
        if not isinstance(sighting, Sighting):
            return
        self._shown = sighting
        photo = self._photos.get(sighting.photo_id)
        if photo is None:
            return
        image = self._ctx.images.request(photo, FULL)
        if image is not None:
            self._show(image)

    def _on_image(self, item_id: str, size: int, image: QImage) -> None:
        if size == FULL and self._shown is not None and self._shown.photo_id == item_id:
            self._show(image)

    def _show(self, image: QImage) -> None:
        s = self._shown
        if s is None or self.result is None:
            return
        pixmap = QPixmap.fromImage(image).scaledToWidth(
            PREVIEW, Qt.TransformationMode.SmoothTransformation
        )
        scale = pixmap.width() / s.frame_size[0]
        painter = QPainter(pixmap)
        for obj in self.result.objects:
            for other in obj.sightings:
                if other.photo_id != s.photo_id:
                    continue
                x, y, w, h = (round(v * scale) for v in other.box)
                chosen = other is s
                painter.setPen(QPen(QColor("red" if chosen else "yellow"), 3 if chosen else 1))
                painter.drawRect(x, y, w, h)
        painter.end()
        self.preview.setPixmap(pixmap)
