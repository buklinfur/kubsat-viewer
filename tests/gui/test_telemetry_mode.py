"""Telemetry tab: fields from the records, default period of the photos, whole record."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import pyqtgraph as pg
from pytestqt.qtbot import QtBot

from kubsat_viewer.modes.telemetry import TelemetryMode
from kubsat_viewer.ui.main_window import MainWindow
from tests.factories import T0, tmi_line
from tests.gui.test_main_window import load
from tests.vc0706.conftest import make_jpeg


def telemetry_mode(window: MainWindow) -> TelemetryMode:
    mode = window.modes["telemetry"]
    assert isinstance(mode, TelemetryMode)
    return mode


def test_tab_is_registered(window: MainWindow) -> None:
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == [
        "Фото",
        "Телеметрия",
        "Анализ объектов",
    ]
    assert telemetry_mode(window).info.text().startswith("В папке нет ТМИ")


def test_sample_session_plots_default_field_over_the_photo_period(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    load(qtbot, window, sample_session)
    mode = telemetry_mode(window)
    qtbot.waitUntil(lambda: mode.checked() != [])
    assert mode.checked() == [("TMI_8", f"sun_vector[{i}]") for i in range(3)]
    top = [mode.tree.topLevelItem(i) for i in range(mode.tree.topLevelItemCount())]
    assert [t.text(0) for t in top if t is not None] == ["TMI_11", "TMI_8"]
    plot = mode.plots.getItem(0, 0)
    assert isinstance(plot, pg.PlotItem) and len(plot.listDataItems()) == 3

    lo, hi = mode.period() or (0.0, 0.0)
    marks = [t for t, _name, _approx in mode.photo_marks()]
    assert lo < min(marks) and max(marks) < hi
    span = mode.timeline.span
    assert span is not None
    whole = (span[0].timestamp(), span[1].timestamp())
    assert (lo, hi) != whole
    mode.whole.setChecked(True)
    assert mode.period() == whole
    assert "записей ТМИ: " in mode.info.text()


def test_checked_fields_survive_a_refresh(
    qtbot: QtBot, window: MainWindow, sample_session: Path
) -> None:
    load(qtbot, window, sample_session)
    mode = telemetry_mode(window)
    qtbot.waitUntil(lambda: mode.checked() != [])
    wanted = {("TMI_11", "bdm_ang_rate[0]"), ("TMI_8", "gyro[2]"), ("TMI_8", "crc16")}
    mode.set_checked(wanted)
    assert set(mode.checked()) == wanted
    assert sum(isinstance(i, pg.PlotItem) for i in mode.plots.ci.items) == 3
    mode._logs = []  # as if a log changed: everything is derived again
    mode.refresh()
    assert set(mode.checked()) == wanted


def test_unrelated_telemetry_says_so(qtbot: QtBot, window: MainWindow, tmp_path: Path) -> None:
    (tmp_path / "photo_1.jpg").write_bytes(make_jpeg(1))
    os.utime(tmp_path / "photo_1.jpg", (T0.timestamp(), T0.timestamp()))
    far = T0 - timedelta(days=1)
    lines = [tmi_line(far + timedelta(seconds=s), gyro=[s, 0, 0]) for s in range(0, 30, 3)]
    (tmp_path / "telemetry.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    load(qtbot, window, tmp_path)
    mode = telemetry_mode(window)
    qtbot.waitUntil(lambda: "в период снимков ТМИ нет" in mode.info.text())
    assert mode.photo_marks() == [(T0.timestamp(), "photo_1.jpg", True)]  # file time: ≈
    mode.whole.setChecked(True)
    assert "записей ТМИ: 10" in mode.info.text()
