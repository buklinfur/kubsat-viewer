"""PhotoMode: assembles the photo list, viewer, metadata and summary panels.

Invariants: the selected photo is tracked by id only and always re-read from the store;
the summary is recomputed from the store (debounced) after every change. An update of the
selected photo (a frame still being received) refreshes its panels and image in place: the
old image stays until the new one is decoded, zoom and selection are kept.
"""

from __future__ import annotations

from PySide6.QtCore import QItemSelection, QModelIndex, QSize, Qt, QTimer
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
from kubsat_viewer.app.images import FULL, THUMB_SIZE
from kubsat_viewer.core.analysis import summarize
from kubsat_viewer.core.models import DataKind, Photo
from kubsat_viewer.modes.base import ModeContext
from kubsat_viewer.modes.photo.chunkbar import ChunkMapBar
from kubsat_viewer.modes.photo.model import IdRole, PhotoListModel, TargetFilterProxy
from kubsat_viewer.modes.photo.panels import MetaPanel, SummaryPanel
from kubsat_viewer.modes.photo.viewer import ImageView

ALL_TARGETS = "Все цели"


class PhotoMode:
    title = "Фото"

    def __init__(self, context: ModeContext) -> None:
        self._ctx = context
        self._current_id: str | None = None
        self.model = PhotoListModel(context.store, context.bridge, context.images)
        self.proxy = TargetFilterProxy()
        self.proxy.setSourceModel(self.model)

        self.target_combo = QComboBox()
        self.target_combo.addItem(ALL_TARGETS)
        self.target_combo.currentIndexChanged.connect(self._on_target_chosen)

        self.list_view = QListView()
        self.list_view.setModel(self.proxy)
        self.list_view.setIconSize(QSize(THUMB_SIZE, THUMB_SIZE * 3 // 4))
        self.list_view.setUniformItemSizes(True)
        self.list_view.setSpacing(2)
        self.list_view.selectionModel().selectionChanged.connect(self._on_selection)
        self.follow_new = QCheckBox("Следовать за новым снимком")
        self.follow_new.setToolTip("Выбирать каждый снимок, который появился в сессии")

        self.viewer = ImageView()
        fit_button = QPushButton("Вписать")
        fit_button.clicked.connect(self.viewer.fit)
        one_button = QPushButton("1:1")
        one_button.clicked.connect(self.viewer.actual_size)
        self.meta_panel = MetaPanel()
        self.chunk_bar = ChunkMapBar()
        self.summary_panel = SummaryPanel()
        self.summary_panel.export_requested.connect(self._export)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Цель:"))
        filter_row.addWidget(self.target_combo, 1)
        left_layout.addLayout(filter_row)
        left_layout.addWidget(self.list_view)
        left_layout.addWidget(self.follow_new)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        buttons = QHBoxLayout()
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
        splitter.setSizes([280, 640, 320])

        self._widget = QWidget()
        layout = QVBoxLayout(self._widget)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.summary_panel)

        # Many events arrive in bursts during a scan; recompute once per burst.
        self._refresh_timer = QTimer(self._widget)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(50)
        self._refresh_timer.timeout.connect(self.refresh_summary)

        bridge = context.bridge
        bridge.item_added.connect(self._on_item_added)
        bridge.item_updated.connect(self._on_item_changed)
        bridge.item_removed.connect(lambda _kind, item_id: self._on_item_gone(item_id))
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
        return self._ctx.store.get(DataKind.PHOTO, self._current_id)

    def select(self, item_id: str) -> bool:
        """Select a photo by id in the list; returns False if it is not visible."""
        row = self.model.row_of(item_id)
        if row < 0:
            return False
        index = self.proxy.mapFromSource(self.model.index(row))
        if not index.isValid():
            return False
        self.list_view.setCurrentIndex(index)
        return True

    def refresh_summary(self) -> None:
        photos = self._ctx.store.items(DataKind.PHOTO)
        self.summary_panel.show_summary(summarize(photos))
        targets = sorted({p.meta.target for p in photos if p.meta.target is not None})
        current = [self.target_combo.itemText(i) for i in range(1, self.target_combo.count())]
        if targets != current:
            chosen = self.proxy.target
            self.target_combo.blockSignals(True)
            self.target_combo.clear()
            self.target_combo.addItem(ALL_TARGETS)
            self.target_combo.addItems(targets)
            self.target_combo.setCurrentIndex(targets.index(chosen) + 1 if chosen in targets else 0)
            self.target_combo.blockSignals(False)
            self.proxy.set_target(chosen if chosen in targets else None)

    # --- reactions -----------------------------------------------------------------------

    def _on_target_chosen(self, index: int) -> None:
        self.proxy.set_target(None if index <= 0 else self.target_combo.itemText(index))

    def _on_selection(self, selected: QItemSelection, _deselected: QItemSelection) -> None:
        indexes = selected.indexes()
        index: QModelIndex | None = indexes[0] if indexes else None
        new_id = index.data(IdRole) if index is not None else None
        if new_id != self._current_id:
            self._current_id = new_id if isinstance(new_id, str) else None
            self._show_current()

    def _show_current(self, *, keep_image: bool = False) -> None:
        """Show the selected photo; ``keep_image`` leaves the current image until a new one."""
        photo = self.current_photo
        self.meta_panel.show_photo(photo)
        self.chunk_bar.show_photo(photo)
        if photo is None:
            self.viewer.show_message(
                "Выберите снимок"
                if self._ctx.store.count(DataKind.PHOTO)
                else "Откройте папку сессии"
            )
            return
        image = self._ctx.images.request(photo, FULL)
        failure = self._ctx.images.failure(photo.id, FULL)
        if image is not None:
            self.viewer.set_image(image)
        elif failure is not None:
            self._show_failure(photo, failure)
        elif not (keep_image and self.viewer.has_image):
            self.viewer.show_message("Загрузка…")

    def _show_failure(self, photo: Photo, message: str) -> None:
        if photo.is_complete:
            self.viewer.show_message(f"Не удалось показать снимок:\n{message}")
        else:
            # A frame that has just started arriving has too few bytes for any picture.
            shown = len(photo.jpeg) if photo.jpeg is not None else 0
            self.viewer.show_message(
                f"Принято {shown} байт начала кадра,\nизображение появится позже"
            )

    def _on_item_added(self, item: object) -> None:
        self._refresh_timer.start()
        if isinstance(item, Photo) and self.follow_new.isChecked():
            self.select(item.id)

    def _on_item_changed(self, item: object) -> None:
        self._refresh_timer.start()
        if isinstance(item, Photo) and item.id == self._current_id:
            self._show_current(keep_image=True)

    def _on_item_gone(self, item_id: str | None) -> None:
        self._refresh_timer.start()
        if item_id is None or item_id == self._current_id:
            self._current_id = None
            self._show_current()

    def _on_image_ready(self, item_id: str, size: int, image: QImage) -> None:
        if size == FULL and item_id == self._current_id:
            self.viewer.set_image(image)

    def _on_image_failed(self, item_id: str, size: int, message: str) -> None:
        photo = self.current_photo
        if size == FULL and photo is not None and item_id == photo.id:
            self._show_failure(photo, message)

    def _export(self) -> None:
        export_summary_dialog(self._widget, self._ctx.store, self._ctx.settings)
