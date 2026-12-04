"""Interactive CSV export of the session photos, shared by the menu and the photo mode.

Invariants: exports every photo in the store (filters in views do not apply); write errors
are reported to the user, never raised.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from kubsat_viewer.app.settings import Settings
from kubsat_viewer.core.analysis import export_csv
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore

log = logging.getLogger(__name__)


def export_summary_dialog(parent: QWidget, store: SessionStore, settings: Settings) -> Path | None:
    folder = settings.last_folder
    start = str(folder / "summary.csv") if folder else "summary.csv"
    name, _ = QFileDialog.getSaveFileName(parent, "Экспорт сводки", start, "CSV (*.csv)")
    if not name:
        return None
    path = Path(name)
    try:
        export_csv(store.items(DataKind.PHOTO), path)
    except OSError as exc:
        log.error("CSV export to %s failed: %s", path, exc)
        QMessageBox.warning(parent, "Экспорт сводки", f"Не удалось записать {path}:\n{exc}")
        return None
    log.info("Exported %d photos to %s", store.count(DataKind.PHOTO), path)
    return path
