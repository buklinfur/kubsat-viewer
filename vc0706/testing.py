"""Synthetic VC0706 recordings for tests, demos, the downlink simulator and the radio team.

Invariants: deterministic for given arguments; standard library only. The host reads the
JPEG like a real one: in chunks of one fixed length (``chunk``, a multiple of 4), the last
one shorter; the camera pads it with zeros to a multiple of 4.

- RAW_UART: ``make_stream`` frames each chunk as a READ_FBUF response (``raw_exchange``).
  ``random_chunks=True`` instead draws chunk sizes 32..256 from ``seed``; such streams are
  for tests of parsing only (the assembler treats uneven chunks as losses).
- OFFSETS: ``plan_exchanges`` decides, from ``seed``, which requests are lost and re-requested;
  ``offsets_record`` encodes one received chunk; ``make_offsets`` writes a whole file. The
  plan is format-independent, so a writer can pace it and encode it either way.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from vc0706.frames import CMD_READ_FBUF, COMMAND_SYNC, SYNC
from vc0706.offsets import MAGIC

DEFAULT_CHUNK = 64


def header(serial: int = 0, status: int = 0) -> bytes:
    return bytes([SYNC, serial, CMD_READ_FBUF, status, 0])


def frame_response(data: bytes, serial: int = 0) -> bytes:
    return header(serial) + data + header(serial)


def error_response(code: int, serial: int = 0) -> bytes:
    return header(serial, code)


def read_fbuf_command(offset: int, length: int, serial: int = 0) -> bytes:
    """The READ_FBUF command as the host sends it (seen as an echo in some recordings)."""
    args = b"\x00\x0a" + offset.to_bytes(4, "big") + length.to_bytes(4, "big") + b"\x00\x0a"
    return bytes([COMMAND_SYNC, serial, CMD_READ_FBUF, len(args)]) + args


def raw_exchange(offset: int, data: bytes, serial: int = 0, echo: bool = True) -> bytes:
    """One READ_FBUF exchange as UART bytes: optional command echo + framed response."""
    prefix = read_fbuf_command(offset, len(data), serial) if echo else b""
    return prefix + frame_response(data, serial)


def _check_chunk(chunk: int) -> None:
    if chunk <= 0 or chunk % 4:
        raise ValueError(f"chunk must be a positive multiple of 4, got {chunk}")


def _padded(jpeg: bytes) -> bytes:
    return jpeg + b"\x00" * (-len(jpeg) % 4)


def chunk_sizes(total: int, rng: random.Random, low: int = 32, high: int = 256) -> list[int]:
    """Random chunk sizes, multiples of 4 in ``[low, high]``, covering ``total`` bytes."""
    sizes: list[int] = []
    covered = 0
    while covered < total:
        size = rng.randrange(low, high + 1, 4)
        sizes.append(size)
        covered += size
    return sizes


def make_responses(
    jpeg: bytes,
    *,
    chunk: int = DEFAULT_CHUNK,
    random_chunks: bool = False,
    seed: int = 0,
    serial: int = 0,
    echo: bool = True,
) -> list[bytes]:
    """One byte string per READ_FBUF exchange (echo + response), in order."""
    _check_chunk(chunk)
    padded = _padded(jpeg)
    if random_chunks:
        sizes = chunk_sizes(len(padded), random.Random(seed))
    else:
        sizes = [chunk] * (len(padded) // chunk) + (
            [len(padded) % chunk] if len(padded) % chunk else []
        )
    out: list[bytes] = []
    offset = 0
    for size in sizes:
        out.append(raw_exchange(offset, padded[offset : offset + size], serial, echo))
        offset += size
    return out


def make_stream(
    jpeg: bytes,
    *,
    chunk: int = DEFAULT_CHUNK,
    random_chunks: bool = False,
    seed: int = 0,
    serial: int = 0,
    echo: bool = True,
) -> bytes:
    return b"".join(
        make_responses(
            jpeg, chunk=chunk, random_chunks=random_chunks, seed=seed, serial=serial, echo=echo
        )
    )


@dataclass(frozen=True)
class Exchange:
    """One READ_FBUF request of the host and its fate on the radio link."""

    offset: int
    data: bytes = field(repr=False)
    lost: bool  # no answer arrived (timeout or error)
    retry: bool  # a repeated request for a chunk lost before


def plan_exchanges(
    jpeg: bytes,
    *,
    chunk: int = DEFAULT_CHUNK,
    loss: float = 0.0,
    seed: int = 0,
    retry: bool = True,
    max_attempts: int = 5,
    retry_after: int | None = None,
) -> list[Exchange]:
    """All requests for one frame in the order the host sends them.

    Every chunk is requested once in frame order, each lost with probability ``loss``. With
    ``retry``, lost chunks are requested again until they arrive or were tried
    ``max_attempts`` times: with ``retry_after=None`` in rounds after the first pass (the
    whole frame first, then the holes); with ``retry_after=N`` a lost chunk is re-requested
    after ``N`` further requests, so holes close while the frame is still arriving.
    """
    _check_chunk(chunk)
    if not 0.0 <= loss <= 1.0:
        raise ValueError(f"loss must be within 0..1, got {loss}")
    if retry_after is not None and retry_after < 0:
        raise ValueError(f"retry_after must not be negative, got {retry_after}")
    rng = random.Random(seed)
    padded = _padded(jpeg)
    chunks = [(offset, padded[offset : offset + chunk]) for offset in range(0, len(padded), chunk)]
    if retry and retry_after is not None:
        return _interleaved(chunks, loss, rng, retry_after, max_attempts)
    plan = [Exchange(offset, data, rng.random() < loss, False) for offset, data in chunks]
    pending = [e for e in plan if e.lost] if retry else []
    for _ in range(max_attempts - 1):
        if not pending:
            break
        again = [Exchange(e.offset, e.data, rng.random() < loss, True) for e in pending]
        plan += again
        pending = [e for e in again if e.lost]
    return plan


def _interleaved(
    chunks: list[tuple[int, bytes]],
    loss: float,
    rng: random.Random,
    after: int,
    max_attempts: int,
) -> list[Exchange]:
    plan: list[Exchange] = []
    queue: list[tuple[int, int, int, bytes]] = []  # due request number, attempts, offset, data

    def send(offset: int, data: bytes, attempts: int, retry: bool) -> None:
        lost = rng.random() < loss
        plan.append(Exchange(offset, data, lost, retry))
        if lost and attempts < max_attempts:
            queue.append((len(plan) + after, attempts + 1, offset, data))  # due grows: sorted

    for offset, data in chunks:
        send(offset, data, 1, False)
        while queue and queue[0][0] <= len(plan):
            _, attempts, again, again_data = queue.pop(0)
            send(again, again_data, attempts, True)
    while queue:
        _, attempts, again, again_data = queue.pop(0)
        send(again, again_data, attempts, True)
    return plan


def offsets_record(offset: int, data: bytes) -> bytes:
    """One OFFSETS record: offset u32 BE, length u16 BE, data."""
    if not 0 < len(data) <= 0xFFFF:
        raise ValueError(f"record data must be 1..65535 bytes, got {len(data)}")
    return offset.to_bytes(4, "big") + len(data).to_bytes(2, "big") + data


def make_offsets(
    jpeg: bytes,
    *,
    chunk: int = DEFAULT_CHUNK,
    loss: float = 0.0,
    seed: int = 0,
    retry: bool = True,
    max_attempts: int = 5,
) -> bytes:
    """A whole OFFSETS file: the magic and a record for every chunk that arrived."""
    plan = plan_exchanges(
        jpeg, chunk=chunk, loss=loss, seed=seed, retry=retry, max_attempts=max_attempts
    )
    return MAGIC + b"".join(offsets_record(e.offset, e.data) for e in plan if not e.lost)
