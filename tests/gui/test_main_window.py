"""Smoke tests: the window opens, a session loads, selecting a photo shows its metadata."""

from __future__ import annotations

import csv
import json
from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.images import FULL
from kubsat_viewer.core.analysis import TransferTotals
from kubsat_viewer.core.events import ItemAdded, ItemUpdated
from kubsat_viewer.core.models import DataKind, Photo, TransferInfo
from kubsat_viewer.sources import folder as folder_module
from kubsat_viewer.modes.photo import PhotoMode
from kubsat_viewer.modes.photo.model import IdRole, status_text
from kubsat_viewer.modes.photo.viewer import MAX_FIT_ZOOM, ImageView
from kubsat_viewer.modes.photo.panels import format_duration, format_transfer_totals
from kubsat_viewer.ui.main_window import MainWindow
from tests.factories import T0, write_stand_folder
from tests.factories import photo as make_photo
from tests.vc0706.conftest import make_jpeg
from vc0706 import MAGIC
from vc0706.testing import offsets_record


def photo_mode(window: MainWindow) -> PhotoMode:
    mode = window.modes["photo"]
    assert isinstance(mode, PhotoMode)
    return mode


def load(qtbot: QtBot, window: MainWindow, folder: Path) -> PhotoMode:
    with qtbot.waitSignal(window.runner.finished, timeout=5000):
        window.open_path(folder, watch=False)
    mode = photo_mode(window)
    qtbot.waitUntil(lambda: mode.model.rowCount() == window.store.count(DataKind.PHOTO) > 0)
    return mode


def test_window_opens_with_photo_tab(window: MainWindow) -> None:
    window.show()
    assert window.tabs.count() >= 1
    assert window.tabs.tabText(0) == "Фото"
    assert window.source_label.text() == "Нет открытой сессии"
    assert not window.export_action.isEnabled()


def test_sample_session_loads(qtbot: QtBot, window: MainWindow, sample_session: Path) -> None:
    mode = load(qtbot, window, sample_session)
    assert mode.model.rowCount() == 14
    qtbot.waitUntil(lambda: "Снимков: 14" in mode.summary_panel.label.text())
    assert "частичных: 2" in mode.summary_panel.label.text()
    assert mode.summary_panel.table.rowCount() == 4
    transfer = mode.summary_panel.transfer_label.text()
    assert transfer.startswith("Передача: 5 сн. · ") and " Б/с · повторов " in transfer
    qtbot.waitUntil(lambda: window.count_label.text() == "Снимков: 14")
    assert "готово" in window.source_label.text()
    assert window.settings.last_folder == sample_session


def test_selecting_photo_shows_metadata_and_image(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    mode = load(qtbot, window, sample_session)
    assert mode.select("photos/img_0009.jpg")
    rows = mode.meta_panel.rows()
    assert rows["Снимок"]["Цель"] == "nebula_2"
    assert rows["Позиция"]["Широта"] != "—"
    assert rows["Дополнительно"]["radio.rssi"] == "-97"
    qtbot.waitUntil(lambda: mode.viewer.has_image, timeout=5000)

    assert mode.select("img_0001.jpg")  # contract v2
    transfer = mode.meta_panel.rows()["Передача"]
    assert transfer["Скорость, Б/с"] != "—" and transfer["Доля повторов"].endswith("%")
    assert transfer["Длительность"].endswith(" с")

    assert mode.select("img_0005.jpg")  # broken JSON
    assert mode.meta_panel.rows()["Предупреждения"]["1"].startswith("metadata ignored")

    assert mode.select("photos/img_0007.jpg")  # truncated
    assert mode.meta_panel.rows()["Снимок"]["Статус"].startswith("частичный")
    qtbot.waitUntil(lambda: window.images.cached("photos/img_0007.jpg", FULL) is not None)


def test_vc0706_frames_show_image_and_transfer_map(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    mode = load(qtbot, window, sample_session)
    window.show()

    assert mode.select("photos/img_0012.vc0706")  # complete stream
    qtbot.waitUntil(lambda: mode.viewer.has_image, timeout=5000)
    assert mode.chunk_bar.isHidden()
    assert mode.meta_panel.rows()["Снимок"]["Статус"] == "полный · ⚠ 2"

    assert mode.select("photos/img_0013.vc0706")  # cut at ~60 %
    assert not mode.chunk_bar.isHidden()
    text = mode.chunk_bar.label.text()
    assert text.startswith("Принято 6") and "из" in text and "байт" in text
    assert mode.meta_panel.rows()["Снимок"]["Статус"].startswith("приём… 6")  # no finished_at
    qtbot.waitUntil(lambda: window.images.cached("photos/img_0013.vc0706", FULL) is not None)


def test_target_filter(qtbot: QtBot, window: MainWindow, sample_session: Path) -> None:
    mode = load(qtbot, window, sample_session)
    qtbot.waitUntil(lambda: mode.target_combo.count() == 5)
    mode.target_combo.setCurrentText("nebula_1")
    assert mode.proxy.rowCount() == 4  # 0, 4, 8, 12
    mode.target_combo.setCurrentIndex(0)
    assert mode.proxy.rowCount() == 14


def test_export_csv(
    qtbot: QtBot,
    window: MainWindow,
    sample_session: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    load(qtbot, window, sample_session)
    out = tmp_path / "out.csv"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "CSV (*.csv)"))
    )
    assert window.export_summary() == out
    with out.open(encoding="utf-8-sig", newline="") as fh:
        assert len(list(csv.DictReader(fh))) == 14


