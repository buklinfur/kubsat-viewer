"""Qt list model of the session photos and the format filter.

Invariants: row order always equals ``store.photos()``; the model keeps only the id order
needed to map rows, everything else is read from the store (and the timeline the mode
derives from it) on demand. Files that differ only in extension (``photo_2.jpg``,
``photo_2.bin``) are variants of one photo (D-024); the format filter hides the files of
the other paired formats, so one photo is one row (D-030).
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

from kubsat_viewer.core.i18n import tr
from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.app.images import THUMB_SIZE, ImageLoader
from kubsat_viewer.core.models import DataKind, Photo
from kubsat_viewer.core.store import SessionStore, suffix_of, variant_key
from kubsat_viewer.core.telemetry import PhotoTime, Timeline
from kubsat_viewer.decoders.jpeg import DAMAGED

PhotoRole = Qt.ItemDataRole.UserRole + 1
IdRole = Qt.ItemDataRole.UserRole + 2

_Index = QModelIndex | QPersistentModelIndex


def size_text(n: int) -> str:
    if n < 1024:
        return tr("{n} Б").format(n=n)
    return tr("{n} КБ").format(n=f"{n / 1024:.1f}".replace(".", ","))


def status_text(photo: Photo) -> str:
    receiving = photo.meta.transfer is not None and photo.meta.transfer.in_progress
    if photo.is_complete:
        status = tr("полный")
    elif any(w.startswith(DAMAGED) for w in photo.warnings):
        status = tr("повреждён")
    elif receiving:
        # The writer announced a start and no end yet (contract v2): still arriving.
        status = tr("приём…") + (
            f" {photo.completeness:.0%}" if photo.completeness is not None else ""
        )
    elif photo.completeness == 0.0 and not photo.received_bytes:
        status = tr("пустой")
    elif photo.completeness == 0.0:
        status = tr("без данных") + f" · {size_text(photo.received_bytes)}"
    elif photo.completeness is not None:
        status = tr("частичный") + f" {photo.completeness:.0%}"
    else:
        status = tr("частичный") + f" · {size_text(photo.received_bytes)}"
    if photo.warnings:
        status += f" · ⚠ {len(photo.warnings)}"
    return status


def time_text(when: PhotoTime | None, fmt: str = "%H:%M:%S") -> str:
    """Local time of a photo; ``≈`` marks the file time (end of reception, not the shot)."""
    if when is None:
        return "-"
    return ("≈ " if when.approximate else "") + when.time.astimezone().strftime(fmt)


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
        self._timeline = Timeline(())
        self._ids = self._store_order()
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
        if not isinstance(photo, Photo):
            return None
        if role == PhotoRole:
            return photo
        if role == Qt.ItemDataRole.DisplayRole:
            taken = time_text(self._timeline.photo_time(photo))
            return f"{taken}\n{status_text(photo)}\n{photo.id}"
        if role == Qt.ItemDataRole.DecorationRole:
            return self._images.request(photo, THUMB_SIZE) or self._placeholder
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(photo.warnings) if photo.warnings else photo.id
        if role == Qt.ItemDataRole.ForegroundRole and (photo.warnings or not photo.is_complete):
            return QColor(200, 110, 0)
        return None

    def set_timeline(self, timeline: Timeline) -> None:
        """Photo times depend on the telemetry (``PHOTO`` records): redraw every row."""
        self._timeline = timeline
        if self._ids:
            self.dataChanged.emit(self.index(0), self.index(len(self._ids) - 1))

    def row_of(self, item_id: str) -> int:
        try:
            return self._ids.index(item_id)
        except ValueError:
            return -1

    # --- store changes -------------------------------------------------------------------

    def _store_order(self) -> list[str]:
        return [p.id for p in self._store.photos()]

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


class FormatFilterProxy(QSortFilterProxyModel):
    """Files of the chosen format, and files of formats that never pair with another one.

    A format pairs when some photo has files in it and in another format (the stand writes
    ``.jpg`` and ``.bin``): such files are hidden unless their format is chosen, so a photo is
    listed once and the list really switches. A ``.vc0706`` dump that has no twin stays.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._format: str | None = None
        self._paired: frozenset[str] = frozenset()

    @property
    def format(self) -> str | None:
        return self._format

    def update(self, ids: list[str], fmt: str | None) -> None:
        """Recompute the paired formats; cheap when nothing changed."""
        groups: dict[str, set[str]] = {}
        for item_id in ids:
            groups.setdefault(variant_key(item_id), set()).add(suffix_of(item_id))
        paired = frozenset(f for formats in groups.values() if len(formats) > 1 for f in formats)
        if (paired, fmt) != (self._paired, self._format):
            self.beginFilterChange()
            self._paired, self._format = paired, fmt
            self.endFilterChange()

    def shows(self, item_id: str) -> bool:
        suffix = suffix_of(item_id)
        return self._format is None or suffix == self._format or suffix not in self._paired

    def filterAcceptsRow(self, source_row: int, source_parent: _Index) -> bool:
        model = self.sourceModel()
        item_id = model.data(model.index(source_row, 0, source_parent), IdRole)
        return isinstance(item_id, str) and self.shows(item_id)
