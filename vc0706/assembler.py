"""Incremental assembly of one JPEG frame from a VC0706 recording in either input format.

Formats: ``OFFSETS`` (records with explicit frame offsets, ``vc0706.offsets``; the main
format) and ``RAW_UART`` (bytes as received from the camera UART, ``vc0706.frames``; the
fallback). With ``input_format=None`` the format is detected from the first bytes.

Invariants:
- ``feed`` only appends; every property, including the detected format, is a pure function
  of all bytes fed so far, so the result never depends on how the input was split.
- Zero bytes after the last FFD9 are camera padding (reads are multiples of 4) and dropped.
- ``completeness`` is ``received / expected_length`` (at most 1) when the expected length is
  known; otherwise 1.0 for a complete frame and ``None`` ("unknown") for anything else.
- ``chunk_map`` holds merged received ranges ``[start, end)`` of the frame; ``gaps`` holds
  offsets after which data was lost.

RAW_UART: ``is_complete`` means FFD8 at the start, FFD9 at the end, no known gap and, when
the expected length is known, not fewer bytes than expected. A gap is an error response or
non-echo noise between two data responses, or a response whose length differs from the
host's usual chunk length (the last one may only be shorter): some data was lost there, and
an FFD9 at the end does not prove otherwise. There are no offsets, so ``chunk_map`` is one
range and a gap sits inside it: its position in the frame is unknown.

OFFSETS: ``chunk_map`` shows the real holes; ``gaps`` are their starts in
``[0, expected_length)`` (without the length, only holes between received ranges);
``jpeg`` is the contiguous prefix up to the first hole, the part that can be shown honestly.
``is_complete`` means all of ``[0, expected_length)`` arrived (without the length: no holes,
starts at 0, FFD8...FFD9). Later records overwrite earlier ones byte by byte.
"""

from __future__ import annotations

import enum
from collections import Counter
from dataclasses import dataclass, field

from vc0706 import offsets
from vc0706.frames import CutHeader, Response, Skipped, parse

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


class InputFormat(enum.Enum):
    RAW_UART = "raw_uart"  # bytes as received from the camera UART, framing included
    OFFSETS = "offsets"  # "VC0706O1" + records (offset, length, data)


def detect(data: bytes) -> InputFormat:
    """The format of a recording judged by its first bytes; RAW_UART unless it has the magic."""
    return InputFormat.OFFSETS if offsets.looks_like_offsets(data) else InputFormat.RAW_UART


@dataclass(frozen=True)
class DecodeResult:
    jpeg: bytes = field(repr=False)
    completeness: float | None
    is_complete: bool
    has_eoi: bool
    chunk_map: tuple[tuple[int, int], ...]
    gaps: tuple[int, ...]
    responses: int  # READ_FBUF data responses (RAW_UART) or chunk records (OFFSETS)
    warnings: tuple[str, ...]
    input_format: InputFormat = InputFormat.RAW_UART


class Assembler:
    def __init__(
        self,
        input_format: InputFormat | None = None,
        serial: int | None = None,
        expected_length: int | None = None,
    ) -> None:
        self.input_format = input_format  # None: detect from the bytes on every read
        self.serial = serial
        self.expected_length = expected_length if expected_length and expected_length > 0 else None
        self._buffer = bytearray()
        self._result: DecodeResult | None = None

    def feed(self, data: bytes) -> None:
        if data:
            self._buffer += data
            self._result = None

    def result(self) -> DecodeResult:
        if self._result is None:
            data = bytes(self._buffer)
            fmt = self.input_format or detect(data)
            if fmt is InputFormat.OFFSETS:
                self._result = _assemble_offsets(data, self.expected_length)
            else:
                self._result = _assemble(data, self.serial, self.expected_length)
        return self._result

    @property
    def detected_format(self) -> InputFormat:
        """The format the bytes were read as (the requested one, or the detected one)."""
        return self.result().input_format

    @property
    def jpeg(self) -> bytes:
        return self.result().jpeg

    @property
    def completeness(self) -> float | None:
        return self.result().completeness

    @property
    def is_complete(self) -> bool:
        return self.result().is_complete

    @property
    def has_eoi(self) -> bool:
        return self.result().has_eoi

    @property
    def chunk_map(self) -> tuple[tuple[int, int], ...]:
        return self.result().chunk_map

    @property
    def gaps(self) -> tuple[int, ...]:
        return self.result().gaps

    @property
    def responses(self) -> int:
        return self.result().responses

    @property
    def warnings(self) -> tuple[str, ...]:
        return self.result().warnings


def _odd_chunks(chunks: list[tuple[int, int]]) -> list[tuple[int, str]]:
    """Responses whose length breaks the host's fixed chunk size, as ``(offset, warning)``.

    The usual length is the most common one among all but the last response (ties: the
    longer). Any other response of a different length is suspect; the last one may be
    shorter (the end of the frame) but never longer.
    """
    if len(chunks) < 2:
        return []
    counts = Counter(length for _, length in chunks[:-1])
    usual = max(counts, key=lambda length: (counts[length], length))
    odd: list[tuple[int, str]] = []
    for number, (offset, length) in enumerate(chunks, start=1):
        is_last = number == len(chunks)
        if length != usual and not (is_last and length < usual):
            odd.append((offset, f"response {number} has {length} bytes, expected {usual}"))
    return odd


