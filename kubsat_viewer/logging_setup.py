"""Logging configuration for the whole application.

Invariants: the log file always lives in ``platformdirs.user_log_dir("kubsat-viewer")``;
console output is enabled only in verbose mode. Calling ``setup_logging`` twice replaces
the handlers installed by the previous call instead of duplicating them.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

import platformdirs

APP_NAME = "kubsat-viewer"
LOG_FILE_NAME = "kubsat-viewer.log"
_FORMAT = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"
_MARKER = "_kubsat_viewer_handler"


def log_dir() -> Path:
    """Return the per-user log directory (not created)."""
    return Path(platformdirs.user_log_dir(APP_NAME, appauthor=False))


def setup_logging(verbose: bool = False, directory: Path | None = None) -> Path | None:
    """Install file (and, if ``verbose``, console) handlers on the root logger.

    Returns the log file path, or ``None`` if the file could not be opened; logging
    problems must never prevent the viewer from starting.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MARKER, False):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(logging.DEBUG)
    formatter = logging.Formatter(_FORMAT)

    log_path: Path | None = None
    try:
        target = (directory or log_dir()) / LOG_FILE_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            target, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    except OSError:
        pass  # no file log; console (if verbose) still works
    else:
        log_path = target
        file_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
        file_handler.setFormatter(formatter)
        setattr(file_handler, _MARKER, True)
        root.addHandler(file_handler)

    if verbose:
        console = logging.StreamHandler()
        console.setLevel(logging.DEBUG)
        console.setFormatter(formatter)
        setattr(console, _MARKER, True)
        root.addHandler(console)
    return log_path
