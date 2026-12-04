"""Synthetic VC0706 streams for tests, demos and checks of a radio link.

Invariants: deterministic for given arguments; standard library only. ``make_stream`` reads
the JPEG like a real host: in chunks of one fixed length (``chunk``, a multiple of 4), the
last one shorter; the camera pads it with zeros to a multiple of 4. Each chunk is framed as
a READ_FBUF response. ``random_chunks=True`` instead draws chunk sizes 32..256 from ``seed``;
such streams are for tests of parsing only (the assembler treats uneven chunks as losses).
"""

from __future__ import annotations

import random

from vc0706.frames import CMD_READ_FBUF, COMMAND_SYNC, SYNC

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
    if chunk <= 0 or chunk % 4:
        raise ValueError(f"chunk must be a positive multiple of 4, got {chunk}")
    padded = jpeg + b"\x00" * (-len(jpeg) % 4)
    if random_chunks:
        sizes = chunk_sizes(len(padded), random.Random(seed))
    else:
        sizes = [chunk] * (len(padded) // chunk) + (
            [len(padded) % chunk] if len(padded) % chunk else []
        )
    out: list[bytes] = []
    offset = 0
    for size in sizes:
        data = padded[offset : offset + size]
        prefix = read_fbuf_command(offset, len(data), serial) if echo else b""
        out.append(prefix + frame_response(data, serial))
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
