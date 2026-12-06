"""ObjectsMode: the "how many objects were shot" analysis, run on demand.

Invariants: the analysis reads only the open session (store photos and telemetry logs),
never the folder, and writes nothing. It runs in a worker of the mode's ``QThreadPool`` on a
snapshot of the photos taken in the GUI thread; the result is shown only if no newer run
was started meanwhile. Any change of the session after a run marks the result outdated
(it stays visible until the next run). One photo per variant group (.jpg/.bin) is analysed.
The table has one row per object (counted ones first) with a button per photo of it; a click
shows that photo with the boxes of every picture found in it (red: this object). Telemetry is
summarised (nearest record of each type and its offset); the full records are in the photo
tab and in the CSV export, one row per sighting.
"""

from __future__ import annotations

import io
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
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from kubsat_viewer.core.i18n import tr
from kubsat_viewer.app.images import FULL, image_source
from kubsat_viewer.core.models import Photo
from kubsat_viewer.core.objects import Analysis, SceneObject, Sighting, analyse, export_csv
from kubsat_viewer.core.store import variant_key
from kubsat_viewer.core.telemetry import Timeline
from kubsat_viewer.modes.base import ModeContext

log = logging.getLogger(__name__)

ICON = 48
PREVIEW = 400
TABLE_COLUMNS = [
    "№",
    "Объект",
    "Снимков",
    "Снимки (щелчок - кадр с разметкой)",
    "Первый снимок",
    "ТМИ рядом",
]  # through tr() when shown
SHOTS_COLUMN = 3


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
        return tr("не декодируется: {exc}").format(exc=exc)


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
    @property
    def title(self) -> str:
        return tr("Анализ объектов")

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
        self.button = QPushButton(tr("Анализировать"))
        self.button.clicked.connect(self.start)
        self.export_button = QPushButton(tr("Экспорт CSV…"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_dialog)
        self.status = QLabel(
            tr("Нажмите «Анализировать»: найти картинки на снимках и сгруппировать")
        )
        self.status.setWordWrap(True)
        self.table = QTableWidget(0, len(TABLE_COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in TABLE_COLUMNS])
        self.table.setIconSize(QSize(ICON, ICON))
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(ICON + 6)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setDefaultSectionSize(ICON + 30)
        self.shot_buttons: list[QToolButton] = []
        self.preview = QLabel(tr("Выберите снимок объекта"))
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumWidth(320)

        top = QHBoxLayout()
        top.addWidget(self.button)
        top.addWidget(self.status, 1)
        top.addWidget(self.export_button)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.table)
        splitter.addWidget(self.preview)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([950, 350])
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
        self.status.setText(tr("Анализ: {done} из {total}…").format(done=0, total=len(photos)))
        self._pool.start(_Task(self._signals, self._run, photos))

    def wait(self) -> None:
        """Block until a running analysis is done (for tests and shutdown)."""
        self._pool.waitForDone()

    def _on_progress(self, run: int, done: int, total: int) -> None:
        if run == self._run:
            self.status.setText(tr("Анализ: {done} из {total}…").format(done=done, total=total))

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
        text = tr("Различных объектов: {n} (повторных снимков: {repeats}).").format(
            n=len(r.confident), repeats=r.repeats
        )
        text += " " + tr("Снимков: {n}, с найденными картинками: {found}.").format(
            n=len(r.frames), found=found
        )
        if dark:
            text += " " + tr("Ещё {n} - слишком тёмные, в счёт не идут.").format(n=dark)
        if self.outdated:
            text += " " + tr("Сессия изменилась - результат устарел, запустите анализ снова.")
        self.status.setText(text)

    # --- showing -------------------------------------------------------------------------

    def _fill(self, result: Analysis) -> None:
        self._timeline = Timeline(self._ctx.store.telemetry_logs())
        self.shot_buttons = []
        self.table.setRowCount(0)
        self.table.setRowCount(len(result.objects))
        for row, obj in enumerate(result.objects):
            when, tmi = self._describe(obj.sightings[0])
            best = max(obj.sightings, key=lambda s: s.contrast)
            preview = QTableWidgetItem("" if obj.confident else tr("тёмный, не засчитан"))
            preview.setIcon(QIcon(QPixmap.fromImage(_crop_image(best))))
            cells = {
                0: QTableWidgetItem(str(obj.number)),
                1: preview,
                2: QTableWidgetItem(str(len(obj.sightings))),
                4: QTableWidgetItem(when),
                5: QTableWidgetItem(tmi),
            }
            for col, cell in cells.items():
                if not obj.confident:
                    cell.setForeground(QColor("gray"))
                self.table.setItem(row, col, cell)
            self.table.setCellWidget(row, SHOTS_COLUMN, self._shots(obj))
        self.table.resizeColumnsToContents()

    def _shots(self, obj: SceneObject) -> QWidget:
        """A button per photo of the object: its picture and the file name."""
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(2, 2, 2, 2)
        for s in obj.sightings:
            button = QToolButton()
            button.setIcon(QIcon(QPixmap.fromImage(_crop_image(s))))
            button.setIconSize(QSize(ICON - 8, ICON - 8))
            button.setText(s.photo_id.rsplit("/", 1)[-1])
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, s=s: self.show_sighting(s))
            button.setProperty("sighting", s)
            self.shot_buttons.append(button)
            layout.addWidget(button)
        layout.addStretch(1)
        return box

    def _describe(self, s: Sighting) -> tuple[str, str]:
        """Time of the photo of a sighting and its nearest telemetry, as shown."""
        photo = self._photos.get(s.photo_id)
        when = self._timeline.photo_time(photo) if photo is not None else None
        if when is None:
            return "", tr("нет данных")
        time_text = when.time.astimezone().strftime("%d.%m %H:%M:%S")
        if when.approximate:
            time_text += " ≈"
        nearest = self._timeline.nearest(when.time)
        tmi = ", ".join(
            n.record.type + " " + tr("{s} с").format(s=f"{n.offset_s:+.0f}") for n in nearest
        )
        return time_text, tmi or tr("нет данных")

    def export_dialog(self) -> Path | None:
        if self.result is None:
            return None
        folder = self._ctx.settings.last_folder
        start = str(folder / "objects.csv") if folder else "objects.csv"
        name, _ = QFileDialog.getSaveFileName(
            self._widget, tr("Экспорт объектов"), start, "CSV (*.csv)"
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
                self._widget,
                tr("Экспорт объектов"),
                tr("Не удалось записать {path}:\n{exc}").format(path=path, exc=exc),
            )
            return None
        return path

    def show_sighting(self, sighting: Sighting) -> None:
        """Show the photo of ``sighting`` with every picture found in it marked."""
        self._shown = sighting
        for button in self.shot_buttons:
            button.setChecked(button.property("sighting") is sighting)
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
