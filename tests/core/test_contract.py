from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from kubsat_viewer.core.contract import assess_completeness, parse_meta
from kubsat_viewer.core.models import PhotoMeta, Position, SensorData, TransferInfo

FULL = {
    "contract": 1,
    "taken_at": "2026-12-04T10:31:05+07:00",
    "target": "nebula_3",
    "position": {"lat": 54.84, "lon": 83.09, "alt_m": 520000},
    "sensors": {"sun_vector": [0.1, 0.9, 0.4], "wheel_rpm": 1200, "orientation_no": 2},
    "transfer": {"bytes_expected": 15360, "bytes_received": 15360},
}


def parse(obj: object) -> PhotoMeta:
    return parse_meta(json.dumps(obj).encode("utf-8"))


def test_contract_example_parses_without_warnings() -> None:
    meta = parse(FULL)
    assert meta.warnings == ()
    assert meta.contract == 1
    assert meta.taken_at == datetime(2026, 12, 4, 10, 31, 5, tzinfo=timezone(timedelta(hours=7)))
    assert meta.target == "nebula_3"
    assert meta.position == Position(54.84, 83.09, 520000.0)
    assert meta.sensors == SensorData((0.1, 0.9, 0.4), 1200.0, 2)
    assert meta.transfer == TransferInfo(15360, 15360)
    assert dict(meta.extra) == {}
    assert meta.has_telemetry


def test_no_file_means_empty_meta_without_warnings() -> None:
    assert parse_meta(None) == PhotoMeta()


def test_empty_object_is_valid() -> None:
    meta = parse({})
    assert meta == PhotoMeta()
    assert not meta.has_telemetry


@pytest.mark.parametrize(
    "raw",
    [b"", b"{", b'{"target": "x",}', b"\xff\xfe\x00garbage", b"[1, 2]", b'"text"', b"null"],
)
def test_broken_json_gives_empty_meta_and_one_warning(raw: bytes) -> None:
    meta = parse_meta(raw)
    assert meta.target is None and meta.position is None
    assert len(meta.warnings) == 1
    assert meta.warnings[0].startswith("metadata ignored")


def test_deeply_nested_json_does_not_crash() -> None:
    meta = parse_meta(b"[" * 100_000 + b"]" * 100_000)
    assert len(meta.warnings) == 1


def test_utf8_bom_is_accepted() -> None:
    meta = parse_meta(b"\xef\xbb\xbf" + json.dumps({"target": "луна"}).encode("utf-8"))
    assert meta.target == "луна"
    assert meta.warnings == ()


def test_unknown_fields_go_to_extra_with_dotted_paths() -> None:
    meta = parse(
        {
            **FULL,
            "sensors": {**FULL["sensors"], "gyro": [0.1, 0.2, 0.3]},  # type: ignore[dict-item]
            "position": {"lat": 1, "lon": 2, "fix": {"sats": 7, "hdop": 1.2}},
            "radio": {"rssi": -97, "nested": {"deep": True}},
            "note": "hello",
            "empty": {},
        }
    )
    assert dict(meta.extra) == {
        "sensors.gyro": [0.1, 0.2, 0.3],
        "position.fix.sats": 7,
        "position.fix.hdop": 1.2,
        "radio.rssi": -97,
        "radio.nested.deep": True,
        "note": "hello",
        "empty": {},
    }
    assert meta.warnings == ()


def test_extra_is_read_only() -> None:
    meta = parse({"x": 1})
    with pytest.raises(TypeError):
        meta.extra["y"] = 2  # type: ignore[index]


@pytest.mark.parametrize(
    ("obj", "path"),
    [
        ({"contract": "1"}, "contract"),
        ({"taken_at": 12345}, "taken_at"),
        ({"taken_at": "yesterday"}, "taken_at"),
        ({"target": 7}, "target"),
        ({"sensors": {"wheel_rpm": "fast"}}, "sensors.wheel_rpm"),
        ({"sensors": {"wheel_rpm": True}}, "sensors.wheel_rpm"),
        ({"sensors": {"orientation_no": 2.5}}, "sensors.orientation_no"),
        ({"sensors": {"sun_vector": [1, 2]}}, "sensors.sun_vector"),
        ({"sensors": {"sun_vector": [1, "2", 3]}}, "sensors.sun_vector"),
        ({"sensors": {"sun_vector": "up"}}, "sensors.sun_vector"),
        ({"transfer": {"bytes_expected": -1}}, "transfer.bytes_expected"),
        ({"transfer": {"bytes_received": 1.5}}, "transfer.bytes_received"),
        ({"position": "54,83"}, "position"),
        ({"sensors": [1, 2]}, "sensors"),
        ({"transfer": None}, "transfer"),
    ],
)
def test_wrong_type_is_dropped_with_warning(obj: dict[str, object], path: str) -> None:
    meta = parse(obj)
    assert len(meta.warnings) == 1, meta.warnings
    assert meta.warnings[0].startswith(f"{path}:")