def test_transfer_totals_line() -> None:
    assert format_transfer_totals(TransferTotals(0, 0, 0.0, None, None)) == (
        "Передача: нет данных о времени"
    )
    line = format_transfer_totals(TransferTotals(3, 61440, 1024.0, 60.0, 0.065))
    assert line == "Передача: 3 сн. · 61 440 байт за 17 мин 4 с · 60 Б/с · повторов 6%"
    assert format_duration(3725) == "1 ч 2 мин 5 с" and format_duration(9.4) == "9 с"


def test_watched_photo_grows_in_the_window(
    qtbot: QtBot, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_module, "POLL_INTERVAL", 0.02)
    jpeg = make_jpeg(7, (320, 240))
    chunks = [jpeg[o : o + 64] for o in range(0, len(jpeg), 64)]
    transfer = {"bytes_expected": len(jpeg), "started_at": "2026-12-04T10:00:00+07:00"}
    (tmp_path / "0001.json").write_text(json.dumps({"transfer": transfer}), encoding="utf-8")
    data = tmp_path / "0001.vc0706"
    data.write_bytes(MAGIC + b"".join(offsets_record(i * 64, c) for i, c in enumerate(chunks[:40])))
    window.show()
    window.open_path(tmp_path)  # watching is the default
    assert window.watch_action.isChecked()
    mode = photo_mode(window)
    qtbot.waitUntil(lambda: mode.model.rowCount() == 1, timeout=5000)
    qtbot.waitUntil(lambda: "слежение" in window.source_label.text())
    assert mode.select("0001.vc0706")
    qtbot.waitUntil(lambda: mode.viewer.has_image, timeout=5000)
    assert mode.meta_panel.rows()["Снимок"]["Статус"].startswith("приём… ")
    mode.viewer.zoom_by(2.0)
    zoom = mode.viewer.zoom

    def current() -> Photo:
        photo = mode.current_photo
        assert photo is not None
        return photo

    first_share = current().completeness or 0.0
    with data.open("ab") as fh:
        fh.write(b"".join(offsets_record(i * 64, c) for i, c in enumerate(chunks) if i >= 40))
    qtbot.waitUntil(lambda: current().is_complete, timeout=5000)
    assert first_share < 1.0
    qtbot.waitUntil(lambda: window.images.cached("0001.vc0706", FULL) is not None, timeout=5000)
    assert mode.viewer.has_image and mode.viewer.zoom == zoom  # zoom kept
    assert mode.current_photo is not None and mode.current_photo.id == "0001.vc0706"
    assert mode.chunk_bar.isHidden()

    window.watch_action.setChecked(False)  # stops the source, keeps the session
    qtbot.waitUntil(lambda: "готово" in window.source_label.text())
    assert window.store.count(DataKind.PHOTO) == 1 and not window.runner.is_running


