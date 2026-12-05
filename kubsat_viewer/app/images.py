"""ImageLoader: decodes JPEGs off the GUI thread and caches the results.

Invariants:
- Decoding happens only in the loader's ``QThreadPool``; signals are emitted only in the
  GUI thread. ``QImage`` (not ``QPixmap``) is used because it is safe outside the GUI thread.
- The loader does not know input formats: it decodes ``Photo.jpeg`` when present, else
  the file at ``Photo.path``.
- Truncated JPEGs are decoded as far as the data goes (Pillow ``LOAD_TRUNCATED_IMAGES``);
  the missing part is grey.
- Caches are LRU and bounded separately for thumbnails and full frames. A result that
  arrives after its item was invalidated is discarded.
- Each (id, size) is decoded at most once until invalidated, including failures.
- An updated item (a frame still being received) keeps its last image as "stale": ``request``
  returns it while the new one is decoded, so views do not flash a placeholder. A removed
  item or a cleared session keeps nothing.
"""

from __future__ import annotations

import io
import logging
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageFile
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.core.models import Photo

log = logging.getLogger(__name__)

# Process-wide Pillow switch; this viewer always wants partial JPEGs shown.
ImageFile.LOAD_TRUNCATED_IMAGES = True

FULL = 0
THUMB_SIZE = 96

_Key = tuple[str, int]


def image_source(photo: Photo) -> Path | bytes:
    """The JPEG of ``photo``: bytes assembled by its decoder if any, else its file."""
    return photo.jpeg if photo.jpeg is not None else photo.path


def decode(source: Path | bytes, size: int = FULL) -> QImage:
    """Decode a JPEG file or JPEG bytes to an RGB ``QImage``; ``size`` > 0 bounds the longer side.

    Raises ``OSError`` or ``ValueError`` (Pillow's errors) if nothing can be decoded.
    """
    with Image.open(io.BytesIO(source) if isinstance(source, bytes) else source) as img:
        if size > 0:
            img.draft("RGB", (size, size))  # JPEG DCT scaling: much faster thumbnails
        rgb = img.convert("RGB")
    if size > 0:
        rgb.thumbnail((size, size))
    return to_qimage(rgb)


def to_qimage(img: Image.Image) -> QImage:
    """A detached RGB ``QImage`` copy of a Pillow image."""
    rgb = img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    image = QImage(data, rgb.width, rgb.height, 3 * rgb.width, QImage.Format.Format_RGB888)
    return image.copy()  # detach from the Python buffer


def from_qimage(image: QImage) -> Image.Image:
    """An RGB Pillow copy of a ``QImage``."""
    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    data = bytes(rgb.constBits())
    size = (rgb.width(), rgb.height())
    return Image.frombuffer("RGB", size, data, "raw", "RGB", rgb.bytesPerLine(), 1).copy()


class _LRU:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self._data: OrderedDict[_Key, QImage] = OrderedDict()

    def get(self, key: _Key) -> QImage | None:
        image = self._data.get(key)
        if image is not None:
            self._data.move_to_end(key)
        return image

    def put(self, key: _Key, image: QImage) -> None:
        self._data[key] = image
        self._data.move_to_end(key)
        while len(self._data) > self.capacity:
            self._data.popitem(last=False)

    def items_of(self, item_id: str) -> list[tuple[_Key, QImage]]:
        return [(k, v) for k, v in self._data.items() if k[0] == item_id]

    def drop(self, item_id: str) -> None:
        for key in [k for k in self._data if k[0] == item_id]:
            del self._data[key]

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


class _DecodeTask(QRunnable):
    def __init__(self, loader: ImageLoader, key: _Key, epoch: int, source: Path | bytes) -> None:
        super().__init__()
        self._loader, self._key, self._epoch, self._source = loader, key, epoch, source

    def run(self) -> None:
        try:
            image: QImage | None = decode(self._source, self._key[1])
            error = ""
        except Exception as exc:  # Pillow raises many types for broken data
            image, error = None, f"cannot decode image: {exc}"
        self._loader._decoded.emit(self._key, self._epoch, image, error)


