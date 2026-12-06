"""TelemetryMode: telemetry fields over time, one plot per chosen field, photo moments marked.

Invariants: the field tree lists exactly the numeric values the session's records have
(type -> field -> element), nothing is hard-coded (D-023). Everything shown is recomputed
from the store, debounced, after a change; the checked fields survive a recompute. By
default the time axis spans the photos of the session (first to last photo time); "whole
record" shows the span of the telemetry. A photo whose time is only its file time (end of
reception) is marked with a dashed line. All plots share the time axis. Replaced plots are
garbage-collected at once in the GUI thread.
"""

from __future__ import annotations

import gc
from datetime import datetime

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kubsat_viewer.app.theme import ThemedPlots
from kubsat_viewer.core.i18n import tr
from kubsat_viewer.core.models import TelemetryLog
from kubsat_viewer.core.store import variant_key
from kubsat_viewer.core.telemetry import Timeline, field_of
from kubsat_viewer.modes.base import ModeContext

LeafRole = Qt.ItemDataRole.UserRole + 1  # (type, leaf path) of a checkable leaf
MIN_PAD_S = 30.0  # around the photo period, so a single photo is not a zero-width range
GAP_FACTOR = 5  # a pause longer than this many typical steps breaks the line
_TIME_FMT = "%d.%m %H:%M:%S"

Leaf = tuple[str, str]


def _local(t: float) -> str:
    return datetime.fromtimestamp(t).strftime(_TIME_FMT)


def connect_mask(xs: np.ndarray) -> np.ndarray:
    """Join neighbouring points unless the pause between them is unusually long."""
    if len(xs) < 2:
        return np.ones(len(xs), dtype=bool)
    steps = np.diff(xs)
    limit = max(60.0, GAP_FACTOR * float(np.median(steps)))
    return np.append(steps <= limit, True)


