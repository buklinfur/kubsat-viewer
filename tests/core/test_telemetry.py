from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from kubsat_viewer.core.telemetry import EPOCH, Timeline, field_of, leaves, name_time, parse_log
from tests.factories import T0, photo, telemetry_log, tmi_line

S = timedelta(seconds=1)


def test_real_line_parses_and_time_is_utc() -> None:
    line = (
        '{"timestamp":4005362059,"type":"TMI_8","data":{"sun_vector":[-0.13,-0.304,0.944],'
        '"dsg_gyro":[[0,0,0],[25,0,-11]],"mag":[0,0,0],"crc16":17989}}'
    )
    records, warnings = parse_log(line.encode() + b"\n")
    assert warnings == ()
    (r,) = records
    assert r.time == datetime(2026, 12, 4, 8, 34, 19, tzinfo=timezone.utc)
    assert r.type == "TMI_8"
    assert list(r.data) == ["sun_vector", "dsg_gyro", "mag", "crc16"]  # file order kept
    assert r.data["dsg_gyro"] == ((0, 0, 0), (25, 0, -11))


def test_data_is_read_only() -> None:
    (r,), _ = parse_log(tmi_line(T0, a={"b": [1]}).encode())
    with pytest.raises(TypeError):
        r.data["x"] = 1  # type: ignore[index]
    assert r.data["a"]["b"] == (1,)  # type: ignore[index]


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("{", "invalid JSON"),
        ("[1]", "not a JSON object"),
        ('{"type": "A", "data": {}}', "timestamp is not a number"),
        ('{"timestamp": true, "type": "A", "data": {}}', "timestamp is not a number"),
        ('{"timestamp": 1, "data": {}}', "type is not a string"),
        ('{"timestamp": 1, "type": "A", "data": [1]}', "data is not an object"),
        ('{"timestamp": 1e300, "type": "A", "data": {}}', "timestamp out of range: 1e+300"),
    ],
)
def test_bad_line_is_skipped_with_warning(line: str, problem: str) -> None:
    good = tmi_line(T0)
    records, warnings = parse_log(f"{good}\n{line}\n\n{good}\n".encode())
    assert len(records) == 2
    assert warnings == (f"line 2: {problem}",)


def test_unfinished_last_line_is_silent_but_finished_one_warns() -> None:
    text = tmi_line(T0) + '\n{"timestamp": 400'
    assert parse_log(text.encode())[1] == ()
    assert parse_log((text + "\n").encode())[1] == ("line 2: invalid JSON",)


def test_unknown_type_and_extra_envelope_fields_are_accepted() -> None:
    line = json.dumps({"timestamp": 0, "type": "BRK_1", "data": {"x": 1}, "seq": 5})
    (r,), warnings = parse_log(line.encode())
    assert (r.time, r.type, dict(r.data), warnings) == (EPOCH, "BRK_1", {"x": 1}, ())


def test_leaves_and_fields() -> None:
    (r,), _ = parse_log(
        tmi_line(T0, gyro=[1, 2], dsg=[[3], [4.5]], ok=True, name="x", obj={"a": 6}).encode()
    )
    assert list(leaves(r.data)) == [
        ("gyro[0]", 1.0),
        ("gyro[1]", 2.0),
        ("dsg[0][0]", 3.0),
        ("dsg[1][0]", 4.5),
        ("obj.a", 6.0),
    ]
    assert [field_of(p) for p, _ in leaves(r.data)] == ["gyro", "gyro", "dsg", "dsg", "obj"]


def test_nearest_of_each_type_with_signed_offset() -> None:
    timeline = Timeline(
        [
            telemetry_log(
                tmi_line(T0 - 10 * S, v=1),
                tmi_line(T0 + 4 * S, v=2),
                tmi_line(T0 + 3600 * S, "TMI_11", w=3),
                tmi_line(T0 + 1 * S, "PHOTO", name="photo_1.jpg"),
            )
        ]
    )
    assert timeline.types == ("TMI_11", "TMI_8")  # PHOTO is a link, not telemetry
    nearest = timeline.nearest(T0)
    assert [
        (n.record.type, n.record.data["v" if n.record.type == "TMI_8" else "w"]) for n in nearest
    ] == [
        ("TMI_11", 3),
        ("TMI_8", 2),
    ]
    assert [n.offset_s for n in nearest] == [3600.0, 4.0]
    assert timeline.span == (T0 - 10 * S, T0 + 3600 * S)


def test_empty_timeline() -> None:
    timeline = Timeline(())
    assert timeline.types == () and timeline.span is None and timeline.nearest(T0) == []


