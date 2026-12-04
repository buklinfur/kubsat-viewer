from __future__ import annotations

from vc0706.frames import CutHeader, Response, Skipped, is_command_echo, parse
from vc0706.testing import error_response, frame_response, header, read_fbuf_command

D1 = bytes(range(1, 33))  # 32 bytes, contains no header pattern
D2 = bytes(range(101, 165))


def test_single_response() -> None:
    (item,) = parse(frame_response(D1))
    assert item == Response(0, 0, 0, D1, True)


def test_echo_between_responses_is_expected_traffic() -> None:
    stream = (
        read_fbuf_command(0, 32)
        + frame_response(D1)
        + read_fbuf_command(32, 64)
        + frame_response(D2)
    )
    items = parse(stream)
    kinds = [type(i).__name__ for i in items]
    assert kinds == ["Skipped", "Response", "Skipped", "Response"]
    assert all(i.is_echo for i in items if isinstance(i, Skipped))
    assert [i.data for i in items if isinstance(i, Response)] == [D1, D2]


def test_noise_is_skipped_and_located() -> None:
    stream = frame_response(D1) + b"\x01\x02\x03" + frame_response(D2)
    items = parse(stream)
    noise = [i for i in items if isinstance(i, Skipped)]
    assert noise == [Skipped(len(D1) + 10, 3, False)]


def test_error_response() -> None:
    stream = frame_response(D1) + error_response(0x03) + frame_response(D2)
    items = parse(stream)
    assert [i.status for i in items if isinstance(i, Response)] == [0, 3, 0]
    assert [i.data for i in items if isinstance(i, Response)] == [D1, b"", D2]


def test_false_header_inside_data_at_aligned_offset() -> None:
    # A real closing header pattern sits 32 bytes into the data: the parser must not stop there.
    data = D1 + header() + b"\xaa\xbb\xcc" + D2  # 32 + 5 + 3 + 64 = 104, multiple of 4
    assert len(data) % 4 == 0
    stream = read_fbuf_command(0, 104) + frame_response(data) + read_fbuf_command(104, 32)
    stream += frame_response(D1)
    responses = [i for i in parse(stream) if isinstance(i, Response)]
    assert [r.data for r in responses] == [data, D1]


def test_false_header_inside_last_response() -> None:
    data = D2 + header() + b"\x00\x00\x00" + D1
    assert len(data) % 4 == 0
    responses = [i for i in parse(frame_response(data)) if isinstance(i, Response)]
    assert [r.data for r in responses] == [data]


def test_false_close_and_open_back_to_back_is_ambiguous_but_lossless() -> None:
    # Ten bytes inside the data look exactly like "close + next open". Without looking into
    # the JPEG both splits are valid; the parser must still drop nothing as noise and stay
    # deterministic. Documented as a known limit in D-017.
    data = D1 + header() + header() + b"\x11\x22" + D1
    assert len(data) % 4 == 0
    stream = frame_response(data) + frame_response(D2)
    items = parse(stream)
    assert not [i for i in items if isinstance(i, Skipped)]
    responses = [i for i in items if isinstance(i, Response)]
    assert len(responses) == 2 and all(r.closed for r in responses)
    assert parse(stream) == items


def test_cut_stream_leaves_last_response_open() -> None:
    stream = frame_response(D1) + header() + D2[:10]
    items = parse(stream)
    assert items[-1] == Response(len(D1) + 10, 0, 0, D2[:10], False)


def test_stream_cut_inside_closing_header() -> None:
    stream = header() + D1 + header()[:3]
    items = parse(stream)
    assert items == [Response(0, 0, 0, D1, False)]


def test_stream_cut_inside_opening_header() -> None:
    stream = frame_response(D1) + header()[:2]
    items = parse(stream)
    assert items[-1] == CutHeader(len(D1) + 10)


def test_fixed_serial_ignores_other_cameras() -> None:
    stream = frame_response(D1, serial=1) + frame_response(D2, serial=2)
    responses = [i for i in parse(stream, serial=2) if isinstance(i, Response)]
    assert [r.data for r in responses] == [D2]


def test_closing_header_must_repeat_serial() -> None:
    data = D1 + header(2) + b"\x00\x00\x00" + D2  # 104 bytes; header(2) at an aligned offset
    stream = header(1) + data + header(1)
    responses = [i for i in parse(stream) if isinstance(i, Response)]
    assert [r.data for r in responses] == [data]


def test_empty_and_garbage() -> None:
    assert parse(b"") == []
    assert parse(b"hello") == [Skipped(0, 5, False)]


def test_is_command_echo() -> None:
    cmd = read_fbuf_command(0, 32)
    assert is_command_echo(cmd + cmd)
    assert not is_command_echo(cmd[:-1])
    assert is_command_echo(cmd + cmd[:3], at_end=True)
    assert not is_command_echo(b"")
    assert not is_command_echo(b"\x55" + cmd[1:])
