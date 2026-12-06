"""Metadata panel and summary panel of the photo mode.

Invariants: both panels are pure renderings of what they are given; they keep no session
state and can be refreshed at any time. Telemetry is shown exactly as the nearest record of
each type has it: its fields in file order, nothing added and nothing left out.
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
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kubsat_viewer.core.i18n import tr
from kubsat_viewer.core.analysis import Summary
from kubsat_viewer.core.models import Photo
from kubsat_viewer.core.telemetry import Nearest, Timeline
from kubsat_viewer.modes.photo.model import status_text, time_text

log = logging.getLogger(__name__)

_TIME_SOURCES = {
    "tmi": "по записи PHOTO в ТМИ",
    "meta": "из JSON снимка",
    "name": "из имени файла",
    "file": "время файла, т.е. конец приёма",
}


def _fmt(value: object) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, tuple):
        return "[" + ", ".join(_fmt(v) for v in value) + "]"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{k}: {_fmt(v)}" for k, v in value.items()) + "}"
    return str(value)


SHORT = 48  # characters of a value shown in one line; longer ones are summarised


def summary(value: object) -> str:
    """One-line text of a value: itself when short, else its shape (opened as a subtree)."""
    text = _fmt(value)
    if len(text) <= SHORT:
        return text
    if isinstance(value, tuple):
        return "[" + tr("{n} эл.").format(n=len(value)) + f"] {text[: SHORT - 12]}…"
    if isinstance(value, Mapping):
        return "{" + tr("{n} полей").format(n=len(value)) + f"}} {text[: SHORT - 12]}…"
    return text


def _add_value(parent: QTreeWidgetItem, key: str, value: object) -> QTreeWidgetItem:
    """A row for ``value``; arrays and objects get a child row per element to open."""
    item = QTreeWidgetItem(parent, [key, summary(value)])
    item.setToolTip(1, _fmt(value))
    nested = isinstance(value, tuple) and any(isinstance(v, (tuple, Mapping)) for v in value)
    if isinstance(value, tuple) and (nested or len(_fmt(value)) > SHORT):
        for i, sub in enumerate(value):
            _add_value(item, f"[{i}]", sub)
    elif isinstance(value, Mapping):
        for k, sub in value.items():
            _add_value(item, str(k), sub)
    return item


def _path(item: QTreeWidgetItem) -> tuple[str, ...]:
    out: list[str] = []
    node: QTreeWidgetItem | None = item
    while node is not None:
        out.append(node.text(0))
        node = node.parent()
    return tuple(reversed(out))


def format_duration(seconds: float) -> str:
    total = round(seconds)
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return tr("{d} д {h} ч").format(d=days, h=hours)
    if hours:
        return tr("{h} ч {m} мин").format(h=hours, m=minutes)
    if minutes:
        return tr("{m} мин {s} с").format(m=minutes, s=secs)
    return tr("{s} с").format(s=secs)


def format_offset(offset_s: float) -> str:
    """Where a record lies relative to the photo, in words."""
    if round(offset_s) == 0:
        return tr("в момент снимка")
    text = tr("на {d} раньше снимка") if offset_s < 0 else tr("на {d} позже снимка")
    return text.format(d=format_duration(abs(offset_s)))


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
        self._expanded: set[tuple[str, ...]] = set()
        self._collapsed: set[str] = set()
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels([tr("Поле"), tr("Значение")])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setWordWrap(True)
        self.reveal_button = QPushButton(tr("Показать в проводнике"))
        self.reveal_button.clicked.connect(self._reveal)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tree)
        layout.addWidget(self.reveal_button)
        self.show_photo(None)

    @property
    def photo(self) -> Photo | None:
        return self._photo

    def show_photo(self, photo: Photo | None, timeline: Timeline | None = None) -> None:
        self._photo = photo
        self._remember()
        self.tree.clear()
        self.reveal_button.setEnabled(photo is not None)
        if photo is None:
            return
        timeline = timeline if timeline is not None else Timeline(())
        when = timeline.photo_time(photo)
        self._section(
            tr("Снимок"),
            {
                tr("Файл"): photo.id,
                tr("Время"): (
                    f"{time_text(when, '%d.%m.%Y %H:%M:%S')} ({tr(_TIME_SOURCES[when.source])})"
                    if when
                    else None
                ),
                tr("Статус"): status_text(photo),
            },
        )
        nearest = timeline.nearest(when.time) if when else []
        if not nearest:
            self._section(tr("ТМИ"), {})
        for n in nearest:
            self._telemetry(n)
        if photo.meta.extra:
            self._section(tr("Дополнительно"), photo.meta.extra)
        if photo.warnings:
            warnings = self._section(
                tr("Предупреждения"), {str(i + 1): w for i, w in enumerate(photo.warnings)}
            )
            warnings.setForeground(0, Qt.GlobalColor.darkYellow)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top is not None:
                top.setExpanded(top.text(0) not in self._collapsed)
        self._restore(self._expanded)

    def _telemetry(self, n: Nearest) -> None:
        when = n.record.time.astimezone().strftime("%d.%m.%Y %H:%M:%S")
        top = self._section(n.record.type, n.record.data)
        top.setText(1, f"{format_offset(n.offset_s)} · {when}")  # offset first: it matters
        top.setToolTip(1, top.text(1))

    def _section(self, title: str, rows: Mapping[str, object]) -> QTreeWidgetItem:
        top = QTreeWidgetItem(self.tree, [title, "" if rows else tr("нет данных")])
        for key, value in rows.items():
            _add_value(top, key, value)
        return top

    # A refresh (a new photo, a grown log) rebuilds the tree; what the user opened or closed
    # stays so, matched by the chain of field names.
    def _remember(self) -> None:
        self._expanded = set()
        self._collapsed = set()
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item is None:
                continue
            if item.parent() is None and not item.isExpanded():
                self._collapsed.add(item.text(0))
            elif item.parent() is not None and item.isExpanded():
                self._expanded.add(_path(item))
            stack.extend(item.child(j) for j in range(item.childCount()))

    def _restore(self, expanded: set[tuple[str, ...]]) -> None:
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item is None:
                continue
            if item.parent() is not None and _path(item) in expanded:
                item.setExpanded(True)
            stack.extend(item.child(j) for j in range(item.childCount()))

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
        self.export_button = QPushButton(tr("Экспорт CSV…"))
        self.export_button.clicked.connect(self.export_requested)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.export_button)

    def show_summary(self, s: Summary) -> None:
        self.label.setText(
            tr("Снимков: {n} · полных: {c} · частичных: {p}").format(
                n=s.total, c=s.complete, p=s.partial
            )
        )
        self.export_button.setEnabled(s.total > 0)