class ImageLoader(QObject):
    ready = Signal(str, int, QImage)  # item id, size (FULL or thumbnail size), image
    failed = Signal(str, int, str)  # item id, size, message

    _decoded = Signal(object, int, object, str)  # key, epoch, QImage | None, error

    def __init__(
        self,
        bridge: StoreBridge | None = None,
        parent: QObject | None = None,
        thumb_capacity: int = 512,
        full_capacity: int = 6,
    ) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._thumbs = _LRU(thumb_capacity)
        self._full = _LRU(full_capacity)
        self._failed: dict[_Key, str] = {}
        self._stale: dict[_Key, QImage] = {}
        self._pending: set[_Key] = set()
        self._partial: set[_Key] = set()  # requested for a frame not received in full
        self._epochs: dict[str, int] = {}
        self._decoded.connect(self._on_decoded)
        if bridge is not None:
            bridge.item_updated.connect(lambda item: self.invalidate(item.id))
            bridge.item_removed.connect(lambda _kind, item_id: self.forget(item_id))
            bridge.cleared.connect(self.clear)

    def _cache(self, size: int) -> _LRU:
        return self._full if size == FULL else self._thumbs

    def cached(self, item_id: str, size: int) -> QImage | None:
        return self._cache(size).get((item_id, size))

    def failure(self, item_id: str, size: int) -> str | None:
        return self._failed.get((item_id, size))

    def request(self, photo: Photo, size: int) -> QImage | None:
        """Return the cached image, or schedule decoding and return the stale image or ``None``.

        ``ready``/``failed`` follow for a scheduled request.
        """
        key = (photo.id, size)
        image = self._cache(size).get(key)
        if image is not None or key in self._failed:
            return image
        if key not in self._pending:
            self._pending.add(key)
            if photo.is_complete:
                self._partial.discard(key)
            else:
                self._partial.add(key)
            epoch = self._epochs.get(photo.id, 0)
            self._pool.start(_DecodeTask(self, key, epoch, image_source(photo)))
        return self._stale.get(key)

    def stale(self, item_id: str, size: int) -> QImage | None:
        return self._stale.get((item_id, size))

    def invalidate(self, item_id: str) -> None:
        """The item changed: decode again on the next request, show the old image meanwhile."""
        for cache in (self._thumbs, self._full):
            for key, image in cache.items_of(item_id):
                self._stale[key] = image
        self._drop(item_id, keep_stale=True)

    def forget(self, item_id: str) -> None:
        """The item is gone: drop everything about it."""
        self._drop(item_id, keep_stale=False)

    def _drop(self, item_id: str, *, keep_stale: bool) -> None:
        self._epochs[item_id] = self._epochs.get(item_id, 0) + 1
        self._thumbs.drop(item_id)
        self._full.drop(item_id)
        for key in [k for k in self._failed if k[0] == item_id]:
            del self._failed[key]
        if not keep_stale:
            for key in [k for k in self._stale if k[0] == item_id]:
                del self._stale[key]
        self._pending = {k for k in self._pending if k[0] != item_id}

    def clear(self) -> None:
        for item_id in {k[0] for k in self._pending}:
            self._epochs[item_id] = self._epochs.get(item_id, 0) + 1
        self._thumbs.clear()
        self._full.clear()
        self._failed.clear()
        self._stale.clear()
        self._pending.clear()

    def shutdown(self) -> None:
        """Cancel queued work and wait for running decodes; call before destruction."""
        self._pool.clear()
        self._pool.waitForDone()

    def _on_decoded(self, key: _Key, epoch: int, image: QImage | None, error: str) -> None:
        item_id, size = key
        if epoch != self._epochs.get(item_id, 0):
            return  # invalidated while decoding
        self._pending.discard(key)
        self._stale.pop(key, None)
        partial = key in self._partial
        self._partial.discard(key)
        if image is None:
            # The first bytes of a frame still arriving often decode to nothing: expected.
            level = logging.DEBUG if partial else logging.WARNING
            log.log(level, "%s: %s", item_id, error)
            self._failed[key] = error
            self.failed.emit(item_id, size, error)
            return
        self._cache(size).put(key, image)
        self.ready.emit(item_id, size, image)
