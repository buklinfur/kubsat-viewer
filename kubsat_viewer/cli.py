"""Command-line entry point: parses arguments, sets up logging and runs the GUI.

Invariants: returns codes only from ``exit_codes``; nothing escapes ``main`` as an
exception. Qt is imported only after argument parsing, so ``--help`` and ``--version``
work without a display.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from kubsat_viewer import __version__, exit_codes
from kubsat_viewer.logging_setup import setup_logging
from kubsat_viewer.sources import registry as sources
from kubsat_viewer.sources.base import SourceOpenError

log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kubsat-viewer",
        description="Viewer for CubeSat stand data: photos with telemetry.",
    )
    parser.add_argument("path", nargs="?", type=Path, help="session folder to open")
    parser.add_argument(
        "--source",
        default="folder",
        choices=sources.available(),
        help="source type (default: folder)",
    )
    parser.add_argument(
        "--no-watch",
        dest="watch",
        action="store_false",
        help="load the session once instead of following new and growing files",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="log to the console too")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def run_gui(path: Path | None, source: str, watch: bool = True) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from kubsat_viewer.app.icon import app_icon, set_windows_app_id
    from kubsat_viewer.app.settings import Settings
    from kubsat_viewer.app.theme import apply_theme
    from kubsat_viewer.core.i18n import set_language
    from kubsat_viewer.ui.main_window import MainWindow, rebuild

    set_windows_app_id()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("kubsat-viewer")
    app.setOrganizationName("kubsat-viewer")
    QApplication.setWindowIcon(app_icon())
    settings = Settings()
    apply_theme(settings.theme)
    set_language(settings.language)
    window = MainWindow(settings)

    def on_rebuild() -> None:
        nonlocal window
        window = rebuild(window)
        window.rebuild_requested.connect(later)

    def later() -> None:
        # Out of the old window's menu handler: replacing the window deletes it.
        QTimer.singleShot(0, on_rebuild)

    window.rebuild_requested.connect(later)
    if path is not None:
        try:
            window.open_path(path, source, watch=watch)
        except SourceOpenError as exc:
            log.error("Cannot open %s: %s", path, exc)
            return exit_codes.ERR_SOURCE
    window.show()
    code = app.exec()
    return exit_codes.SUCCESS if code == 0 else exit_codes.ERR_RUNTIME


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse exits with 0 for --help/--version and 2 for usage errors.
        return exit_codes.SUCCESS if exc.code in (0, None) else exit_codes.ERR_INVALID_INPUT

    log_path = setup_logging(verbose=args.verbose)
    log.info("kubsat-viewer %s started, log file: %s", __version__, log_path)

    path: Path | None = args.path
    if path is not None and not path.is_dir():
        log.error("Not a folder: %s", path)
        return exit_codes.ERR_INVALID_INPUT
    try:
        return run_gui(path, args.source, args.watch)
    except ImportError as exc:
        log.error("Qt is not available: %s", exc)
        return exit_codes.ERR_RUNTIME
    except Exception:
        log.exception("Unexpected error")
        return exit_codes.ERR_UNKNOWN
