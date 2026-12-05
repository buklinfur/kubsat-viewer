"""Qt list model of the session photos and the target filter.

Invariants: row order always equals ``store.items(DataKind.PHOTO)``; the model keeps only
the id order needed to map rows, everything else is read from the store on demand.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QColor, QImage

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.app.images import THUMB_SIZE, ImageLoader
from kubsat_viewer.core.models import DataKind, Photo
from kubsat_viewer.core.store import SessionStore

PhotoRole = Qt.ItemDataRole.UserRole + 1
IdRole = Qt.ItemDataRole.UserRole + 2

_Index = QModelIndex | QPersistentModelIndex


def size_text(n: int) -> str:
    return f"{n} Б" if n < 1024 else f"{n / 1024:.1f} КБ".replace(".", ",")


def status_text(photo: Photo) -> str:
    receiving = photo.meta.transfer is not None and photo.meta.transfer.in_progress
    if photo.is_complete:
        status = "полный"
    elif receiving:
        # The writer announced a start and no end yet (contract v2): still arriving.
        status = "приём…" + (f" {photo.completeness:.0%}" if photo.completeness is not None else "")
    elif photo.completeness == 0.0 and not photo.received_bytes:
        status = "пустой"
    elif photo.completeness == 0.0:
        status = f"без данных · {size_text(photo.received_bytes)}"
    elif photo.completeness is not None:
        status = f"частичный {photo.completeness:.0%}"
    else:
        status = f"частичный · {size_text(photo.received_bytes)}"
    if photo.warnings:
        status += f" · ⚠ {len(photo.warnings)}"
    return status


def _placeholder() -> QImage:
    image = QImage(THUMB_SIZE, THUMB_SIZE * 3 // 4, QImage.Format.Format_RGB888)
    image.fill(QColor(60, 60, 70))
    return image


class PhotoListModel(QAbstractListModel):
    def __init__(
        self,
        store: SessionStore,
        bridge: StoreBridge,
        images: ImageLoader,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._images = images
        self._placeholder = _placeholder()
        self._ids = [p.id for p in store.items(DataKind.PHOTO)]
        bridge.item_added.connect(self._on_added)
        bridge.item_updated.connect(self._on_updated)
        bridge.item_removed.connect(self._on_removed)
        bridge.cleared.connect(self._on_cleared)
        images.ready.connect(self._on_image)

    # --- Qt model API --------------------------------------------------------------------

    def rowCount(self, parent: _Index = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._ids)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._ids):
            return None
        item_id = self._ids[index.row()]
        if role == IdRole:
            return item_id
        photo = self._store.get(DataKind.PHOTO, item_id)
        if photo is None:
            return None
        if role == PhotoRole:
            return photo
        if role == Qt.ItemDataRole.DisplayRole:
            taken = photo.meta.taken_at.strftime("%H:%M:%S") if photo.meta.taken_at else "—"
            target = photo.meta.target or "без цели"
            return f"{taken}  {target}\n{status_text(photo)}\n{photo.id}"
        if role == Qt.ItemDataRole.DecorationRole:
            return self._images.request(photo, THUMB_SIZE) or self._placeholder
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(photo.warnings) if photo.warnings else photo.id
        if role == Qt.ItemDataRole.ForegroundRole and (photo.warnings or not photo.is_complete):
            return QColor(200, 110, 0)
        return None

    def row_of(self, item_id: str) -> int:
        try:
            return self._ids.index(item_id)
        except ValueError:
            return -1

    # --- store changes -------------------------------------------------------------------

    def _store_order(self) -> list[str]:
        return [p.id for p in self._store.items(DataKind.PHOTO)]

    def _on_added(self, item: object) -> None:
        if not isinstance(item, Photo):
            return
        row = self._store_order().index(item.id)
        self.beginInsertRows(QModelIndex(), row, row)
        self._ids.insert(row, item.id)
        self.endInsertRows()

    def _on_updated(self, item: object) -> None:
        if not isinstance(item, Photo):
            return
        old = self.row_of(item.id)
        new = self._store_order().index(item.id)
        if old != new:
            # A move, not remove + insert: views keep the selection on the moved row.
            self.beginMoveRows(
                QModelIndex(), old, old, QModelIndex(), new + 1 if new > old else new
            )
            del self._ids[old]
            self._ids.insert(new, item.id)
            self.endMoveRows()
        index = self.index(new)
        self.dataChanged.emit(index, index)

    def _on_removed(self, kind: object, item_id: str) -> None:
        row = self.row_of(item_id)
        if kind is not DataKind.PHOTO or row < 0:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._ids[row]
        self.endRemoveRows()

    def _on_cleared(self) -> None:
        self.beginResetModel()
        self._ids = self._store_order()
        self.endResetModel()

    def _on_image(self, item_id: str, size: int, _image: QImage) -> None:
        row = self.row_of(item_id) if size == THUMB_SIZE else -1
        if row >= 0:
            index = self.index(row)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.DecorationRole])


class TargetFilterProxy(QSortFilterProxyModel):
    """Shows only photos of one target (exact match); ``None`` shows everything."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._target: str | None = None

    @property
    def target(self) -> str | None:
        return self._target

    def set_target(self, target: str | None) -> None:
        if target != self._target:
            self.beginFilterChange()
            self._target = target
            self.endFilterChange()

    def filterAcceptsRow(self, source_row: int, source_parent: _Index) -> bool:
        if self._target is None:
            return True
        model = self.sourceModel()
        photo = model.data(model.index(source_row, 0, source_parent), PhotoRole)
        return isinstance(photo, Photo) and photo.meta.target == self._target
