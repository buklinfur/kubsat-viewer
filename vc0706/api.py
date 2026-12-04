"""One-call decoding of a whole VC0706 recording.

Invariant: ``decode(data)`` equals feeding ``data`` to a fresh ``Assembler`` in any split.
"""

from __future__ import annotations

from vc0706.assembler import Assembler, DecodeResult


def decode(
    data: bytes, *, serial: int | None = None, expected_length: int | None = None
) -> DecodeResult:
    assembler = Assembler(serial=serial, expected_length=expected_length)
    assembler.feed(data)
    return assembler.result()
