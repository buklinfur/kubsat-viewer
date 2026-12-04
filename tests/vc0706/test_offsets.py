"""OFFSETS format: records with explicit frame offsets (RADIO_CONTRACT.md, D-019)."""

from __future__ import annotations

import random

import pytest

from tests.vc0706.conftest import make_jpeg
from vc0706 import MAGIC, Assembler, InputFormat, decode
from vc0706.offsets import DEFAULT_LIMIT, looks_like_offsets, parse
from vc0706.testing import make_offsets, offsets_record, plan_exchanges


def records(jpeg: bytes, chunk: int = 64) -> list[bytes]:
    padded = jpeg + b"\x00" * (-len(jpeg) % 4)
    return [offsets_record(o, padded[o : o + chunk]) for o in range(0, len(padded), chunk)]


@pytest.mark.parametrize("chunk", [32, 64, 256])
def test_roundtrip_is_byte_exact(chunk: int) -> None:
    jpeg = make_jpeg(chunk)
    data = make_offsets(jpeg, chunk=chunk)
    for expected in (len(jpeg), None):
        result = decode(data, expected_length=expected)
        assert result.input_format is InputFormat.OFFSETS
        assert result.jpeg == jpeg and result.is_complete and result.has_eoi
        assert result.completeness == 1.0 and result.gaps == ()
        assert result.responses == -(-len(jpeg) // chunk)
    # The last read runs past the frame end; with the length known that tail is cropped.
    assert decode(data, expected_length=len(jpeg)).chunk_map == ((0, len(jpeg)),)
    assert decode(data, expected_length=len(jpeg)).warnings == ()


def test_lost_chunks_leave_holes_in_place(jpeg: bytes) -> None:
    plan = plan_exchanges(jpeg, loss=0.3, seed=2, retry=False)
    lost = [e.offset for e in plan if e.lost]
    assert lost and lost[0] > 0
    result = decode(make_offsets(jpeg, loss=0.3, seed=2, retry=False), expected_length=len(jpeg))
    assert not result.is_complete
    assert result.jpeg == jpeg[: lost[0]]  # what can be shown: up to the first hole
    hole_starts = [a for a in lost if a - 64 not in lost]  # adjacent losses merge
    assert list(result.gaps) == hole_starts
    covered = sum(b - a for a, b in result.chunk_map)
    assert covered == len(jpeg) - sum(min(64, len(jpeg) - a) for a in lost)
    assert result.completeness == pytest.approx(covered / len(jpeg))
    for a, b in result.chunk_map:
        assert not any(a <= x < b for x in lost)
    assert any(w.startswith(f"missing {len(jpeg) - covered} bytes") for w in result.warnings)


def test_re_request_fills_the_hole(jpeg: bytes) -> None:
    parts = records(jpeg)
    missing = parts[3]
    with_hole = MAGIC + b"".join(parts[:3] + parts[4:])
    hole = decode(with_hole, expected_length=len(jpeg))
    assert hole.gaps == (3 * 64,) and hole.chunk_map == ((0, 192), (256, len(jpeg)))
    filled = decode(with_hole + missing, expected_length=len(jpeg))
    assert filled.jpeg == jpeg and filled.is_complete and filled.gaps == ()


def test_retries_from_the_writer_complete_the_frame(jpeg: bytes) -> None:
    plan = plan_exchanges(jpeg, loss=0.3, seed=5, max_attempts=30)
    assert any(e.retry for e in plan)
    result = decode(
        make_offsets(jpeg, loss=0.3, seed=5, max_attempts=30), expected_length=len(jpeg)
    )
    assert result.jpeg == jpeg and result.is_complete


def test_records_in_any_order(jpeg: bytes) -> None:
    parts = records(jpeg)
    random.Random(1).shuffle(parts)
    assert decode(MAGIC + b"".join(parts), expected_length=len(jpeg)).jpeg == jpeg


def test_repeated_offset_last_wins_and_warns_only_if_different(jpeg: bytes) -> None:
    parts = records(jpeg)
    same = decode(MAGIC + b"".join(parts) + parts[2], expected_length=len(jpeg))
    assert same.jpeg == jpeg and same.warnings == ()
    bad = offsets_record(128, b"\x11" * 64)
    good_last = decode(MAGIC + bad + b"".join(parts), expected_length=len(jpeg))
    assert good_last.jpeg == jpeg and good_last.is_complete
    assert any("rewrites frame bytes 128..192" in w for w in good_last.warnings)
    bad_last = decode(MAGIC + b"".join(parts) + bad, expected_length=len(jpeg))
    assert bad_last.jpeg[128:192] == b"\x11" * 64 and bad_last.is_complete
    assert any("the later record wins" in w for w in bad_last.warnings)


def test_overlapping_records_of_different_size(jpeg: bytes) -> None:
    data = MAGIC + offsets_record(0, jpeg[:100]) + offsets_record(60, jpeg[60:])
    result = decode(data)
    assert result.jpeg == jpeg and result.warnings == ()


@pytest.mark.parametrize("cut", [1, 5, 6, 30])
def test_unfinished_last_record_is_ignored(jpeg: bytes, cut: int) -> None:
    parts = records(jpeg)
    data = MAGIC + b"".join(parts[:5]) + parts[5][:cut]
    result = decode(data)
    assert result.responses == 5 and result.jpeg == jpeg[:320]
    assert any(w.startswith("unfinished record at byte") for w in result.warnings)
    assert decode(data + parts[5][cut:]).responses == 6  # complete on the next read


def test_zero_length_record_stops_parsing(jpeg: bytes) -> None:
    parts = records(jpeg)
    data = MAGIC + b"".join(parts[:2]) + b"\x00\x00\x00\x80\x00\x00" + b"".join(parts[2:])
    result = decode(data, expected_length=len(jpeg))
    assert result.responses == 2 and not result.is_complete
    assert any("garbage record" in w and "zero length" in w for w in result.warnings)


def test_record_starting_past_the_limit_stops_parsing(jpeg: bytes) -> None:
    parts = records(jpeg)
    far = offsets_record(len(jpeg) + 4, b"\xff" * 8)
    result = decode(MAGIC + parts[0] + far + b"".join(parts[1:]), expected_length=len(jpeg))
    assert result.responses == 1 and not result.is_complete
    assert any("garbage record at byte" in w for w in result.warnings)
    huge = offsets_record(DEFAULT_LIMIT - 4, b"\x01" * 8)
    assert decode(MAGIC + parts[0] + huge + parts[1]).responses == 1  # no length known


def test_tail_past_expected_length_is_cropped_not_fatal(jpeg: bytes) -> None:
    tail_start = len(jpeg) - len(jpeg) % 64
    head = MAGIC + b"".join(records(jpeg[:tail_start]))
    zeros = offsets_record(tail_start, jpeg[tail_start:] + b"\x00" * 70)
    result = decode(head + zeros, expected_length=len(jpeg))
    assert result.jpeg == jpeg and result.is_complete and result.warnings == ()
    junk = offsets_record(tail_start, jpeg[tail_start:] + b"\x55" * 8)
    result = decode(head + junk, expected_length=len(jpeg))
    assert result.is_complete and result.chunk_map == ((0, len(jpeg)),)
    assert any("8 bytes past the expected length" in w for w in result.warnings)


def test_without_expected_length_completeness_is_known_only_when_whole(jpeg: bytes) -> None:
    parts = records(jpeg)
    holes = decode(MAGIC + b"".join(parts[:3] + parts[4:]))
    assert not holes.is_complete and holes.completeness is None
    assert holes.gaps == (192,)  # only holes between received ranges
    cut = decode(MAGIC + b"".join(parts[:5]))
    assert not cut.is_complete and cut.gaps == () and cut.completeness is None


def test_split_into_feeds_does_not_matter(jpeg: bytes) -> None:
    data = make_offsets(jpeg, loss=0.2, seed=8)
    reference = decode(data, expected_length=len(jpeg))
    rng = random.Random(9)
    splits = [[1] * len(data), [3] * (len(data) // 3 + 1), [rng.randint(1, 50) for _ in data]]
    for sizes in splits:
        assembler = Assembler(expected_length=len(jpeg))
        pos = 0
        for size in sizes:
            assembler.feed(data[pos : pos + size])
            pos += size
        assert assembler.result() == reference
        assert assembler.detected_format is InputFormat.OFFSETS


def test_detection() -> None:
    assert looks_like_offsets(MAGIC) and looks_like_offsets(MAGIC[:1])
    assert looks_like_offsets(MAGIC + b"\x00")
    assert not looks_like_offsets(b"") and not looks_like_offsets(b"VC0703 1.00")
    assert decode(MAGIC[:4]).input_format is InputFormat.OFFSETS
    assert decode(MAGIC[:4]).warnings == ()
    assert decode(b"").input_format is InputFormat.RAW_UART


def test_explicit_format(jpeg: bytes) -> None:
    raw_as_offsets = decode(b"\x76\x00\x32\x00\x00", input_format=InputFormat.OFFSETS)
    assert raw_as_offsets.responses == 0
    assert raw_as_offsets.warnings == ("no VC0706O1 header: not an OFFSETS recording",)
    offsets_as_raw = decode(make_offsets(jpeg), input_format=InputFormat.RAW_UART)
    assert offsets_as_raw.input_format is InputFormat.RAW_UART and not offsets_as_raw.is_complete


def test_parse_reports_record_positions(jpeg: bytes) -> None:
    parts = records(jpeg)
    found, warnings = parse(MAGIC + parts[0] + parts[1])
    assert [(r.position, r.offset) for r in found] == [(8, 0), (8 + len(parts[0]), 64)]
    assert warnings == []


def test_random_cut_never_passes_as_complete() -> None:
    # Property (as for RAW_UART): drop a random range of 1..300 bytes from a recording with
    # losses and re-requests; the frame must never be called complete while differing.
    jpeg = make_jpeg(9)
    data = make_offsets(jpeg, loss=0.1, seed=11)
    assert decode(data, expected_length=len(jpeg)).jpeg == jpeg
    rng = random.Random(20261204)
    for _ in range(200):
        length = rng.randint(1, 300)
        start = rng.randrange(len(MAGIC), len(data) - length + 1)
        result = decode(data[:start] + data[start + length :], expected_length=len(jpeg))
        assert not (result.is_complete and result.jpeg != jpeg), (start, length, result.warnings)


def test_writer_validates_arguments(jpeg: bytes) -> None:
    with pytest.raises(ValueError):
        offsets_record(0, b"")
    with pytest.raises(ValueError):
        plan_exchanges(jpeg, chunk=30)
    with pytest.raises(ValueError):
        plan_exchanges(jpeg, loss=1.5)
    plan = plan_exchanges(jpeg, loss=1.0, max_attempts=3)
    assert len(plan) == 3 * -(-len(jpeg) // 64) and all(e.lost for e in plan)


def test_interleaved_retries_close_holes_while_the_frame_arrives(jpeg: bytes) -> None:
    plan = plan_exchanges(jpeg, loss=0.2, seed=2, retry_after=4, max_attempts=30)
    first_pass_end = max(i for i, e in enumerate(plan) if not e.retry)
    retries = [i for i, e in enumerate(plan) if e.retry]
    assert retries and retries[0] < first_pass_end  # not only after the whole frame
    lost_at = next(i for i, e in enumerate(plan) if e.lost)
    again = next(i for i, e in enumerate(plan) if e.retry and e.offset == plan[lost_at].offset)
    assert again == lost_at + 1 + 4
    received = {e.offset for e in plan if not e.lost}
    assert received == set(range(0, len(jpeg) + -len(jpeg) % 4, 64))
    data = MAGIC + b"".join(offsets_record(e.offset, e.data) for e in plan if not e.lost)
    assert decode(data, expected_length=len(jpeg)).jpeg == jpeg
    with pytest.raises(ValueError):
        plan_exchanges(jpeg, retry_after=-1)
