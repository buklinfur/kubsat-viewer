from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path

from kubsat_viewer.core.analysis import CSV_COLUMNS, export_csv, summarize
from kubsat_viewer.core.models import Position, SensorData
from tests.factories import T0, photo


def test_summary_of_nothing() -> None:
    s = summarize([])
    assert (s.total, s.complete, s.partial, s.with_position, s.targets) == (0, 0, 0, 0, 0)


def test_summary_counts() -> None:
    p1 = Position(1.0, 2.0)
    p2 = Position(3.0, 4.0, 500.0)
    photos = [
        photo("a", target="moon", position=p1),
        photo("b", target="moon", position=p2, complete=False),
        photo("c", target="earth", sensors=SensorData(wheel_rpm=5.0)),
        photo("d"),
    ]
    s = summarize(photos)
    assert s.total == 4
    assert s.complete == 3
    assert s.partial == 1
    assert s.with_position == 2
    assert s.without_telemetry == 1
    assert s.without_target == 1
    assert s.targets == 2
    assert [t.target for t in s.by_target] == ["earth", "moon"]
    moon = s.by_target[1]
    assert (moon.photos, moon.complete, moon.positions) == (2, 1, (p1, p2))
    assert s.by_target[0].positions == ()


def test_export_csv(tmp_path: Path) -> None:
    photos = [
        photo(
            "photos/a.jpg",
            taken_at=T0 + timedelta(hours=1),
            target="луна",
            position=Position(54.84, 83.09, 520000.0),
            sensors=SensorData((0.1, 0.9, 0.4), 1200.0, 2),
            warnings=("w1", "w2"),
        ),
        photo("b.jpg", complete=False),
    ]
    out = tmp_path / "summary.csv"
    export_csv(photos, out)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM for Excel
    with out.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0]) == list(CSV_COLUMNS)
    first, second = rows
    assert first["id"] == "photos/a.jpg"
    assert first["target"] == "луна"
    assert first["taken_at"] == "2026-12-04T04:00:00+00:00"
    assert (first["lat"], first["lon"], first["alt_m"]) == ("54.84", "83.09", "520000.0")
    assert first["sun_vector"] == "0.1 0.9 0.4"
    assert first["orientation_no"] == "2"
    assert first["is_complete"] == "1"
    assert first["warnings"] == "w1; w2"
    assert second["lat"] == "" and second["is_complete"] == "0"
    assert second["completeness"] == "0.500"
