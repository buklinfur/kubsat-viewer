"""Main window: menu, one tab per registered view mode, status bar.

Invariants: the window owns the session objects (store, bridge, runner, image loader) and
knows modes and sources only through their registries. Closing the window stops the
source and waits for background decoding before Qt objects are destroyed. The "watch"
menu item always shows the option the current session runs with: unchecking it stops the
source and keeps what was loaded, checking it opens the same session again with watching.
The "View" menu shows the saved theme and language; a theme applies at once, a language
by ``rebuild`` (a new window with the same session).
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QKeySequence
from PySide6.QtWidgets import QFileDialog, QLabel, QMainWindow, QMessageBox, QTabWidget, QWidget

from kubsat_viewer import __version__
from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.app.export import export_summary_dialog
from kubsat_viewer.app.images import ImageLoader
from kubsat_viewer.app.runner import SourceRunner
from kubsat_viewer.app.settings import Settings
from kubsat_viewer.app.theme import apply_theme
from kubsat_viewer.core import i18n
from kubsat_viewer.core.i18n import tr
from kubsat_viewer.core.analysis import summarize
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from kubsat_viewer.modes import registry as modes
from kubsat_viewer.modes.base import ModeContext, ViewMode
from kubsat_viewer.sources.base import SourceOpenError

log = logging.getLogger(__name__)

APP_TITLE = "kubsat-viewer"


class MainWindow(QMainWindow):
    # The language changed: texts are set when widgets are built, so the owner of the
    # window replaces it with a new one (``rebuild``).
    rebuild_requested = Signal()

    def __init__(self, settings: Settings | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings if settings is not None else Settings()
        self.store = SessionStore()
        self.bridge = StoreBridge(self.store, self)
        self.runner = SourceRunner(self.bridge, self)
        self.images = ImageLoader(self.bridge, self)
        context = ModeContext(self.store, self.bridge, self.images, self.settings)

        self.tabs = QTabWidget()
        self.modes: dict[str, ViewMode] = {}
        for name, mode in modes.create_all(context):
            self.modes[name] = mode
            self.tabs.addTab(mode.widget, mode.title)
        self.setCentralWidget(self.tabs)
        self._build_menu()

        self.source_label = QLabel()
        self.count_label = QLabel()
        self.error_label = QLabel()
        status = self.statusBar()
        status.addWidget(self.source_label, 1)
        status.addPermanentWidget(self.count_label)
        status.addPermanentWidget(self.error_label)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(50)
        self._status_timer.timeout.connect(self.refresh_status)
        for signal in (
            self.bridge.item_added,
            self.bridge.item_removed,
            self.bridge.source_error,
            self.bridge.cleared,
        ):
            signal.connect(self._status_timer.start)
        self.runner.started.connect(self._on_source_started)
        self.runner.finished.connect(self.refresh_status)

        self.setWindowTitle(APP_TITLE)
        self.resize(1280, 800)
        if (geometry := self.settings.window_geometry) is not None:
            self.restoreGeometry(geometry)
        if (state := self.settings.window_state) is not None:
            self.restoreState(state)
        self.refresh_status()

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu(tr("&Файл"))
        open_action = QAction(tr("&Открыть папку…"), self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.open_folder_dialog)
        self.watch_action = QAction(tr("&Следить за папкой"), self)
        self.watch_action.setCheckable(True)
        self.watch_action.setChecked(True)
        self.watch_action.setToolTip(tr("Показывать новые и дописанные снимки по мере приёма"))
        self.watch_action.toggled.connect(self._on_watch_toggled)
        self.export_action = QAction(tr("&Экспорт сводки…"), self)
        self.export_action.triggered.connect(self.export_summary)
        quit_action = QAction(tr("В&ыход"), self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        menu.addAction(open_action)
        menu.addAction(self.watch_action)
        menu.addAction(self.export_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self._build_view_menu()
        about_action = QAction(tr("&О программе"), self)
        about_action.triggered.connect(self.show_about)
        self.menuBar().addMenu(tr("&Справка")).addAction(about_action)

    def _build_view_menu(self) -> None:
        menu = self.menuBar().addMenu(tr("&Вид"))
        self.theme_actions: dict[str, QAction] = {}
        self.language_actions: dict[str, QAction] = {}
        themes = menu.addMenu(tr("&Тема"))
        group = QActionGroup(self)
        names = {"system": tr("Системная"), "light": tr("Светлая"), "dark": tr("Тёмная")}
        for name, text in names.items():
            action = group.addAction(text)
            action.setCheckable(True)
            action.setChecked(name == self.settings.theme)
            action.triggered.connect(lambda _checked, n=name: self.set_theme(n))
            themes.addAction(action)
            self.theme_actions[name] = action
        languages = menu.addMenu(tr("&Язык"))
        group = QActionGroup(self)
        for code, text in i18n.LANGUAGES.items():
            action = group.addAction(text)
            action.setCheckable(True)
            action.setChecked(code == i18n.language())
            action.triggered.connect(lambda _checked, c=code: self.set_language(c))
            languages.addAction(action)
            self.language_actions[code] = action

    def set_theme(self, name: str) -> None:
        self.settings.theme = name
        self.settings.sync()
        apply_theme(name)

    def set_language(self, code: str) -> None:
        self.settings.language = code
        self.settings.sync()
        if code != i18n.language():
            self.rebuild_requested.emit()

    # --- actions -------------------------------------------------------------------------

    def about_text(self) -> str:
        return (
            f"<b>{APP_TITLE} {__version__}</b><br>"
            + tr("Просмотр данных со стенда кубсата: снимки камеры и ТМИ.")
            + "<br>"
            + tr("Хакатон ДПО «Кадры для космоса», НГУ.")
        )

    def show_about(self) -> None:
        QMessageBox.about(self, tr("О программе {app}").format(app=APP_TITLE), self.about_text())

    def open_path(self, path: Path, source: str = "folder", watch: bool | None = None) -> None:
        """Open a session. Raises ``KeyError`` or ``SourceOpenError``; the old session stays.

        ``watch=None`` takes the state of the "watch" menu item.
        """
        watch = self.watch_action.isChecked() if watch is None else watch
        self.runner.open(source, str(path), watch=watch)
        self.settings.last_folder = path
        self.watch_action.blockSignals(True)
        self.watch_action.setChecked(watch)
        self.watch_action.blockSignals(False)

    def _on_watch_toggled(self, checked: bool) -> None:
        if self.runner.uri is None or self.runner.source_name is None:
            return
        if not checked:
            self.runner.stop()
            self.runner.watch = False
            self.refresh_status()
            return
        try:
            self.open_path(Path(self.runner.uri), self.runner.source_name, watch=True)
        except (KeyError, SourceOpenError) as exc:
            log.error("Cannot reopen %s: %s", self.runner.uri, exc)
            QMessageBox.warning(
                self, tr("Слежение"), tr("Не удалось открыть заново:\n{exc}").format(exc=exc)
            )

    def open_folder_dialog(self) -> None:
        start = str(self.settings.last_folder or Path.home())
        folder = QFileDialog.getExistingDirectory(self, tr("Открыть папку сессии"), start)
        if not folder:
            return
        try:
            self.open_path(Path(folder))
        except (KeyError, SourceOpenError) as exc:
            log.error("Cannot open %s: %s", folder, exc)
            QMessageBox.warning(
                self,
                tr("Открыть папку"),
                tr("Не удалось открыть {folder}:\n{exc}").format(folder=folder, exc=exc),
            )

    def export_summary(self) -> Path | None:
        return export_summary_dialog(self, self.store, self.settings)

    # --- status --------------------------------------------------------------------------

    def _on_source_started(self, name: str, uri: str) -> None:
        self.setWindowTitle(f"{Path(uri).name} - {APP_TITLE}")
        self.refresh_status()

    def refresh_status(self) -> None:
        if self.runner.uri is None:
            self.source_label.setText(tr("Нет открытой сессии"))
        else:
            if self.runner.watching:
                state = tr("слежение")
            else:
                state = tr("загрузка…") if self.runner.is_running else tr("готово")
            self.source_label.setText(f"{self.runner.source_name}: {self.runner.uri} ({state})")
        count = self.store.count(DataKind.PHOTO)
        self.count_label.setText(tr("Снимков: {n}").format(n=summarize(self.store.photos()).total))
        self.export_action.setEnabled(count > 0)
        errors = self.store.errors
        self.error_label.setText(tr("Ошибок: {n}").format(n=len(errors)) if errors else "")
        self.error_label.setToolTip(
            "\n".join(f"{e.path or ''} {e.message}".strip() for e in errors[-20:])
        )

    # --- lifetime ------------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        self.runner.stop()
        self.images.shutdown()
        self.settings.window_geometry = self.saveGeometry()
        self.settings.window_state = self.saveState()
        self.settings.sync()
        super().closeEvent(event)


def rebuild(old: MainWindow) -> MainWindow:
    """A new window in the saved language, with the session, tab and place of ``old``."""
    i18n.set_language(old.settings.language)
    uri, source, watch = old.runner.uri, old.runner.source_name, old.runner.watch
    tab, geometry, maximized = old.tabs.currentIndex(), old.saveGeometry(), old.isMaximized()
    old.close()
    new = MainWindow(old.settings)
    new.restoreGeometry(geometry)
    new.tabs.setCurrentIndex(tab)
    if uri is not None and source is not None:
        try:
            new.open_path(Path(uri), source, watch=watch)
        except (KeyError, SourceOpenError) as exc:
            log.error("Cannot reopen %s: %s", uri, exc)
    if maximized:
        new.showMaximized()
    else:
        new.show()
    return new