def test_logs_are_merged_by_time_without_duplicates() -> None:
    a = telemetry_log(tmi_line(T0 + 2 * S, v=2), tmi_line(T0, v=0), item_id="a.jsonl")
    b = telemetry_log(tmi_line(T0, v=0), tmi_line(T0 + 1 * S, v=1), item_id="b.jsonl")
    timeline = Timeline([a, b])
    assert [r.data["v"] for r in timeline.of_type("TMI_8")] == [0, 1, 2]
    same_second = Timeline([telemetry_log(tmi_line(T0, v=1), tmi_line(T0, v=2))])
    assert [r.data["v"] for r in same_second.of_type("TMI_8")] == [1, 2]
    xs, ys = timeline.series("TMI_8")["v"]
    assert ys == [0.0, 1.0, 2.0] and xs[1] - xs[0] == 1.0


def test_series_keeps_each_leaf_where_it_exists() -> None:
    timeline = Timeline([telemetry_log(tmi_line(T0, a=[1, 2]), tmi_line(T0 + S, a=[3], b=4))])
    series = timeline.series("TMI_8")
    assert list(series) == ["a[0]", "a[1]", "b"]
    assert series["a[0]"][1] == [1.0, 3.0] and series["a[1]"][1] == [2.0]


def test_photo_time_prefers_photo_record_then_json_then_file() -> None:
    timeline = Timeline(
        [
            telemetry_log(
                tmi_line(T0, "PHOTO", name="C:\\stand\\Photo_1.JPG"),
                tmi_line(T0 + S, "PHOTO", name="photo_2"),
            )
        ]
    )
    late = T0 + 600 * S
    one = photo("photo_1.jpg", taken_at=late, file_time=late)
    assert timeline.photo_time(one) == timeline.photo_time(replace(one, file_time=None))
    when = timeline.photo_time(one)
    assert when is not None and (when.time, when.source, when.approximate) == (T0, "tmi", False)
    when = timeline.photo_time(photo("photo_2.bin"))
    assert when is not None and when.time == T0 + S
    when = timeline.photo_time(photo("photo_3.jpg", taken_at=late, file_time=T0))
    assert when is not None and (when.time, when.source) == (late, "meta")
    when = timeline.photo_time(photo("photo_3.jpg", file_time=late))
    assert when is not None and (when.time, when.source, when.approximate) == (late, "file", True)
    assert timeline.photo_time(photo("photo_3.jpg")) is None


def test_coverage_splits_at_silences_over_the_gap() -> None:
    lines = [tmi_line(T0 + k * 4 * S, v=k) for k in range(3)]  # 0, 4, 8 s
    lines += [tmi_line(T0 + 200 * S, "TMI_11", w=1), tmi_line(T0 + 203 * S, w=2)]
    lines.append(tmi_line(T0 + 100 * S, "PHOTO", name="a.jpg"))  # not telemetry
    t0 = T0.timestamp()
    runs = Timeline([telemetry_log(*lines)]).coverage()
    assert runs == [(t0, t0 + 8), (t0 + 200, t0 + 203)]
    assert Timeline([telemetry_log(*lines)]).coverage(gap_s=500) == [(t0, t0 + 203)]
    assert Timeline(()).coverage() == []


def test_time_from_file_name_in_telemetry_seconds() -> None:
    stand = EPOCH + timedelta(seconds=4005518530)
    assert stand == datetime(2026, 12, 6, 4, 2, 10, tzinfo=timezone.utc)
    assert name_time("photo_4005518530.jpg") == stand
    assert name_time(r"C:\stand\photo_4005518530.bin") == stand
    for name in ("photo1.jpg", "photo_123.jpg", "photo_40055185301.jpg", "img_0001.jpg"):
        assert name_time(name) is None
    assert name_time("photo_0000000001.jpg") is None  # 1900: not a time of a shot
    assert name_time("4005518530_4005518531.jpg") is None  # ambiguous


def test_photo_time_from_name_ranks_between_json_and_file() -> None:
    stand = EPOCH + timedelta(seconds=4005518530)
    late = stand + 600 * S
    named = photo("photo_4005518530.jpg", file_time=late)
    when = Timeline(()).photo_time(named)
    assert when is not None and (when.time, when.source, when.approximate) == (stand, "name", False)
    when = Timeline(()).photo_time(replace(named, meta=replace(named.meta, taken_at=late)))
    assert when is not None and when.source == "meta"
    tied = Timeline([telemetry_log(tmi_line(late, "PHOTO", name="photo_4005518530"))])
    when = tied.photo_time(named)
    assert when is not None and when.source == "tmi"
