"""Decoder for files that already are JPEG.

Completeness (docs/DATA_CONTRACT.md): ``transfer`` from the metadata wins when it has both
counters; otherwise the file is whole when it starts with FFD8 and ends with FFD9, and a
cut file is known to hold no image data (completeness 0) when it is empty or ends before the
first SOS marker FFDA: only the header arrived. A file with both markers is still not whole
when its restart markers (FFD0-FFD7, present when the header sets DRI) break their cycle or
their number does not fit the frame size: a piece in the middle was lost or garbled.
Invariants: a contradiction between ``transfer`` and the file markers never changes the
verdict, it only adds a warning; the returned JPEG is the input unchanged.
"""

from __future__ import annotations

import re
import struct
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
DAMAGED = "JPEG data damaged"
_RST = re.compile(rb"\xff([\xd0-\xd7])")


def restart_problem(raw: bytes) -> str | None:
    """Why the restart markers of a baseline JPEG show lost data, ``None`` if they look right.

    Only a single-scan frame with a restart interval is judged; anything else is ``None``.
    """
    interval = mcus = 0
    pos = 2
    while True:
        if pos + 4 > len(raw) or raw[pos] != 0xFF:
            return None
        marker = raw[pos + 1]
        (length,) = struct.unpack_from(">H", raw, pos + 2)
        if marker == 0xDA:
            break
        if marker in (0xC2, 0xC3, 0xD9):
            return None  # progressive or lossless: several scans, not judged
        if marker == 0xDD and pos + 6 <= len(raw):
            (interval,) = struct.unpack_from(">H", raw, pos + 4)
        elif marker in (0xC0, 0xC1) and pos + 10 <= len(raw):
            height, width, count = struct.unpack_from(">HHB", raw, pos + 5)
            # One component is coded in 8x8 blocks whatever its factors say.
            factors = raw[pos + 11 : pos + 10 + 3 * count : 3] if count > 1 else b"\x11"
            h = max((f >> 4 for f in factors), default=1) or 1
            v = max((f & 0x0F for f in factors), default=1) or 1
            mcus = -(-width // (8 * h)) * -(-height // (8 * v))
        pos += 2 + length
    end = raw.rfind(JPEG_EOI)
    data = raw[pos + 2 + length : end]
    if not interval or not mcus or end <= pos or JPEG_SOS in data:
        return None
    found = [m[0] - 0xD0 for m in _RST.findall(data)]
    if any(b != (a + 1) % 8 for a, b in zip(found, found[1:])) or found[:1] not in ([], [0]):
        return f"{DAMAGED}: restart markers out of order"
    expected = -(-mcus // interval) - 1
    if len(found) != expected:
        return f"{DAMAGED}: {len(found)} restart markers instead of {expected}"
    return None


def _marker_problems(has_soi: bool, has_eoi: bool) -> tuple[str, ...]:
    return tuple(msg for ok, msg in ((has_soi, NO_SOI), (has_eoi, NO_EOI)) if not ok)


def has_counters(transfer: TransferInfo | None) -> bool:
    """``transfer`` decides the completeness: both byte counters, a positive total."""
    return (
        transfer is not None
        and transfer.bytes_expected is not None
        and transfer.bytes_received is not None
        and transfer.bytes_expected > 0
    )


def assess_completeness(
    transfer: TransferInfo | None, has_soi: bool, has_eoi: bool
) -> tuple[float | None, bool, tuple[str, ...]]:
    """Return ``(completeness, is_complete, warnings)`` for a plain JPEG file."""
    file_whole = has_soi and has_eoi
    if has_counters(transfer):
        assert (
            transfer is not None and transfer.bytes_expected and transfer.bytes_received is not None
        )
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
        damage = restart_problem(raw) if raw.endswith(JPEG_EOI) else None
        if damage is not None:
            warnings += (damage,)
            if not has_counters(meta.transfer):
                completeness, is_complete = None, False
        return DecodedImage(
            jpeg=raw,
            completeness=completeness,
            is_complete=is_complete,
            warnings=warnings,
            chunk_map=((0, len(raw)),),
        )
