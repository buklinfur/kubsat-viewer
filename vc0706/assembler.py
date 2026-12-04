"""Incremental assembly of one JPEG frame from a VC0706 stream.

Invariants:
- ``feed`` only appends; every property is a pure function of all bytes fed so far, so the
  result never depends on how the stream was split (including mid-header splits).
- Zero bytes after the last FFD9 are camera padding (reads are multiples of 4) and dropped.
- ``is_complete`` means FFD8 at the start, FFD9 at the end, no known gap and, when the
  expected length is known, not fewer bytes than expected. A gap is an error response or
  non-echo noise between two data responses, or a response whose length differs from the
  host's usual chunk length (the last one may only be shorter): some data was lost there,
  and an FFD9 at the end does not prove otherwise.
- ``completeness`` is ``received / expected_length`` (at most 1) when the expected length is
  known; otherwise 1.0 for a complete frame and ``None`` ("unknown") for anything else.
- ``chunk_map`` holds merged received ranges ``[start, end)`` of ``jpeg``. A raw UART stream
  has no offsets, so it is one range; where data was lost is reported by ``gaps``.
"""

from __future__ import annotations

import enum
from collections import Counter
from dataclasses import dataclass, field

from vc0706.frames import CutHeader, Response, Skipped, parse

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


class InputFormat(enum.Enum):
    RAW_UART = "raw_uart"  # bytes as received from the camera UART, framing included
    OFFSETS = "offsets"  # reserved: chunks with explicit offsets, format not agreed yet


@dataclass(frozen=True)
class DecodeResult:
    jpeg: bytes = field(repr=False)
    completeness: float | None
    is_complete: bool
    has_eoi: bool
    chunk_map: tuple[tuple[int, int], ...]
    gaps: tuple[int, ...]
    responses: int
    warnings: tuple[str, ...]


class Assembler:
    def __init__(
        self,
        input_format: InputFormat = InputFormat.RAW_UART,
        serial: int | None = None,
        expected_length: int | None = None,
    ) -> None:
        if input_format is not InputFormat.RAW_UART:
            raise NotImplementedError(f"input format {input_format.value} is not supported yet")
        self.input_format = input_format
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
            self._result = _assemble(bytes(self._buffer), self.serial, self.expected_length)
        return self._result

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

    end = data.rfind(JPEG_EOI)
    if end >= 0 and len(data) > end + 2 and not any(data[end + 2 :]):
        padding = len(data) - end - 2
        del data[end + 2 :]
        warnings.append(f"dropped {padding} zero padding bytes after FFD9")
    jpeg = bytes(data)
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