class TelemetryMode:
    @property
    def title(self) -> str:
        return tr("Телеметрия")

    def __init__(self, context: ModeContext) -> None:
        self._ctx = context
        self.timeline = Timeline(())
        self._logs: list[TelemetryLog] = []
        self._series: dict[str, dict[str, tuple[list[float], list[float]]]] = {}
        self._leaves: list[Leaf] = []
        self._applied: tuple[float, float] | None = None  # the range last set by default

        self._widget = QWidget()
        self._refresh_timer = QTimer(self._widget)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(100)
        self._refresh_timer.timeout.connect(self.refresh)
        self._replot_timer = QTimer(self._widget)
        self._replot_timer.setSingleShot(True)
        self._replot_timer.setInterval(30)
        self._replot_timer.timeout.connect(self.replot)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Поле")])
        self.tree.itemChanged.connect(lambda *_: self._replot_timer.start())
        self.whole = QCheckBox(tr("Вся запись"))
        self.whole.setToolTip(tr("Показать весь период ТМИ, а не только период снимков"))
        self.whole.toggled.connect(lambda _checked: self.apply_range())
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.plots = ThemedPlots()

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self.whole)
        top.addWidget(self.info, 1)
        right_layout.addLayout(top)
        right_layout.addWidget(self.plots, 1)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.tree)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([260, 1000])
        QVBoxLayout(self._widget).addWidget(splitter)

        bridge = context.bridge
        for signal in (bridge.item_added, bridge.item_updated, bridge.item_removed):
            signal.connect(lambda *_: self._refresh_timer.start())
        bridge.cleared.connect(self._refresh_timer.start)
        self.refresh()

    @property
    def widget(self) -> QWidget:
        return self._widget

    # --- state derived from the store ------------------------------------------------------

    def refresh(self) -> None:
        logs = self._ctx.store.telemetry_logs()
        if len(logs) != len(self._logs) or any(a is not b for a, b in zip(logs, self._logs)):
            self._logs = logs
            self.timeline = Timeline(logs)
            self._series = {kind: self.timeline.series(kind) for kind in self.timeline.types}
            leaves = [(kind, path) for kind, series in self._series.items() for path in series]
            if leaves != self._leaves:
                self._rebuild_tree(leaves)
        self.replot()

    def photo_marks(self) -> list[tuple[float, str, bool]]:
        """(POSIX time, file name, approximate) of every photo, one per variant group."""
        marks: dict[str, tuple[float, str, bool]] = {}
        for photo in self._ctx.store.photos():
            when = self.timeline.photo_time(photo)
            if when is not None:
                mark = (when.time.timestamp(), photo.path.name, when.approximate)
                marks.setdefault(variant_key(photo.id), mark)
        return sorted(marks.values())

    def checked(self) -> list[Leaf]:
        out: list[Leaf] = []
        iterator = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while iterator:
            item = iterator.pop(0)
            if item is None:
                continue
            leaf = item.data(0, LeafRole)
            if leaf is not None and item.checkState(0) == Qt.CheckState.Checked:
                out.append((leaf[0], leaf[1]))
            iterator[:0] = [item.child(j) for j in range(item.childCount())]
        return out

    def set_checked(self, leaves: set[Leaf]) -> None:
        self.tree.blockSignals(True)
        for item in self._leaf_items():
            leaf = item.data(0, LeafRole)
            state = Qt.CheckState.Checked if tuple(leaf) in leaves else Qt.CheckState.Unchecked
            item.setCheckState(0, state)
        self.tree.blockSignals(False)
        self.replot()

    def _leaf_items(self) -> list[QTreeWidgetItem]:
        out: list[QTreeWidgetItem] = []
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item is None:
                continue
            if item.data(0, LeafRole) is not None:
                out.append(item)
            stack.extend(item.child(j) for j in range(item.childCount()))
        return out

    def _default(self, leaves: list[Leaf]) -> set[Leaf]:
        """First field of the type with the most records: something to look at at once."""
        if not leaves:
            return set()
        kind = max(self.timeline.types, key=lambda k: len(self.timeline.of_type(k)))
        name = field_of(next(path for k, path in leaves if k == kind))
        return {(k, path) for k, path in leaves if k == kind and field_of(path) == name}

    def _rebuild_tree(self, leaves: list[Leaf]) -> None:
        keep = set(self.checked()) if self._leaves else self._default(leaves)
        self._leaves = leaves
        self.tree.blockSignals(True)
        self.tree.clear()
        groups: dict[tuple[str, str], list[str]] = {}
        for kind, path in leaves:
            groups.setdefault((kind, field_of(path)), []).append(path)
        types: dict[str, QTreeWidgetItem] = {}
        tristate = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate
        for (kind, name), paths in groups.items():
            if kind not in types:
                types[kind] = QTreeWidgetItem(self.tree, [kind])
                types[kind].setFlags(types[kind].flags() | tristate)
            if len(paths) == 1 and paths[0] == name:
                parent, leaf_paths = types[kind], paths
            else:
                parent = QTreeWidgetItem(types[kind], [name])
                parent.setFlags(parent.flags() | tristate)
                leaf_paths = paths
            for path in leaf_paths:
                label = path[len(name) :] or name if parent is not types[kind] else path
                item = QTreeWidgetItem(parent, [label])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setData(0, LeafRole, (kind, path))
                item.setCheckState(0, Qt.CheckState.Unchecked)
        for item in types.values():
            item.setExpanded(True)
        self.tree.blockSignals(False)
        self.set_checked(keep)

    # --- drawing ---------------------------------------------------------------------------

    def replot(self) -> None:
        old = self.plots.getItem(0, 0)
        zoom = old.viewRange()[0] if isinstance(old, pg.PlotItem) else None
        self.plots.clear()
        # pyqtgraph items hold reference cycles; collected later by chance they could be freed
        # in the source's worker thread, which crashes Qt. Collect them here, in the GUI thread.
        gc.collect()
        groups: dict[tuple[str, str], list[str]] = {}
        for kind, path in self.checked():
            groups.setdefault((kind, field_of(path)), []).append(path)
        marks = self.photo_marks()
        first: pg.PlotItem | None = None
        for row, ((kind, name), paths) in enumerate(groups.items()):
            plot = self.plots.addPlot(
                row=row, col=0, title=f"{kind} · {name}", axisItems={"bottom": pg.DateAxisItem()}
            )
            plot.showGrid(x=True, y=True, alpha=0.2)
            plot.setAutoVisible(y=True)
            if len(paths) > 1:
                plot.addLegend(offset=(5, 5))
            for i, path in enumerate(paths):
                xs, ys = self._series[kind][path]
                x = np.asarray(xs)
                plot.plot(
                    x,
                    np.asarray(ys),
                    pen=pg.mkPen(pg.intColor(i, hues=max(len(paths), 3)), width=1.5),
                    name=path[len(name) :] or name,
                    connect=connect_mask(x),
                    symbol="o" if len(xs) < 100 else None,
                    symbolSize=4,
                )
            for t, photo_name, approximate in marks:
                style = Qt.PenStyle.DashLine if approximate else Qt.PenStyle.SolidLine
                line = pg.InfiniteLine(
                    pos=t,
                    angle=90,
                    pen=pg.mkPen((230, 140, 40), width=1, style=style),
                    label=photo_name if first is None else None,
                    labelOpts={"position": 0.95, "color": (230, 140, 40), "rotateAxis": (1, 0)},
                )
                line.setToolTip(f"{photo_name}  {_local(t)}" + (" (≈)" if approximate else ""))
                plot.addItem(line)
            if first is None:
                first = plot
            else:
                plot.setXLink(first)
        if first is not None and zoom is not None and self.period() == self._applied:
            # Same default range as before: keep where the user has zoomed to.
            first.setXRange(zoom[0], zoom[1], padding=0)
            self.info.setText(self._describe(self._applied))
        else:
            self.apply_range()

    def period(self) -> tuple[float, float] | None:
        """The time range to show: the photos' period, or the whole record."""
        span = self.timeline.span
        marks = [t for t, _name, _approx in self.photo_marks()]
        if self.whole.isChecked() or not marks:
            return (span[0].timestamp(), span[1].timestamp()) if span else None
        lo, hi = min(marks), max(marks)
        pad = max(MIN_PAD_S, (hi - lo) * 0.05)
        return lo - pad, hi + pad

    def apply_range(self) -> None:
        rng = self._applied = self.period()
        self.info.setText(self._describe(rng))
        item = self.plots.getItem(0, 0)
        if rng is not None and isinstance(item, pg.PlotItem):
            item.setXRange(rng[0], rng[1], padding=0)

    def _describe(self, rng: tuple[float, float] | None) -> str:
        if not self.timeline.types:
            return tr("В папке нет ТМИ (файлов *.jsonl с записями)")
        if rng is None:
            return ""
        records = sum(
            rng[0] <= r.time.timestamp() <= rng[1]
            for kind in self.timeline.types
            for r in self.timeline.of_type(kind)
        )
        text = f"{_local(rng[0])} - {_local(rng[1])} · " + tr("записей ТМИ: {n}").format(n=records)
        if not self.whole.isChecked() and records == 0:
            text += " · " + tr("в период снимков ТМИ нет, включите «Вся запись»")
        elif not self.checked():
            text += " · " + tr("отметьте поля слева")
        return text
