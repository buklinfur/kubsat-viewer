from __future__ import annotations

import csv
import json
from datetime import timedelta
from pathlib import Path

from kubsat_viewer.core.analysis import PHOTO_COLUMNS, csv_columns, export_csv, summarize
from kubsat_viewer.core.telemetry import Timeline
from tests.factories import T0, photo, telemetry_log, tmi_line


def test_summary() -> None:
    assert summarize([]) == summarize([])
    s = summarize([photo("a"), photo("b", complete=False), photo("c")])
    assert (s.total, s.complete, s.partial) == (3, 2, 1)


def test_summary_counts_a_photo_saved_in_two_formats_once() -> None:
    files = [photo("p_1.jpg"), photo("p_1.bin"), photo("p_2.bin", complete=False)]
    files += [photo("p_3.jpg", complete=False), photo("p_3.bin")]  # one whole file is enough
    s = summarize(files)
    assert (s.total, s.complete, s.partial) == (3, 2, 1)


def test_export_without_telemetry(tmp_path: Path) -> None:
    out = tmp_path / "s.csv"
    photos = [photo("a.jpg", file_time=T0), photo("b.jpg", complete=False, warnings=("x",))]
    export_csv(photos, Timeline(()), out)
    rows = list(csv.reader(out.open(encoding="utf-8-sig")))
    assert rows[0] == list(PHOTO_COLUMNS)
    assert rows[1] == ["a.jpg", T0.isoformat(), "file", "1.000", "1", ""]
    assert rows[2] == ["b.jpg", "", "", "0.500", "0", "x"]


def test_export_with_nearest_telemetry_of_each_type(tmp_path: Path) -> None:
    log = telemetry_log(
        tmi_line(T0 - timedelta(seconds=5), gyro=[1, 2, 3]),
        tmi_line(T0 + timedelta(seconds=100), gyro=[4, 5, 6]),
        tmi_line(T0 + timedelta(seconds=40), "TMI_11", poll_period=7),
    )
    timeline = Timeline([log])
    out = tmp_path / "s.csv"
    export_csv([photo("a.jpg", taken_at=T0)], timeline, out)
    rows = list(csv.DictReader(out.open(encoding="utf-8-sig")))
    assert list(rows[0]) == csv_columns(timeline)
    row = rows[0]
    assert row["time_source"] == "meta"
    assert (row["TMI_8_dt_s"], json.loads(row["TMI_8_data"])) == ("-5", {"gyro": [1, 2, 3]})
    assert (row["TMI_11_dt_s"], json.loads(row["TMI_11_data"])) == ("40", {"poll_period": 7})
    assert row["TMI_11_time"] == (T0 + timedelta(seconds=40)).isoformat()
