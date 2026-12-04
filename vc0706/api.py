"""One-call decoding of a whole VC0706 recording.

Invariant: ``decode(data)`` equals feeding ``data`` to a fresh ``Assembler`` in any split.
"""

from __future__ import annotations

from vc0706.assembler import Assembler, DecodeResult, InputFormat


def decode(
    data: bytes,
    *,
    input_format: InputFormat | None = None,
    serial: int | None = None,
    expected_length: int | None = None,
) -> DecodeResult:
    """Assemble a whole recording; ``input_format=None`` detects it from the first bytes."""
    assembler = Assembler(input_format, serial=serial, expected_length=expected_length)
    assembler.feed(data)
    return assembler.result()
