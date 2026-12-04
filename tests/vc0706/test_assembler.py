from __future__ import annotations

import random

import pytest

from tests.vc0706.conftest import make_jpeg
from vc0706 import Assembler, DecodeResult, InputFormat, decode
from vc0706.testing import (
    error_response,
    frame_response,
    header,
    make_responses,
    make_stream,
    read_fbuf_command,
)


@pytest.mark.parametrize(("seed", "chunk"), [(0, 32), (1, 64), (2, 128), (3, 256)])
def test_roundtrip_is_byte_exact(seed: int, chunk: int) -> None:
    jpeg = make_jpeg(seed)
    result = decode(make_stream(jpeg, chunk=chunk))
    assert result.jpeg == jpeg
    assert result.is_complete and result.has_eoi
    assert result.completeness == 1.0
    assert result.chunk_map == ((0, len(jpeg)),)
    assert result.gaps == ()
    assert result.responses > 10
    assert all("noise" not in w and "gap" not in w for w in result.warnings)


def test_without_echo(jpeg: bytes) -> None:
    assert decode(make_stream(jpeg, echo=False)).jpeg == jpeg


def test_padding_zeros_after_eoi_are_dropped() -> None:
    jpeg = make_jpeg(1)
    padded = jpeg + b"\x00" * (-len(jpeg) % 4 or 4)
    result = decode(frame_response(padded))
    assert result.jpeg == jpeg
    assert any(
        w.startswith(f"dropped {len(padded) - len(jpeg)} zero padding") for w in result.warnings
    )


