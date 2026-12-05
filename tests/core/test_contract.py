from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from kubsat_viewer.core.contract import parse_meta
from kubsat_viewer.core.models import PhotoMeta, TransferInfo

FULL = {
    "contract": 1,
    "taken_at": "2026-12-04T10:31:05+07:00",
    "transfer": {"bytes_expected": 15360, "bytes_received": 15360},
}


def parse(obj: object) -> PhotoMeta:
    return parse_meta(json.dumps(obj).encode("utf-8"))


def test_contract_example_parses_without_warnings() -> None:
    meta = parse(FULL)
    assert meta.warnings == ()
    assert meta.contract == 1
    assert meta.taken_at == datetime(2026, 12, 4, 10, 31, 5, tzinfo=timezone(timedelta(hours=7)))
    assert meta.transfer == TransferInfo(15360, 15360)
    assert dict(meta.extra) == {}


def test_no_file_means_empty_meta_without_warnings() -> None:
    assert parse_meta(None) == PhotoMeta()


def test_empty_object_is_valid() -> None:
    meta = parse({})
    assert meta == PhotoMeta()


@pytest.mark.parametrize(
    "raw",
    [b"", b"{", b'{"target": "x",}', b"\xff\xfe\x00garbage", b"[1, 2]", b'"text"', b"null"],
)
def test_broken_json_gives_empty_meta_and_one_warning(raw: bytes) -> None:
    meta = parse_meta(raw)
    assert meta.taken_at is None and meta.transfer is None
    assert len(meta.warnings) == 1
    assert meta.warnings[0].startswith("metadata ignored")


def test_deeply_nested_json_does_not_crash() -> None:
    meta = parse_meta(b"[" * 100_000 + b"]" * 100_000)
    assert len(meta.warnings) == 1


def test_utf8_bom_is_accepted() -> None:
    meta = parse_meta(b"\xef\xbb\xbf" + json.dumps({"note": "луна"}).encode("utf-8"))
    assert meta.extra["note"] == "луна"
    assert meta.warnings == ()


def test_unknown_fields_go_to_extra_with_dotted_paths() -> None:
    meta = parse(
        {
            **FULL,
            "target": "nebula_3",
            "position": {"lat": 1, "lon": 2, "fix": {"sats": 7, "hdop": 1.2}},
            "radio": {"rssi": -97, "nested": {"deep": True}},
            "note": "hello",
            "empty": {},
        }
    )
    assert dict(meta.extra) == {
        "target": "nebula_3",
        "position.lat": 1,
        "position.lon": 2,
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
        ({"transfer": {"bytes_expected": -1}}, "transfer.bytes_expected"),
        ({"transfer": {"bytes_received": 1.5}}, "transfer.bytes_received"),
        ({"transfer": None}, "transfer"),
    ],
)
def test_wrong_type_is_dropped_with_warning(obj: dict[str, object], path: str) -> None:
    meta = parse(obj)
    assert len(meta.warnings) == 1, meta.warnings
    assert meta.warnings[0].startswith(f"{path}:")


def test_wrong_field_does_not_affect_neighbours() -> None:
    meta = parse({"transfer": {"bytes_expected": "many", "bytes_received": 3}, "note": "x"})
    assert meta.transfer == TransferInfo(None, 3)
    assert meta.extra["note"] == "x"


@pytest.mark.parametrize("version", [1, 2])
def test_known_contract_versions_do_not_warn(version: int) -> None:
    meta = parse({**FULL, "contract": version})
    assert meta.contract == version and meta.warnings == ()


@pytest.mark.parametrize("version", [0, 3, 17])
def test_unknown_contract_version_warns_but_parses(version: int) -> None:
    meta = parse({"contract": version, "taken_at": "2026-12-04T03:31:05Z"})
    assert meta.contract == version
    assert meta.taken_at is not None
    assert meta.warnings == (f"contract: version {version} is unknown; parsed as 2",)


V2_TRANSFER = {
    "bytes_expected": 12288,
    "started_at": "2026-12-05T10:31:07+07:00",
    "finished_at": "2026-12-05T10:34:52+07:00",
    "chunks_sent": 192,
    "chunks_retried": 11,
}