def test_follow_new_photo(
    qtbot: QtBot, window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_module, "POLL_INTERVAL", 0.02)
    (tmp_path / "a.jpg").write_bytes(make_jpeg(1))
    window.open_path(tmp_path, watch=True)
    mode = photo_mode(window)
    qtbot.waitUntil(lambda: mode.model.rowCount() == 1, timeout=5000)
    assert mode.current_photo is None and not mode.follow_new.isChecked()
    mode.follow_new.setChecked(True)
    (tmp_path / "b.jpg").write_bytes(make_jpeg(2))
    qtbot.waitUntil(lambda: mode.current_photo is not None, timeout=5000)
    assert mode.current_photo is not None and mode.current_photo.id == "b.jpg"


def test_update_that_moves_a_row_keeps_the_selection(qtbot: QtBot, window: MainWindow) -> None:
    early, late = T0, T0 + timedelta(hours=1)
    emit = window.bridge.emitter()
    emit(ItemAdded(make_photo("a.jpg", taken_at=early)))
    emit(ItemAdded(make_photo("b.jpg", taken_at=late)))
    mode = photo_mode(window)
    qtbot.waitUntil(lambda: mode.model.rowCount() == 2)
    assert mode.select("a.jpg") and mode.model.row_of("a.jpg") == 0
    emit(ItemUpdated(make_photo("a.jpg", taken_at=late + timedelta(hours=1), target="moon")))
    qtbot.waitUntil(lambda: mode.model.row_of("a.jpg") == 1)
    assert mode.current_photo is not None and mode.current_photo.meta.target == "moon"
    assert mode.list_view.currentIndex().data(IdRole) == "a.jpg"


def test_status_text_of_a_frame_being_received() -> None:
    receiving = TransferInfo(bytes_expected=100, started_at=T0)
    p = make_photo("r.vc0706", complete=False, transfer=receiving)
    assert status_text(p) == "приём… 50%"
    done = TransferInfo(bytes_expected=100, started_at=T0, finished_at=T0)
    assert status_text(make_photo("d.vc0706", complete=False, transfer=done)) == "частичный 50%"
    assert status_text(make_photo("ok.jpg", transfer=receiving)) == "полный"


def test_stand_folder_shows_every_file(qtbot: QtBot, window: MainWindow, tmp_path: Path) -> None:
    mode = load(qtbot, window, write_stand_folder(tmp_path))
    window.show()
    ids = [mode.model.index(r).data(IdRole) for r in range(mode.model.rowCount())]
    assert ids == [
        "photo_1.jpg",
        "photo_2.jpg",
        "photo_3.jpg",
        "photo_4.bin",
        "photo_5.bin",
        "photo_6.bin",
        "photo_10.jpg",
    ]
    status = {p.id: status_text(p) for p in window.store.items(DataKind.PHOTO)}
    assert status["photo_3.jpg"] == "полный"
    assert status["photo_5.bin"].startswith("частичный · 4,0 КБ")
    assert status["photo_4.bin"].startswith("без данных · 256 Б")
    assert status["photo_6.bin"].startswith("пустой")

    assert mode.select("photo_5.bin")  # cut 320x240 frame: drawn as far as it goes
    qtbot.waitUntil(lambda: window.images.cached("photo_5.bin", FULL) is not None)
    image = window.images.cached("photo_5.bin", FULL)
    assert image is not None and image.width() == 320

    assert mode.select("photo_4.bin")  # header only: a message, not an error
    qtbot.waitUntil(lambda: window.images.failure("photo_4.bin", FULL) is not None)
    qtbot.waitUntil(lambda: "данных изображения" in mode.viewer._message.toPlainText())
    assert mode.chunk_bar.label.text().startswith("Принято 256 байт")


def test_small_frame_is_enlarged_at_most_four_times(qtbot: QtBot) -> None:
    view = ImageView()
    qtbot.addWidget(view)
    view.resize(1600, 1200)
    view.show()
    view.set_image(QImage(160, 120, QImage.Format.Format_RGB888))
    assert view.is_fit and view.zoom == MAX_FIT_ZOOM
