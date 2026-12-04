"""Main window: menu, one tab per registered view mode, status bar.

Invariants: the window owns the session objects (store, bridge, runner, image loader) and
knows modes and sources only through their registries. Closing the window stops the
source and waits for background decoding before Qt objects are destroyed.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import QFileDialog, QLabel, QMainWindow, QMessageBox, QTabWidget, QWidget

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.app.export import export_summary_dialog
from kubsat_viewer.app.images import ImageLoader
from kubsat_viewer.app.runner import SourceRunner
from kubsat_viewer.app.settings import Settings
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from kubsat_viewer.modes import registry as modes
from kubsat_viewer.modes.base import ModeContext, ViewMode
from kubsat_viewer.sources.base import SourceOpenError

log = logging.getLogger(__name__)

APP_TITLE = "kubsat-viewer"


class MainWindow(QMainWindow):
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
        menu = self.menuBar().addMenu("&Файл")
        open_action = QAction("&Открыть папку…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self.open_folder_dialog)
        self.export_action = QAction("&Экспорт сводки…", self)
        self.export_action.triggered.connect(self.export_summary)
        quit_action = QAction("В&ыход", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        menu.addAction(open_action)
        menu.addAction(self.export_action)
        menu.addSeparator()
        menu.addAction(quit_action)

    # --- actions -------------------------------------------------------------------------

    def open_path(self, path: Path, source: str = "folder") -> None:
        """Open a session. Raises ``KeyError`` or ``SourceOpenError``; the old session stays."""
        self.runner.open(source, str(path))
        self.settings.last_folder = path

    def open_folder_dialog(self) -> None:
        start = str(self.settings.last_folder or Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Открыть папку сессии", start)
        if not folder:
            return
        try:
            self.open_path(Path(folder))
        except (KeyError, SourceOpenError) as exc:
            log.error("Cannot open %s: %s", folder, exc)
            QMessageBox.warning(self, "Открыть папку", f"Не удалось открыть {folder}:\n{exc}")

    def export_summary(self) -> Path | None:
        return export_summary_dialog(self, self.store, self.settings)

    # --- status --------------------------------------------------------------------------

    def _on_source_started(self, name: str, uri: str) -> None:
        self.setWindowTitle(f"{Path(uri).name} — {APP_TITLE}")
        self.refresh_status()

    def refresh_status(self) -> None:
        if self.runner.uri is None:
            self.source_label.setText("Нет открытой сессии")
        else:
            state = "загрузка…" if self.runner.is_running else "готово"
            self.source_label.setText(f"{self.runner.source_name}: {self.runner.uri} ({state})")
        count = self.store.count(DataKind.PHOTO)
        self.count_label.setText(f"Снимков: {count}")
        self.export_action.setEnabled(count > 0)
        errors = self.store.errors
        self.error_label.setText(f"Ошибок: {len(errors)}" if errors else "")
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
