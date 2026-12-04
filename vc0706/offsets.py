"""Parse the OFFSETS recording format: JPEG chunks with their explicit frame offsets.

File layout (all numbers big-endian, as in the VC0706 protocol)::

    "VC0706O1"                          8-byte magic, once
    offset u32 | length u16 | data      one record per received READ_FBUF chunk, repeated

The receiving program appends a record per chunk as it arrives, so the file may end inside a
record; records may come in any order and repeat an offset (a re-requested chunk).

Invariants:
- ``parse`` never raises and is a pure function of the bytes. It returns complete records in
  file order; an unfinished last record is left out with a warning (it will be complete on a
  later read).
- A record that cannot be real (zero length, offset at or past the limit) means the writer
  lost sync, so nothing after it can be trusted: parsing stops there with a warning. Data
  running past the limit is *not* a reason to stop: the last READ_FBUF of a frame normally
  reads a full chunk beyond its end; the assembler crops it.
"""

from __future__ import annotations

from dataclasses import dataclass

MAGIC = b"VC0706O1"
RECORD_HEADER = 6  # offset u32 + length u16
DEFAULT_LIMIT = 1 << 20  # no camera frame is near 1 MiB; used when the frame length is unknown


@dataclass(frozen=True)
class Record:
    position: int  # file offset of the record header
    offset: int  # offset of ``data`` in the frame
    data: bytes


def looks_like_offsets(data: bytes) -> bool:
    """True if ``data`` starts with the magic, or is a non-empty beginning of it.

    A file the writer has just created may hold only part of the magic; comparing every
    available byte keeps a raw stream that happens to start alike (the camera's power-up
    text ``VC0703 1.00``) out.
    """
    n = min(len(data), len(MAGIC))
    return n > 0 and data[:n] == MAGIC[:n]


def parse(data: bytes, limit: int | None = None) -> tuple[list[Record], list[str]]:
    """Complete records of an OFFSETS file and warnings about what was left out.

    ``limit`` is the frame length if known; a record starting at or past it is garbage.
    Without it, a record reaching past ``DEFAULT_LIMIT`` is garbage.
    """
    if not data.startswith(MAGIC):
        if looks_like_offsets(data):
            return [], []  # the writer has not finished the magic yet
        return [], [f"no {MAGIC.decode('ascii')} header: not an OFFSETS recording"]
    bound = limit if limit is not None and limit > 0 else DEFAULT_LIMIT
    records: list[Record] = []
    warnings: list[str] = []
    pos = len(MAGIC)
    while pos < len(data):
        left = len(data) - pos
        if left < RECORD_HEADER:
            warnings.append(f"unfinished record at byte {pos} ignored ({left} header bytes)")
            break
        offset = int.from_bytes(data[pos : pos + 4], "big")
        length = int.from_bytes(data[pos + 4 : pos + RECORD_HEADER], "big")
        if length == 0 or offset >= bound or (limit is None and offset + length > bound):
            problem = "zero length" if length == 0 else f"offset {offset}, length {length}"
            warnings.append(
                f"garbage record at byte {pos} ({problem}, frame limit {bound}); "
                f"the remaining {left} bytes are ignored"
            )
            break
        end = pos + RECORD_HEADER + length
        if end > len(data):
            got = left - RECORD_HEADER
            warnings.append(f"unfinished record at byte {pos} ignored ({got} of {length} bytes)")
            break
        records.append(Record(pos, offset, data[pos + RECORD_HEADER : end]))
        pos = end
    return records, warnings
