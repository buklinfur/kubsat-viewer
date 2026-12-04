"""Adapter from the standalone ``vc0706`` package to the ``Decoder`` port.

Invariants: this is the only module of ``kubsat_viewer`` that imports ``vc0706`` (enforced by
tests/test_layers.py). It adds no parsing of its own: the input format (OFFSETS or raw UART) is
detected by ``vc0706``, the expected frame length comes from the metadata
``transfer.bytes_expected`` when present, everything else from ``vc0706.decode``.
"""

from __future__ import annotations

from pathlib import Path

from vc0706 import MAGIC, InputFormat
from vc0706 import decode as decode_stream

from kubsat_viewer.core.models import PhotoMeta
from kubsat_viewer.decoders.base import DecodedImage

_SYNC, _READ_FBUF = 0x76, 0x32


def has_response_header(head: bytes) -> bool:
    """True if ``head`` contains a successful READ_FBUF header ``76 ?? 32 00 00``.

    The trailing zeros keep text files (``v12…``) from being mistaken for camera streams.
    """
    return any(
        head[i] == _SYNC and head[i + 2] == _READ_FBUF and head[i + 3] == 0 and head[i + 4] == 0
        for i in range(len(head) - 4)
    )


class Vc0706Decoder:
    name = "vc0706"
    extensions = (".vc0706",)

    def matches(self, path: Path, head: bytes) -> bool:
        return head.startswith(MAGIC) or has_response_header(head)

    def decode(self, raw: bytes, meta: PhotoMeta) -> DecodedImage:
        expected = meta.transfer.bytes_expected if meta.transfer is not None else None
        result = decode_stream(raw, expected_length=expected)
        warnings = result.warnings
        if result.responses == 0:
            if result.input_format is InputFormat.OFFSETS:
                warnings += ("no chunk records received yet",)
            else:
                warnings += ("no camera READ_FBUF responses found",)
        return DecodedImage(
            jpeg=result.jpeg,
            completeness=result.completeness,
            is_complete=result.is_complete,
            warnings=warnings,
            chunk_map=result.chunk_map,
            gaps=result.gaps,
        )