def test_contract_v2_example_parses_without_warnings() -> None:
    meta = parse({**FULL, "contract": 2, "transfer": V2_TRANSFER})
    assert meta.warnings == () and dict(meta.extra) == {}
    tz = timezone(timedelta(hours=7))
    assert meta.transfer == TransferInfo(
        bytes_expected=12288,
        started_at=datetime(2026, 12, 5, 10, 31, 7, tzinfo=tz),
        finished_at=datetime(2026, 12, 5, 10, 34, 52, tzinfo=tz),
        chunks_sent=192,
        chunks_retried=11,
    )
    assert meta.transfer.duration_s == 225.0
    assert meta.transfer.retry_ratio == pytest.approx(11 / 192)
    assert not meta.transfer.in_progress


def test_v2_fields_are_accepted_in_a_version_1_file() -> None:
    meta = parse({"contract": 1, "transfer": V2_TRANSFER})
    assert meta.warnings == ()
    assert meta.transfer is not None and meta.transfer.chunks_sent == 192


def test_transfer_without_end_is_in_progress() -> None:
    meta = parse({"transfer": {"started_at": "2026-12-05T10:31:07"}})
    assert meta.transfer is not None and meta.transfer.in_progress
    assert meta.transfer.started_at is not None and meta.transfer.started_at.tzinfo is not None
    assert meta.transfer.duration_s is None and meta.transfer.retry_ratio is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("started_at", 1733376667),
        ("started_at", "soon"),
        ("finished_at", None),
        ("chunks_sent", "192"),
        ("chunks_sent", -1),
        ("chunks_retried", 1.5),
        ("chunks_retried", True),
    ],
)
def test_v2_field_of_wrong_type_is_dropped_with_warning(field: str, value: object) -> None:
    meta = parse({"transfer": {**V2_TRANSFER, field: value}})
    assert len(meta.warnings) == 1, meta.warnings
    assert meta.warnings[0].startswith(f"transfer.{field}:")
    assert meta.transfer is not None and getattr(meta.transfer, field) is None
    assert meta.transfer.bytes_expected == 12288  # neighbours survive


def test_finished_before_started_warns_and_gives_no_duration() -> None:
    meta = parse({"transfer": {**V2_TRANSFER, "finished_at": "2026-12-05T10:30:00+07:00"}})
    assert meta.warnings == ("transfer: finished_at is earlier than started_at",)
    assert meta.transfer is not None and meta.transfer.finished_at is not None
    assert meta.transfer.duration_s is None


def test_more_retries_than_requests_warns_and_gives_no_ratio() -> None:
    meta = parse({"transfer": {**V2_TRANSFER, "chunks_sent": 5, "chunks_retried": 6}})
    assert meta.warnings == ("transfer: chunks_retried (6) > chunks_sent (5)",)
    assert meta.transfer is not None and meta.transfer.retry_ratio is None


def test_zero_requests_give_no_ratio() -> None:
    meta = parse({"transfer": {"chunks_sent": 0, "chunks_retried": 0}})
    assert meta.warnings == ()
    assert meta.transfer is not None and meta.transfer.retry_ratio is None


def test_unknown_transfer_fields_still_go_to_extra() -> None:
    meta = parse({"transfer": {**V2_TRANSFER, "rssi": -97}})
    assert dict(meta.extra) == {"transfer.rssi": -97}


def test_naive_taken_at_is_local_time() -> None:
    meta = parse({"taken_at": "2026-12-04T10:31:05"})
    assert meta.taken_at is not None and meta.taken_at.tzinfo is not None
    assert meta.taken_at == datetime(2026, 12, 4, 10, 31, 5).astimezone()
    assert meta.warnings == ()


def test_taken_at_with_z_suffix() -> None:
    meta = parse({"taken_at": "2026-12-04T03:31:05Z"})
    assert meta.taken_at == datetime(2026, 12, 4, 3, 31, 5, tzinfo=timezone.utc)


def test_received_more_than_expected_warns() -> None:
    meta = parse({"transfer": {"bytes_expected": 10, "bytes_received": 12}})
    assert meta.transfer == TransferInfo(10, 12)
    assert meta.warnings and meta.warnings[0].startswith("transfer:")
