"""PhotoMode: assembles the photo list, viewer, metadata and summary panels.

Invariants: the selected photo is tracked by id only and always re-read from the store;
the summary, the list of formats and the telemetry timeline are recomputed from the store
(debounced) after every change; the photo timeline shows the photos of the list (the
format filter applies) and follows the selection. Switching the format keeps the selected
photo, showing its file in the new format when there is one. An update of the selected
photo (a frame still being received) refreshes its panels and image in place: the old
image stays until the new one is decoded, zoom and selection are kept. The chosen
upscaling applies to whatever image is shown and is recomputed only when the image, the
factor or the method changes.
"""

from __future__ import annotations

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QModelIndex, QSize, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from kubsat_viewer.app.export import export_summary_dialog
from kubsat_viewer.app.images import FULL, THUMB_SIZE, from_qimage, to_qimage
from kubsat_viewer.core.analysis import summarize
from kubsat_viewer.core.i18n import tr
from kubsat_viewer.core.models import DataKind, Photo, TelemetryLog
from kubsat_viewer.core.telemetry import Timeline
from kubsat_viewer.modes.base import ModeContext
from kubsat_viewer.modes.photo.chunkbar import ChunkMapBar
from kubsat_viewer.core.store import suffix_of, variant_key
from kubsat_viewer.modes.photo.model import FormatFilterProxy, IdRole, PhotoListModel
from kubsat_viewer.modes.photo.panels import MetaPanel, SummaryPanel
from kubsat_viewer.modes.photo.timeline import Mark, PhotoTimeline, status_of
from kubsat_viewer.modes.photo.upscale import FACTORS, METHODS, upscale
from kubsat_viewer.modes.photo.viewer import ImageView


