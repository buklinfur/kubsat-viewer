"""Synthetic VC0706 streams for tests, demos and checks of a radio link.

Invariants: deterministic for a given seed; standard library only. ``make_stream`` reads the
JPEG in chunks whose sizes are multiples of 4, pads the last chunk with zeros like the camera
does, and frames each chunk as a READ_FBUF response.
"""

from __future__ import annotations

import random

from vc0706.frames import CMD_READ_FBUF, COMMAND_SYNC, SYNC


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
    jpeg: bytes, *, seed: int = 0, serial: int = 0, echo: bool = True
) -> list[bytes]:
    """One byte string per READ_FBUF exchange (echo + response), in order."""
    rng = random.Random(seed)
    padded = jpeg + b"\x00" * (-len(jpeg) % 4)
    out: list[bytes] = []
    offset = 0
    for size in chunk_sizes(len(padded), rng):
        chunk = padded[offset : offset + size]
        chunk += b"\x00" * (-len(chunk) % 4)
        prefix = read_fbuf_command(offset, size, serial) if echo else b""
        out.append(prefix + frame_response(chunk, serial))
        offset += size
    return out


def make_stream(jpeg: bytes, *, seed: int = 0, serial: int = 0, echo: bool = True) -> bytes:
    return b"".join(make_responses(jpeg, seed=seed, serial=serial, echo=echo))
