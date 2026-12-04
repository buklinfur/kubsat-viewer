"""The Decoder port and its result.

Invariants:
- ``DecodedImage`` is immutable. ``completeness`` follows ``Photo.completeness``: a fraction
  in 0..1, or ``None`` when it cannot be known.
- ``chunk_map`` lists received byte ranges of the frame as half-open ``[start, end)``,
  sorted, disjoint and merged (adjacent ranges are joined). Ranges may lie past the end of
  ``jpeg``, which holds only what can be shown: the frame up to its first hole.
- ``gaps`` lists frame offsets after which data was lost; a frame with gaps is never
  complete, whatever its markers say. A gap inside a received range is a loss whose position
  is unknown; a gap at the end of one starts a hole that ``chunk_map`` shows in place.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from kubsat_viewer.core.models import PhotoMeta

HEAD_SIZE = 16  # bytes a source reads to let decoders recognise a file

ByteRanges = tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class DecodedImage:
    jpeg: bytes = field(repr=False)
    completeness: float | None
    is_complete: bool
    warnings: tuple[str, ...] = ()
    chunk_map: ByteRanges = ()
    gaps: tuple[int, ...] = ()


class Decoder(Protocol):
    @property
    def name(self) -> str:
        """Unique registry name, e.g. ``"jpeg"``."""
        ...

    @property
    def extensions(self) -> tuple[str, ...]:
        """Lower-case file suffixes with the dot, used when no signature matches."""
        ...

    def matches(self, path: Path, head: bytes) -> bool:
        """True if ``head`` (first ``HEAD_SIZE`` bytes) carries this format's signature."""
        ...

    def decode(self, raw: bytes, meta: PhotoMeta) -> DecodedImage:
        """Recover a JPEG from the whole file content; never raises on bad data."""
        ...