def test_wrong_field_does_not_affect_neighbours() -> None:
    meta = parse({"sensors": {"wheel_rpm": "fast", "orientation_no": 3}, "target": "moon"})
    assert meta.sensors == SensorData(None, None, 3)
    assert meta.target == "moon"


def test_unknown_contract_version_warns_but_parses() -> None:
    meta = parse({"contract": 2, "target": "moon"})
    assert meta.contract == 2
    assert meta.target == "moon"
    assert meta.warnings and meta.warnings[0].startswith("contract:")


def test_naive_taken_at_is_local_time() -> None:
    meta = parse({"taken_at": "2026-12-04T10:31:05"})
    assert meta.taken_at is not None and meta.taken_at.tzinfo is not None
    assert meta.taken_at == datetime(2026, 12, 4, 10, 31, 5).astimezone()
    assert meta.warnings == ()


def test_taken_at_with_z_suffix() -> None:
    meta = parse({"taken_at": "2026-12-04T03:31:05Z"})
    assert meta.taken_at == datetime(2026, 12, 4, 3, 31, 5, tzinfo=timezone.utc)


def test_position_requires_lat_and_lon() -> None:
    meta = parse({"position": {"lat": 54.0}})
    assert meta.position is None
    assert meta.warnings == ("position: both lat and lon are required; position ignored",)


def test_position_without_altitude() -> None:
    assert parse({"position": {"lat": 1, "lon": 2}}).position == Position(1.0, 2.0, None)


@pytest.mark.parametrize("field,value", [("lat", 91), ("lat", -90.5), ("lon", 180.1)])
def test_position_out_of_range(field: str, value: float) -> None:
    pos = {"lat": 10, "lon": 20, field: value}
    meta = parse({"position": pos})
    assert meta.position is None
    assert any(w.startswith(f"position.{field}: out of range") for w in meta.warnings)


def test_position_boundaries_are_valid() -> None:
    assert parse({"position": {"lat": -90, "lon": 180}}).position == Position(-90.0, 180.0)


def test_received_more_than_expected_warns() -> None:
    meta = parse({"transfer": {"bytes_expected": 10, "bytes_received": 12}})
    assert meta.transfer == TransferInfo(10, 12)
    assert meta.warnings and meta.warnings[0].startswith("transfer:")


def test_sensors_only_counts_as_telemetry() -> None:
    assert parse({"sensors": {"wheel_rpm": 5}}).has_telemetry
    assert not parse({"sensors": {}}).has_telemetry


# --- completeness ------------------------------------------------------------------------


def test_completeness_from_transfer() -> None:
    assert assess_completeness(TransferInfo(100, 100), file_has_eoi=False) == (1.0, True, ())
    fraction, complete, warnings = assess_completeness(TransferInfo(100, 25), file_has_eoi=True)
    assert (fraction, complete) == (0.25, False)
    assert warnings == ("partial transfer: 25 of 100 bytes received",)


def test_completeness_clamped_to_one() -> None:
    assert assess_completeness(TransferInfo(100, 150), file_has_eoi=False)[:2] == (1.0, True)


@pytest.mark.parametrize(
    "transfer",
    [None, TransferInfo(), TransferInfo(100, None), TransferInfo(None, 5), TransferInfo(0, 0)],
)
def test_completeness_falls_back_to_file(transfer: TransferInfo | None) -> None:
    assert assess_completeness(transfer, file_has_eoi=True) == (1.0, True, ())
    fraction, complete, warnings = assess_completeness(transfer, file_has_eoi=False)
    assert fraction is None and not complete
    assert warnings == ("JPEG is truncated: no FFD9 end marker",)
