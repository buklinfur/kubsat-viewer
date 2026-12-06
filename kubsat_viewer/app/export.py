"""Interactive CSV export of the session photos with their nearest telemetry.

Invariants: exports every photo in the store (filters in views do not apply); write errors
are reported to the user, never raised.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from kubsat_viewer.core.i18n import tr
from kubsat_viewer.app.settings import Settings
from kubsat_viewer.core.analysis import export_csv
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from kubsat_viewer.core.telemetry import Timeline

log = logging.getLogger(__name__)


def export_summary_dialog(parent: QWidget, store: SessionStore, settings: Settings) -> Path | None:
    folder = settings.last_folder
    start = str(folder / "summary.csv") if folder else "summary.csv"
    name, _ = QFileDialog.getSaveFileName(parent, tr("Экспорт сводки"), start, "CSV (*.csv)")
    if not name:
        return None
    path = Path(name)
    try:
        export_csv(store.photos(), Timeline(store.telemetry_logs()), path)
    except OSError as exc:
        log.error("CSV export to %s failed: %s", path, exc)
        QMessageBox.warning(
            parent,
            tr("Экспорт сводки"),
            tr("Не удалось записать {path}:\n{exc}").format(path=path, exc=exc),
        )
        return None
    log.info("Exported %d photos to %s", store.count(DataKind.PHOTO), path)
    return path
