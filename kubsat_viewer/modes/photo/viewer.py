"""Image view with wheel zoom, fit-to-window and 1:1.

Invariants: in fit mode the image is re-fitted on every resize and new image; any manual
zoom leaves fit mode. Zoom is clamped to a sane range. Fit mode enlarges a small frame
(160x120 from the stand) at most ``MAX_FIT_ZOOM`` times: more only shows blur. Zoom smoothing
is on unless switched off for an upscaled frame, whose own interpolation must be seen as is.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPixmap, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QWidget

MIN_ZOOM, MAX_ZOOM, STEP = 0.05, 32.0, 1.25
MAX_FIT_ZOOM = 4.0


class ImageView(QGraphicsView):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._item = QGraphicsPixmapItem()
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._item)
        self._message = self._scene.addText("")
        self._fit = True
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(Qt.GlobalColor.darkGray)

    @property
    def zoom(self) -> float:
        return self.transform().m11()

    @property
    def is_fit(self) -> bool:
        return self._fit

    @property
    def has_image(self) -> bool:
        return not self._item.pixmap().isNull()

    def set_image(self, image: QImage) -> None:
        self._message.setPlainText("")
        self._item.setPixmap(QPixmap.fromImage(image))
        self._scene.setSceneRect(self._item.boundingRect())
        if self._fit:
            self.fit()

    def set_smooth(self, smooth: bool) -> None:
        mode = Qt.TransformationMode
        self._item.setTransformationMode(
            mode.SmoothTransformation if smooth else mode.FastTransformation
        )
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)

    def show_message(self, text: str) -> None:
        """Replace the image with a text such as "loading…" or an error."""
        self._item.setPixmap(QPixmap())
        self._message.setPlainText(text)
        self._message.setDefaultTextColor(Qt.GlobalColor.white)
        self._scene.setSceneRect(self._message.boundingRect())
        self.resetTransform()

    def fit(self) -> None:
        self._fit = True
        if self.has_image:
            self.fitInView(self._item, Qt.AspectRatioMode.KeepAspectRatio)
            if self.zoom > MAX_FIT_ZOOM:
                self.resetTransform()
                self.scale(MAX_FIT_ZOOM, MAX_FIT_ZOOM)

    def actual_size(self) -> None:
        self._fit = False
        self.resetTransform()

    def zoom_by(self, factor: float) -> None:
        target = min(MAX_ZOOM, max(MIN_ZOOM, self.zoom * factor))
        self._fit = False
        self.scale(target / self.zoom, target / self.zoom)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta and self.has_image:
            self.zoom_by(STEP if delta > 0 else 1 / STEP)
            event.accept()
        else:
            super().wheelEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._fit:
            self.fit()