@pytest.mark.parametrize("random_chunks", [False, True])
def test_split_into_feeds_does_not_matter(jpeg: bytes, random_chunks: bool) -> None:
    stream = make_stream(jpeg, random_chunks=random_chunks, seed=3)
    reference = decode(stream)
    assert reference.jpeg == jpeg
    rng = random.Random(7)
    splits: list[list[int]] = [[1] * len(stream), [5] * (len(stream) // 5 + 1), [len(stream)]]
    splits.append([rng.randint(1, 37) for _ in range(len(stream))])
    for sizes in splits:
        assembler = Assembler()
        pos = 0
        for size in sizes:
            assembler.feed(stream[pos : pos + size])
            pos += size
        assert assembler.result() == reference


def test_split_in_the_middle_of_framing(jpeg: bytes) -> None:
    stream = make_stream(jpeg)
    cut = stream.index(header(), 30) + 2  # inside a header
    assembler = Assembler()
    assembler.feed(stream[:cut])
    partial = assembler.result()
    assembler.feed(stream[cut:])
    assert not partial.is_complete
    assert assembler.result() == decode(stream)


def test_cut_stream_gives_partial_frame_and_chunk_map(jpeg: bytes) -> None:
    stream = make_stream(jpeg, seed=2)
    cut = int(len(stream) * 0.6) + 1
    result = decode(stream[:cut], expected_length=len(jpeg))
    assert not result.is_complete and not result.has_eoi
    received = len(result.jpeg)
    assert jpeg.startswith(result.jpeg)
    assert result.chunk_map == ((0, received),)
    assert result.completeness == pytest.approx(received / len(jpeg))
    assert 0.5 < (result.completeness or 0) < 0.7


def test_cut_stream_without_expected_length_is_unknown(jpeg: bytes) -> None:
    stream = make_stream(jpeg)
    result = decode(stream[: len(stream) // 2])
    assert result.completeness is None and not result.is_complete


def test_noise_between_responses_is_a_gap() -> None:
    jpeg = make_jpeg(2)
    parts = make_responses(jpeg, seed=5)
    lost_after = sum(len(p) for p in parts[:3])
    stream = b"".join(parts[:3]) + b"\x13\x37\x99" + b"".join(parts[3:])
    result = decode(stream)
    assert result.jpeg == jpeg  # nothing actually missing, but noise means we cannot know
    assert not result.is_complete and result.has_eoi
    assert len(result.gaps) == 1
    assert f"frame assembled with a gap after offset {result.gaps[0]}" in result.warnings
    # The noise and the command echo after it form one skipped run of 3 + 16 bytes.
    assert any("skipped 19 bytes of noise" in w for w in result.warnings)
    assert lost_after > 0


def test_lost_chunk_with_error_response_is_a_gap_even_with_eoi() -> None:
    jpeg = make_jpeg(3)
    parts = make_responses(jpeg, seed=6)
    stream = b"".join(parts[:4]) + error_response(0x01) + b"".join(parts[5:])  # chunk 4 lost
    result = decode(stream)
    assert result.has_eoi and result.jpeg.startswith(b"\xff\xd8")
    assert not result.is_complete
    assert result.completeness is None
    assert any("error response (code 0x01)" in w for w in result.warnings)
    assert result.gaps and f"gap after offset {result.gaps[0]}" in " ".join(result.warnings)


def test_echo_only_between_responses_is_not_a_gap(jpeg: bytes) -> None:
    result = decode(make_stream(jpeg, echo=True))
    assert result.gaps == () and result.is_complete


def test_false_framing_inside_jpeg_data() -> None:
    # Plant the framing pattern into the JPEG payload at a chunk-aligned position.
    jpeg = bytearray(make_jpeg(4))
    pos = 200
    jpeg[pos : pos + 5] = header()
    data = bytes(jpeg) + b"\x00" * (-len(jpeg) % 4)
    chunks = [data[i : i + 256] for i in range(0, len(data), 256)]
    stream = b"".join(
        read_fbuf_command(i * 256, 256) + frame_response(c) for i, c in enumerate(chunks)
    )
    result = decode(stream)
    assert result.jpeg == bytes(jpeg)
    assert result.responses == len(chunks)
    assert result.gaps == ()


def test_fewer_bytes_than_expected_is_incomplete_despite_eoi() -> None:
    jpeg = make_jpeg(5)
    result = decode(make_stream(jpeg), expected_length=len(jpeg) + 400)
    assert result.has_eoi and result.jpeg == jpeg
    assert not result.is_complete
    assert result.completeness == pytest.approx(len(jpeg) / (len(jpeg) + 400))
    assert f"frame has FFD9 but only {len(jpeg)} of {len(jpeg) + 400} bytes" in result.warnings
    exact = decode(make_stream(jpeg), expected_length=len(jpeg))
    assert exact.is_complete and exact.completeness == 1.0


def test_dropping_a_whole_response_with_expected_length_is_incomplete() -> None:
    jpeg = make_jpeg(6)
    parts = make_responses(jpeg)
    stream = b"".join(parts[:10] + parts[11:])  # echo + response 11 vanish without a trace
    result = decode(stream, expected_length=len(jpeg))
    assert result.has_eoi and len(result.jpeg) == len(jpeg) - 64
    assert not result.is_complete
    assert result.completeness == pytest.approx((len(jpeg) - 64) / len(jpeg))


def test_response_of_unusual_length_is_a_gap() -> None:
    jpeg = make_jpeg(7)
    parts = make_responses(jpeg, echo=False)  # every response holds 64 bytes but the last
    short = frame_response(jpeg[3 * 64 : 3 * 64 + 32])  # response 4 lost its second half
    stream = b"".join(parts[:3]) + short + b"".join(parts[4:])
    result = decode(stream)
    assert result.has_eoi and result.jpeg.startswith(b"\xff\xd8")
    assert not result.is_complete and result.completeness is None
    assert result.gaps == (3 * 64,)
    assert "response 4 has 32 bytes, expected 64" in result.warnings


def test_short_last_response_is_normal_but_long_one_is_not() -> None:
    jpeg = make_jpeg(8)
    parts = make_responses(jpeg, chunk=64)
    assert len(jpeg) % 64  # the last chunk really is shorter
    assert decode(b"".join(parts)).is_complete
    tail = frame_response(jpeg[-(len(jpeg) % 64) - 64 :] + b"\x00" * (-len(jpeg) % 4))
    stream = b"".join(make_responses(jpeg[: -(len(jpeg) % 64) - 64], chunk=64)) + tail
    result = decode(stream)
    n = result.responses
    assert not result.is_complete
    assert any(w.startswith(f"response {n} has ") for w in result.warnings)


def test_random_cut_never_passes_as_complete_with_expected_length() -> None:
    # Property: drop a random range of 1..300 bytes; the frame may still come out whole (only
    # framing or echo was lost) but must never be called complete while differing from the
    # original. Needs expected_length: in a raw UART stream, cutting exactly one echo+response
    # period (or a multiple of 4 bytes inside the last response) leaves a perfectly regular
    # stream that nothing in the bytes can tell from the real one (see D-017).
    jpeg = make_jpeg(9)
    stream = make_stream(jpeg)
    rng = random.Random(20261204)
    for _ in range(200):
        length = rng.randint(1, 300)
        start = rng.randrange(0, len(stream) - length + 1)
        result = decode(stream[:start] + stream[start + length :], expected_length=len(jpeg))
        assert not (result.is_complete and result.jpeg != jpeg), (start, length, result.warnings)


def test_empty_input() -> None:
    result = decode(b"")
    assert result == DecodeResult(b"", None, False, False, (), (), 0, ())


def test_garbage_only() -> None:
    result = decode(b"\x01" * 100)
    assert result.responses == 0 and result.jpeg == b""
    assert result.warnings == ("skipped 100 bytes of noise at offset 0",)


def test_properties_mirror_result(jpeg: bytes) -> None:
    assembler = Assembler(serial=0, expected_length=len(jpeg))
    assembler.feed(make_stream(jpeg))
    r = assembler.result()
    assert (assembler.jpeg, assembler.completeness, assembler.is_complete) == (
        r.jpeg,
        r.completeness,
        r.is_complete,
    )
    assert (assembler.chunk_map, assembler.gaps, assembler.responses, assembler.warnings) == (
        r.chunk_map,
        r.gaps,
        r.responses,
        r.warnings,
    )
    assert assembler.has_eoi


def test_raw_stream_is_detected_even_when_it_starts_like_the_magic(jpeg: bytes) -> None:
    stream = b"VC0703 1.00\r\nCtrl infr exist\r\n" + make_stream(jpeg)  # camera boot text
    result = decode(stream)
    assert result.input_format is InputFormat.RAW_UART and result.jpeg == jpeg