def _assemble(stream: bytes, serial: int | None, expected: int | None) -> DecodeResult:
    warnings: list[str] = []
    data = bytearray()
    gaps: list[int] = []
    responses = 0
    chunks: list[tuple[int, int]] = []  # (offset in data, length) of every data response
    lost_since_last_data = False  # an error or noise seen after some data arrived

    for item in parse(stream, serial):
        if isinstance(item, Skipped):
            what = "command echo" if item.is_echo else "noise"
            if not item.is_echo:
                warnings.append(f"skipped {item.length} bytes of {what} at offset {item.offset}")
                lost_since_last_data = lost_since_last_data or responses > 0
        elif isinstance(item, CutHeader):
            warnings.append(f"stream ends inside a response header at offset {item.offset}")
        elif isinstance(item, Response) and item.status != 0:
            warnings.append(
                f"READ_FBUF error response (code 0x{item.status:02X}) at offset {item.offset}"
            )
            lost_since_last_data = lost_since_last_data or responses > 0
        else:
            if lost_since_last_data:
                gaps.append(len(data))
                warnings.append(f"frame assembled with a gap after offset {len(data)}")
                lost_since_last_data = False
            if not item.closed:
                warnings.append(f"last response is not terminated (stream cut at {len(stream)})")
            chunks.append((len(data), len(item.data)))
            data += item.data
            responses += 1

    for offset, problem in _odd_chunks(chunks):
        warnings.append(problem)
        if offset not in gaps:
            gaps.append(offset)
    gaps.sort()

    jpeg = _drop_padding(data, warnings)
    has_eoi = jpeg.endswith(JPEG_EOI)
    is_complete = jpeg.startswith(JPEG_SOI) and has_eoi and not gaps
    if responses and not jpeg.startswith(JPEG_SOI):
        warnings.append("frame does not start with FFD8")

    completeness: float | None
    if expected is not None:
        completeness = min(1.0, len(jpeg) / expected)
        if len(jpeg) < expected:
            # Bytes are missing somewhere; a trailing FFD9 proves nothing about the middle.
            if is_complete:
                warnings.append(f"frame has FFD9 but only {len(jpeg)} of {expected} bytes")
            is_complete = False
    else:
        completeness = 1.0 if is_complete else None
    return DecodeResult(
        jpeg=jpeg,
        completeness=completeness,
        is_complete=is_complete,
        has_eoi=has_eoi,
        chunk_map=((0, len(jpeg)),) if jpeg else (),
        gaps=tuple(gaps),
        responses=responses,
        warnings=tuple(warnings),
    )


def _drop_padding(data: bytearray, warnings: list[str]) -> bytes:
    """``data`` without the zeros the camera appends after the last FFD9."""
    end = data.rfind(JPEG_EOI)
    if end >= 0 and len(data) > end + 2 and not any(data[end + 2 :]):
        warnings.append(f"dropped {len(data) - end - 2} zero padding bytes after FFD9")
        return bytes(data[: end + 2])
    return bytes(data)


def _add_range(ranges: list[tuple[int, int]], start: int, end: int) -> list[tuple[int, int]]:
    """Sorted, disjoint, non-adjacent ``ranges`` with ``[start, end)`` merged in."""
    out: list[tuple[int, int]] = []
    for a, b in ranges:
        if b < start or a > end:
            out.append((a, b))
        else:
            start, end = min(a, start), max(b, end)
    out.append((start, end))
    return sorted(out)


def _holes(ranges: list[tuple[int, int]], total: int) -> list[tuple[int, int]]:
    holes: list[tuple[int, int]] = []
    pos = 0
    for a, b in ranges:
        if a > pos:
            holes.append((pos, min(a, total)))
        pos = b
    if total > pos:
        holes.append((pos, total))
    return [(a, b) for a, b in holes if a < b]


def _assemble_offsets(stream: bytes, expected: int | None) -> DecodeResult:
    records, parse_warnings = offsets.parse(stream, expected)
    warnings = list(parse_warnings)
    frame = bytearray()
    received: list[tuple[int, int]] = []
    for record in records:
        data, start = record.data, record.offset
        if expected is not None and start + len(data) > expected:
            tail = data[expected - start :]
            if any(tail):
                warnings.append(
                    f"record at byte {record.position}: {len(tail)} bytes past the expected "
                    f"length {expected} ignored"
                )
            data = data[: expected - start]
        end = start + len(data)
        if len(frame) < end:
            frame.extend(bytes(end - len(frame)))
        if any(
            frame[max(a, start) : min(b, end)] != data[max(a, start) - start : min(b, end) - start]
            for a, b in received
            if a < end and b > start
        ):
            warnings.append(
                f"record at byte {record.position} rewrites frame bytes {start}..{end} "
                "with different data; the later record wins"
            )
        frame[start:end] = data
        received = _add_range(received, start, end)

    total = expected if expected is not None else (received[-1][1] if received else 0)
    holes = _holes(received, total)
    if holes and received:
        missing = sum(b - a for a, b in holes)
        warnings.append(
            f"missing {missing} bytes in {len(holes)} range(s), first at offset {holes[0][0]}"
        )
    prefix_end = received[0][1] if received and received[0][0] == 0 else 0
    jpeg = _drop_padding(frame[:prefix_end], warnings)
    has_eoi = jpeg.endswith(JPEG_EOI)
    if records and prefix_end and not jpeg.startswith(JPEG_SOI):
        warnings.append("frame does not start with FFD8")

    completeness: float | None
    if expected is not None:
        is_complete = bool(received) and not holes
        completeness = min(1.0, sum(b - a for a, b in received) / expected)
    else:
        is_complete = bool(received) and not holes and jpeg.startswith(JPEG_SOI) and has_eoi
        completeness = 1.0 if is_complete else None
    return DecodeResult(
        jpeg=jpeg,
        completeness=completeness,
        is_complete=is_complete,
        has_eoi=has_eoi,
        chunk_map=tuple(received),
        gaps=tuple(a for a, _ in holes),
        responses=len(records),
        warnings=tuple(warnings),
        input_format=InputFormat.OFFSETS,
    )