class PhotoMode:
    @property
    def title(self) -> str:
        return tr("Фото")

    def __init__(self, context: ModeContext) -> None:
        self._ctx = context
        self._current_id: str | None = None
        self.timeline = Timeline(())
        self._logs: list[TelemetryLog] = []  # what the timeline was built from
        self._original: QImage | None = None  # the decoded image shown, before upscaling
        self._upscaled: tuple[tuple[int, int, str], QImage] | None = None
        self.model = PhotoListModel(context.store, context.bridge, context.images)
        self.proxy = FormatFilterProxy()
        self.proxy.setSourceModel(self.model)

        self.format_combo = QComboBox()
        self.format_combo.setToolTip(tr("Один снимок в нескольких файлах: какой показывать"))
        self.format_combo.currentTextChanged.connect(self._on_format_chosen)
        self.format_label = QLabel(tr("Формат:"))

        self.list_view = QListView()
        self.list_view.setModel(self.proxy)
        self.list_view.setIconSize(QSize(THUMB_SIZE, THUMB_SIZE * 3 // 4))
        self.list_view.setUniformItemSizes(True)
        self.list_view.setSpacing(2)
        self.list_view.selectionModel().selectionChanged.connect(self._on_selection)
        self.follow_new = QCheckBox(tr("Следовать за новым снимком"))
        self.follow_new.setToolTip(tr("Выбирать каждый снимок, который появился в сессии"))

        self.viewer = ImageView()
        fit_button = QPushButton(tr("Вписать"))
        fit_button.clicked.connect(self.viewer.fit)
        one_button = QPushButton("1:1")
        one_button.clicked.connect(self.viewer.actual_size)
        self.factor_combo = QComboBox()
        self.factor_combo.addItem(tr("нет"), 1)
        for factor in FACTORS:
            self.factor_combo.addItem(f"×{factor}", factor)
        self.factor_combo.setToolTip(tr("Увеличить снимок алгоритмом; смотреть лучше в 1:1"))
        self.method_combo = QComboBox()
        for method in METHODS:
            self.method_combo.addItem(tr(method), method)
        self.method_combo.setCurrentIndex(self.method_combo.findData("Lanczos"))
        self.method_combo.setEnabled(False)
        self.factor_combo.currentIndexChanged.connect(self._on_upscale_changed)
        self.method_combo.currentIndexChanged.connect(self._on_upscale_changed)
        self.meta_panel = MetaPanel()
        self.chunk_bar = ChunkMapBar()
        self.summary_panel = SummaryPanel()
        self.photo_timeline = PhotoTimeline()
        self.photo_timeline.photo_clicked.connect(self.select)
        self.untimed_label = QLabel()
        self.summary_panel.export_requested.connect(self._export)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.format_label)
        filter_row.addWidget(self.format_combo, 1)
        left_layout.addLayout(filter_row)
        left_layout.addWidget(self.list_view)
        left_layout.addWidget(self.follow_new)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        buttons = QHBoxLayout()
        buttons.addWidget(QLabel(tr("Увеличение:")))
        buttons.addWidget(self.factor_combo)
        buttons.addWidget(self.method_combo)
        buttons.addStretch(1)
        buttons.addWidget(fit_button)
        buttons.addWidget(one_button)
        center_layout.addWidget(self.viewer, 1)
        center_layout.addWidget(self.chunk_bar)
        center_layout.addLayout(buttons)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(center)
        splitter.addWidget(self.meta_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([260, 600, 440])  # telemetry needs room for its values

        self._widget = QWidget()
        layout = QVBoxLayout(self._widget)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.photo_timeline)
        layout.addWidget(self.untimed_label)
        layout.addWidget(self.summary_panel)

        # Many events arrive in bursts during a scan; recompute once per burst.
        self._refresh_timer = QTimer(self._widget)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(50)
        self._refresh_timer.timeout.connect(self.refresh_summary)

        bridge = context.bridge
        bridge.item_added.connect(self._on_item_added)
        bridge.item_updated.connect(self._on_item_changed)
        bridge.item_removed.connect(self._on_item_removed)
        bridge.cleared.connect(lambda: self._on_item_gone(None))
        context.images.ready.connect(self._on_image_ready)
        context.images.failed.connect(self._on_image_failed)
        self.refresh_summary()
        self._show_current()

    @property
    def widget(self) -> QWidget:
        return self._widget

    @property
    def current_photo(self) -> Photo | None:
        if self._current_id is None:
            return None
        photo = self._ctx.store.get(DataKind.PHOTO, self._current_id)
        return photo if isinstance(photo, Photo) else None

    def select(self, item_id: str) -> bool:
        """Select a photo by id in the list; returns False if it is not visible."""
        row = self.model.row_of(item_id)
        if row < 0:
            return False
        index = self.proxy.mapFromSource(self.model.index(row))
        if not index.isValid():
            return False
        # Also re-selects the current row: a filter change may have deselected it.
        flags = QItemSelectionModel.SelectionFlag.ClearAndSelect
        self.list_view.selectionModel().setCurrentIndex(index, flags)
        return True

    def refresh_summary(self) -> None:
        photos = self._ctx.store.photos()
        self.summary_panel.show_summary(summarize(photos))
        logs = self._ctx.store.telemetry_logs()
        if len(logs) != len(self._logs) or any(a is not b for a, b in zip(logs, self._logs)):
            self._logs = logs
            self.timeline = Timeline(logs)
            self.model.set_timeline(self.timeline)
            self._show_panels()
        formats = sorted({suffix_of(p.id) for p in photos})
        current = [self.format_combo.itemText(i) for i in range(self.format_combo.count())]
        if formats != current:
            chosen = self.proxy.format
            self.format_combo.blockSignals(True)
            self.format_combo.clear()
            self.format_combo.addItems(formats)
            if chosen in formats:
                self.format_combo.setCurrentText(chosen)
            elif ".jpg" in formats:
                self.format_combo.setCurrentText(".jpg")
            self.format_combo.blockSignals(False)
        multiple = len(formats) > 1
        self.format_combo.setVisible(multiple)
        self.format_label.setVisible(multiple)
        self._filter(self.format_combo.currentText(), self._current_id)
        self._refresh_timeline()

    def _refresh_timeline(self) -> None:
        marks: list[Mark] = []
        untimed = 0
        for photo in self._ctx.store.photos():
            if not self.proxy.shows(photo.id):
                continue
            when = self.timeline.photo_time(photo)
            if when is None:
                untimed += 1
                continue
            stamp = when.time.timestamp()
            marks.append(Mark(stamp, photo.id, photo.path.name, status_of(photo), when.approximate))
        self.photo_timeline.set_marks(marks, self.timeline.coverage(), self._current_id)
        self.untimed_label.setText(tr("Без времени: {n}").format(n=untimed) if untimed else "")
        self.untimed_label.setVisible(untimed > 0)

    # --- reactions -----------------------------------------------------------------------

    def _on_format_chosen(self, fmt: str) -> None:
        current = self._current_id
        if current is not None:
            key = variant_key(current)
            same = [p.id for p in self._ctx.store.photos() if variant_key(p.id) == key]
            current = next((i for i in same if suffix_of(i) == fmt), current)
        self._filter(fmt, current)
        self._refresh_timeline()

    def _filter(self, fmt: str, keep: str | None) -> None:
        """Apply the format filter, then select ``keep`` again: a filter change drops the
        selection even of rows that stay visible."""
        fmt_or_all = fmt if self.format_combo.count() > 1 else None
        self.proxy.update([p.id for p in self._ctx.store.photos()], fmt_or_all)
        if keep is not None and not self.select(keep) and self._current_id is not None:
            self._current_id = None
            self._show_current()

    def _on_selection(self, _selected: QItemSelection, _deselected: QItemSelection) -> None:
        # The resulting selection, not the delta: a filter change re-maps the selection with
        # a signal whose "selected" part is empty although the row stays selected.
        indexes = self.list_view.selectionModel().selectedIndexes()
        index: QModelIndex | None = indexes[0] if indexes else None
        new_id = index.data(IdRole) if index is not None else None
        if new_id != self._current_id:
            self._current_id = new_id if isinstance(new_id, str) else None
            self._show_current()

    def _show_current(self, *, keep_image: bool = False) -> None:
        """Show the selected photo; ``keep_image`` leaves the current image until a new one."""
        photo = self.current_photo
        self._show_panels()
        self.chunk_bar.show_photo(photo)
        self.photo_timeline.select(self._current_id)
        if photo is None:
            self._original = None
            self.viewer.show_message(
                tr("Выберите снимок")
                if self._ctx.store.count(DataKind.PHOTO)
                else tr("Откройте папку сессии")
            )
            return
        image = self._ctx.images.request(photo, FULL)
        failure = self._ctx.images.failure(photo.id, FULL)
        if image is not None:
            self._set_image(image)
        elif failure is not None:
            self._show_failure(photo, failure)
        elif not (keep_image and self.viewer.has_image):
            self._original = None
            self.viewer.show_message(tr("Загрузка…"))

    def _set_image(self, image: QImage) -> None:
        self._original = image
        factor = int(self.factor_combo.currentData())
        method = str(self.method_combo.currentData())
        self.viewer.set_smooth(factor == 1)
        if factor == 1:
            self.viewer.set_image(image)
            return
        key = (image.cacheKey(), factor, method)
        if self._upscaled is None or self._upscaled[0] != key:
            self._upscaled = key, to_qimage(upscale(from_qimage(image), factor, method))
        self.viewer.set_image(self._upscaled[1])

    def _on_upscale_changed(self) -> None:
        self.method_combo.setEnabled(self.factor_combo.currentData() != 1)
        if self._original is not None:
            self._set_image(self._original)

    def _show_panels(self) -> None:
        self.meta_panel.show_photo(self.current_photo, self.timeline)

    def _show_failure(self, photo: Photo, message: str) -> None:
        self._original = None
        if photo.is_complete:
            self.viewer.show_message(tr("Не удалось показать снимок:\n{msg}").format(msg=message))
        else:
            # A cut or just started frame (header only, or nothing) has no picture yet.
            self.viewer.show_message(
                tr("Принято {n} байт начала кадра,\nданных изображения в нём пока нет").format(
                    n=photo.received_bytes
                )
            )

    def _on_item_added(self, item: object) -> None:
        self._refresh_timer.start()
        if isinstance(item, Photo) and self.follow_new.isChecked():
            self.select(item.id)

    def _on_item_changed(self, item: object) -> None:
        self._refresh_timer.start()
        if isinstance(item, Photo) and item.id == self._current_id:
            self._show_current(keep_image=True)

    def _on_item_removed(self, kind: DataKind, item_id: str) -> None:
        if kind is DataKind.PHOTO:
            self._on_item_gone(item_id)
        else:
            self._refresh_timer.start()

    def _on_item_gone(self, item_id: str | None) -> None:
        self._refresh_timer.start()
        if item_id is None or item_id == self._current_id:
            self._current_id = None
            self._show_current()

    def _on_image_ready(self, item_id: str, size: int, image: QImage) -> None:
        if size == FULL and item_id == self._current_id:
            self._set_image(image)

    def _on_image_failed(self, item_id: str, size: int, message: str) -> None:
        photo = self.current_photo
        if size == FULL and photo is not None and item_id == photo.id:
            self._show_failure(photo, message)

    def _export(self) -> None:
        export_summary_dialog(self._widget, self._ctx.store, self._ctx.settings)
