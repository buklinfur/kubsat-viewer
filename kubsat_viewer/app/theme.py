"""Light, dark or system theme for the whole application, independent of the platform style.

Invariants: after ``apply_theme`` the application uses the Fusion style (boxes outlined
visibly in both schemes) with a palette of
the chosen scheme (Fusion draws both schemes on every platform, unlike the native Windows
10 style). ``"system"`` follows the platform's scheme, also when it changes while running.
Plots made with ``ThemedPlot``/``ThemedPlots`` take their colours from the palette and
recolour themselves when it changes; plots made later get them from pyqtgraph's options.
"""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPalette
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QStyleOption, QWidget

THEMES = ("system", "light", "dark")

_Role = QPalette.ColorRole
_DARK = {
    _Role.Window: "#2b2d30",
    _Role.WindowText: "#dfe1e5",
    _Role.Base: "#1e1f22",
    _Role.AlternateBase: "#2b2d30",
    _Role.ToolTipBase: "#3c3f41",
    _Role.ToolTipText: "#dfe1e5",
    _Role.PlaceholderText: "#8c8f94",
    _Role.Text: "#dfe1e5",
    _Role.Button: "#393b40",
    _Role.ButtonText: "#dfe1e5",
    _Role.BrightText: "#ff6b6b",
    _Role.Light: "#4a4d52",
    _Role.Midlight: "#404246",
    _Role.Mid: "#33353a",
    _Role.Dark: "#1b1c1f",
    _Role.Shadow: "#0d0d0f",
    _Role.Highlight: "#2f65ca",
    _Role.HighlightedText: "#ffffff",
    _Role.Link: "#6ea8fe",
}
_LIGHT = {
    _Role.Window: "#efefef",
    _Role.WindowText: "#000000",
    _Role.Base: "#ffffff",
    _Role.AlternateBase: "#f5f5f5",
    _Role.ToolTipBase: "#ffffdc",
    _Role.ToolTipText: "#000000",
    _Role.PlaceholderText: "#7f7f7f",
    _Role.Text: "#000000",
    _Role.Button: "#efefef",
    _Role.ButtonText: "#000000",
    _Role.BrightText: "#ffffff",
    _Role.Light: "#ffffff",
    _Role.Midlight: "#cacaca",
    _Role.Mid: "#b8b8b8",
    _Role.Dark: "#9f9f9f",
    _Role.Shadow: "#767676",
    _Role.Highlight: "#308cc6",
    _Role.HighlightedText: "#ffffff",
    _Role.Link: "#0000ff",
}
_DISABLED = (_Role.WindowText, _Role.Text, _Role.ButtonText)

_chosen = "system"
_following = False  # connected to the platform's scheme changes


def palette(dark: bool) -> QPalette:
    result = QPalette()
    for role, color in (_DARK if dark else _LIGHT).items():
        result.setColor(role, QColor(color))
    for role in _DISABLED:
        result.setColor(QPalette.ColorGroup.Disabled, role, QColor("#7f7f7f"))
    return result


def is_dark() -> bool:
    """Whether the palette in use is dark."""
    return QGuiApplication.palette().color(_Role.Window).lightness() < 128


def apply_theme(name: str) -> None:
    """Switch the running application to ``name`` (one of ``THEMES``; unknown = system)."""
    global _chosen, _following
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return
    _chosen = name if name in THEMES else "system"
    hints = app.styleHints()
    scheme = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}
    # Also tells the platform, so Windows draws the title bar in the same scheme.
    hints.setColorScheme(scheme.get(_chosen, Qt.ColorScheme.Unknown))
    if not _following:
        hints.colorSchemeChanged.connect(lambda _scheme: _follow_system())
        _following = True
    if not isinstance(app.style(), _FusionStyle):
        app.setStyle(_FusionStyle())
    if _chosen == "system":
        dark = hints.colorScheme() == Qt.ColorScheme.Dark
    else:
        dark = _chosen == "dark"
    _set_palette(app, dark)


class _FusionStyle(QProxyStyle):
    """Fusion with check and radio boxes outlined visibly on a dark palette too: Fusion
    draws their outline darker than the window colour, which vanishes on a dark base."""

    _BOXES = (
        QStyle.PrimitiveElement.PE_IndicatorCheckBox,
        QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
        QStyle.PrimitiveElement.PE_IndicatorRadioButton,
    )

    def __init__(self) -> None:
        super().__init__("Fusion")

    def drawPrimitive(
        self,
        element: QStyle.PrimitiveElement,
        option: QStyleOption,
        painter: QPainter,
        widget: QWidget | None = None,
    ) -> None:
        if element in self._BOXES and option.palette.color(_Role.Window).lightness() < 128:
            option = type(option)(option)
            option.palette.setColor(_Role.Window, QColor("#9a9da3"))
        super().drawPrimitive(element, option, painter, widget)


def _follow_system() -> None:
    app = QApplication.instance()
    if _chosen == "system" and isinstance(app, QApplication):
        _set_palette(app, app.styleHints().colorScheme() == Qt.ColorScheme.Dark)


def _set_palette(app: QApplication, dark: bool) -> None:
    pal = palette(dark)
    pg.setConfigOptions(background=pal.color(_Role.Base), foreground=pal.color(_Role.WindowText))
    app.setPalette(pal)


def style_plots(view: pg.GraphicsView) -> None:
    """Recolour a pyqtgraph widget and its axes and titles after a palette change."""
    background, foreground = pg.getConfigOption("background"), pg.getConfigOption("foreground")
    view.setBackground(background)
    for item in view.items():
        if isinstance(item, pg.AxisItem):
            item.setPen(foreground)
            item.setTextPen(foreground)
        elif isinstance(item, pg.LabelItem):
            item.setText(item.text, color=foreground)


_PALETTE_EVENTS = (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange)


class ThemedPlot(pg.PlotWidget):  # type: ignore[misc]
    def changeEvent(self, event: QEvent) -> None:
        if event.type() in _PALETTE_EVENTS:
            style_plots(self)
        super().changeEvent(event)


class ThemedPlots(pg.GraphicsLayoutWidget):  # type: ignore[misc]
    def changeEvent(self, event: QEvent) -> None:
        if event.type() in _PALETTE_EVENTS:
            style_plots(self)
        super().changeEvent(event)
