"""Registry of decoders: picks the decoder for a file by signature, then by extension.

Invariants: names are unique; lookup order is registration order; a signature match always
wins over an extension match. Built-in decoders are registered below, one line each.
"""

from __future__ import annotations

from pathlib import Path

from kubsat_viewer.decoders.base import Decoder
from kubsat_viewer.decoders.jpeg import JpegDecoder
from kubsat_viewer.decoders.vc0706_adapter import Vc0706Decoder

_decoders: list[Decoder] = []


def register(decoder: Decoder) -> None:
    if any(d.name == decoder.name for d in _decoders):
        raise ValueError(f"decoder {decoder.name!r} is already registered")
    _decoders.append(decoder)


def find(path: Path, head: bytes) -> Decoder | None:
    """Decoder for ``path`` whose first bytes are ``head``; ``None`` if nobody knows it."""
    for decoder in _decoders:
        if decoder.matches(path, head):
            return decoder
    suffix = path.suffix.lower()
    for decoder in _decoders:
        if suffix in decoder.extensions:
            return decoder
    return None


def available() -> list[str]:
    return [d.name for d in _decoders]


# --- built-in decoders ---------------------------------------------------------------------
register(JpegDecoder())
register(Vc0706Decoder())
