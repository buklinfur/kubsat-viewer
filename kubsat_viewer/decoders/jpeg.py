"""Decoder for files that already are JPEG.

Completeness (docs/DATA_CONTRACT.md): ``transfer`` from the metadata wins when it has both
counters; otherwise the file is whole when it starts with FFD8 and ends with FFD9, and a
cut file is known to hold no image data (completeness 0) when it is empty or ends before the
first SOS marker FFDA: only the header arrived.
Invariants: a contradiction between ``transfer`` and the file markers never changes the
verdict, it only adds a warning; the returned JPEG is the input unchanged.
"""

from __future__ import annotations

from pathlib import Path

from kubsat_viewer.core.models import PhotoMeta, TransferInfo
from kubsat_viewer.decoders.base import DecodedImage

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
JPEG_SOS = b"\xff\xda"
_SIGNATURE = b"\xff\xd8\xff"

NO_EOI = "JPEG is truncated: no FFD9 end marker"
NO_SOI = "JPEG has no FFD8 start marker"
EMPTY = "file is empty"
HEADER_ONLY = "JPEG header only: no image data (no FFDA marker)"


def _marker_problems(has_soi: bool, has_eoi: bool) -> tuple[str, ...]:
    return tuple(msg for ok, msg in ((has_soi, NO_SOI), (has_eoi, NO_EOI)) if not ok)


def assess_completeness(
    transfer: TransferInfo | None, has_soi: bool, has_eoi: bool
) -> tuple[float | None, bool, tuple[str, ...]]:
    """Return ``(completeness, is_complete, warnings)`` for a plain JPEG file."""
    file_whole = has_soi and has_eoi
    if (
        transfer is not None
        and transfer.bytes_expected is not None
        and transfer.bytes_received is not None
        and transfer.bytes_expected > 0
    ):
        got, total = transfer.bytes_received, transfer.bytes_expected
        fraction = min(1.0, got / total)
        if fraction < 1.0:
            warnings: tuple[str, ...] = (f"partial transfer: {got} of {total} bytes received",)
            if file_whole:
                warnings += ("transfer reports a partial frame but the JPEG has both markers",)
            return fraction, False, warnings
        if not file_whole:
            return (
                1.0,
                True,
                (
                    "transfer reports the whole frame but the file contradicts it: "
                    + "; ".join(_marker_problems(has_soi, has_eoi)),
                ),
            )
        return 1.0, True, ()
    if file_whole:
        return 1.0, True, ()
    return None, False, _marker_problems(has_soi, has_eoi)


class JpegDecoder:
    name = "jpeg"
    # .bin: the stand software saves plain JPEG under it; empty files are found by extension.
    extensions = (".jpg", ".jpeg", ".bin")

    def matches(self, path: Path, head: bytes) -> bool:
        return head.startswith(_SIGNATURE)

    def decode(self, raw: bytes, meta: PhotoMeta) -> DecodedImage:
        if not raw:
            return DecodedImage(jpeg=raw, completeness=0.0, is_complete=False, warnings=(EMPTY,))
        completeness, is_complete, warnings = assess_completeness(
            meta.transfer, raw.startswith(JPEG_SOI), raw.endswith(JPEG_EOI)
        )
        if completeness is None and raw.startswith(JPEG_SOI) and JPEG_SOS not in raw:
            completeness, warnings = 0.0, warnings + (HEADER_ONLY,)
        return DecodedImage(
            jpeg=raw,
            completeness=completeness,
            is_complete=is_complete,
            warnings=warnings,
            chunk_map=((0, len(raw)),),
        )
