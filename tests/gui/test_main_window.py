"""Smoke tests: the window opens, a session loads, selecting a photo shows its metadata."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.images import FULL
from kubsat_viewer.core.analysis import TransferTotals
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.modes.photo import PhotoMode
from kubsat_viewer.modes.photo.panels import format_duration, format_transfer_totals
from kubsat_viewer.ui.main_window import MainWindow


def photo_mode(window: MainWindow) -> PhotoMode:
    mode = window.modes["photo"]
    assert isinstance(mode, PhotoMode)
    return mode


def load(qtbot: QtBot, window: MainWindow, folder: Path) -> PhotoMode:
    with qtbot.waitSignal(window.runner.finished, timeout=5000):
        window.open_path(folder)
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
    assert mode.meta_panel.rows()["Снимок"]["Статус"].startswith("частичный 6")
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
