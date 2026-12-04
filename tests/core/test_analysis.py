from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path

import pytest

from kubsat_viewer.core.analysis import (
    CSV_COLUMNS,
    TransferTotals,
    export_csv,
    received_bytes,
    summarize,
    transfer_rate,
)
from kubsat_viewer.core.models import Position, SensorData, TransferInfo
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
    for column in ("transfer_started_at", "transfer_s", "bytes_per_s", "retry_ratio"):
        assert first[column] == "" and second[column] == ""  # unknown, not zero


def timed(
    seconds: float | None, *, size: int = 6000, sent: int | None = None, retried: int | None = None
) -> TransferInfo:
    return TransferInfo(
        bytes_expected=size,
        started_at=T0,
        finished_at=T0 + timedelta(seconds=seconds) if seconds is not None else None,
        chunks_sent=sent,
        chunks_retried=retried,
    )


def test_received_bytes_prefers_chunk_map_clipped_to_expected() -> None:
    assert received_bytes(photo(transfer=timed(100), chunk_map=((0, 100), (200, 6010)))) == 5910
    assert received_bytes(photo(transfer=timed(100), chunk_map=((0, 6003),))) == 6000
    assert received_bytes(photo(transfer=TransferInfo(100, 40))) == 40
    assert received_bytes(photo()) is None


def test_transfer_rate_uses_received_bytes() -> None:
    full = photo(transfer=timed(100), chunk_map=((0, 6000),))
    assert transfer_rate(full) == 60.0
    gave_up = photo(transfer=timed(100), chunk_map=((0, 3000),), complete=False)
    assert transfer_rate(gave_up) == 30.0  # not bytes_expected / time
    assert transfer_rate(photo(transfer=timed(None), chunk_map=((0, 10),))) is None  # running
    assert transfer_rate(photo(transfer=timed(0), chunk_map=((0, 10),))) is None
    assert transfer_rate(photo(chunk_map=((0, 10),))) is None  # no timing at all


def test_transfer_totals_are_weighted_and_skip_unknowns() -> None:
    photos = [
        photo("a", transfer=timed(100, sent=100, retried=10), chunk_map=((0, 6000),)),
        photo("b", transfer=timed(300, size=3000, sent=50, retried=0), chunk_map=((0, 3000),)),
        photo("c", transfer=timed(None), chunk_map=((0, 500),), complete=False),  # running
        photo("d", chunk_map=((0, 9999),)),  # version 1 metadata
        photo("e"),
    ]
    t = summarize(photos).transfer
    assert (t.photos, t.bytes, t.seconds) == (2, 9000, 400.0)
    assert t.rate == pytest.approx(9000 / 400)  # not the mean of 60 and 10
    assert t.retry_ratio == pytest.approx(10 / 150)


def test_transfer_totals_without_any_timing() -> None:
    assert summarize([photo(), photo("b")]).transfer == TransferTotals(0, 0, 0.0, None, None)


def test_export_csv_transfer_columns(tmp_path: Path) -> None:
    p = photo("a.jpg", transfer=timed(225, sent=192, retried=11), chunk_map=((0, 6000),))
    out = tmp_path / "s.csv"
    export_csv([p], out)
    with out.open(encoding="utf-8-sig", newline="") as fh:
        row = next(csv.DictReader(fh))
    assert row["transfer_started_at"] == "2026-12-04T03:00:00+00:00"
    assert row["transfer_finished_at"] == "2026-12-04T03:03:45+00:00"
    assert (row["chunks_sent"], row["chunks_retried"]) == ("192", "11")
    assert (row["transfer_s"], row["bytes_per_s"], row["retry_ratio"]) == ("225.0", "26.7", "0.057")
