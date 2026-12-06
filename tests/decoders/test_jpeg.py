from __future__ import annotations

from pathlib import Path

import pytest

from kubsat_viewer.core.models import PhotoMeta, TransferInfo
from kubsat_viewer.decoders import registry
from kubsat_viewer.decoders.jpeg import (
    DAMAGED,
    EMPTY,
    HEADER_ONLY,
    NO_EOI,
    NO_SOI,
    JpegDecoder,
    assess_completeness,
    restart_problem,
)
from tests.vc0706.conftest import make_jpeg

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9"


# --- completeness rules (moved from tests/core/test_contract.py) --------------------------


def test_completeness_from_transfer() -> None:
    assert assess_completeness(TransferInfo(100, 100), True, True) == (1.0, True, ())
    fraction, complete, warnings = assess_completeness(TransferInfo(100, 25), True, False)
    assert (fraction, complete) == (0.25, False)
    assert warnings == ("partial transfer: 25 of 100 bytes received",)


def test_completeness_clamped_to_one() -> None:
    assert assess_completeness(TransferInfo(100, 150), True, False)[:2] == (1.0, True)


@pytest.mark.parametrize(
    "transfer",
    [None, TransferInfo(), TransferInfo(100, None), TransferInfo(None, 5), TransferInfo(0, 0)],
)
def test_completeness_falls_back_to_file(transfer: TransferInfo | None) -> None:
    assert assess_completeness(transfer, True, True) == (1.0, True, ())
    fraction, complete, warnings = assess_completeness(transfer, True, False)
    assert fraction is None and not complete
    assert warnings == (NO_EOI,)


def test_missing_start_marker_is_not_whole() -> None:
    assert assess_completeness(None, False, True) == (None, False, (NO_SOI,))
    assert assess_completeness(None, False, False)[2] == (NO_SOI, NO_EOI)


def test_transfer_wins_over_file_but_contradiction_is_warned() -> None:
    fraction, complete, warnings = assess_completeness(TransferInfo(100, 100), True, False)
    assert (fraction, complete) == (1.0, True)
    assert len(warnings) == 1 and "contradicts" in warnings[0] and NO_EOI in warnings[0]
    fraction, complete, warnings = assess_completeness(TransferInfo(100, 50), True, True)
    assert (fraction, complete) == (0.5, False)
    assert warnings[-1] == "transfer reports a partial frame but the JPEG has both markers"


# --- decoder ------------------------------------------------------------------------------


def test_matches_signature_only() -> None:
    d = JpegDecoder()
    assert d.matches(Path("x.bin"), JPEG[:16])
    assert not d.matches(Path("x.jpg"), b"")
    assert not d.matches(Path("x.jpg"), b"v12 text")
    assert d.extensions == (".jpg", ".jpeg", ".bin")


def test_decode_full() -> None:
    result = JpegDecoder().decode(JPEG, PhotoMeta())
    assert result.jpeg is JPEG
    assert (result.completeness, result.is_complete, result.warnings) == (1.0, True, ())
    assert result.chunk_map == ((0, len(JPEG)),)
    assert result.gaps == ()


def test_decode_truncated() -> None:
    cut = make_jpeg()[:2000]
    result = JpegDecoder().decode(cut, PhotoMeta())
    assert (result.completeness, result.is_complete) == (None, False)
    assert result.warnings == (NO_EOI,)
    assert result.chunk_map == ((0, 2000),)


def test_decode_uses_transfer_from_meta() -> None:
    meta = PhotoMeta(transfer=TransferInfo(len(JPEG) * 2, 20))
    result = JpegDecoder().decode(JPEG[:20], meta)
    assert result.completeness == pytest.approx(20 / (len(JPEG) * 2))
    assert not result.is_complete


def test_decode_empty() -> None:
    result = JpegDecoder().decode(b"", PhotoMeta())
    assert not result.is_complete and result.chunk_map == ()
    assert result.completeness == 0.0 and result.warnings == (EMPTY,)


def test_header_only_has_no_image_data() -> None:
    header = make_jpeg()[:256]  # the stand's photo_4.bin: cut before FFDA
    result = JpegDecoder().decode(header, PhotoMeta())
    assert result.completeness == 0.0 and not result.is_complete
    assert result.warnings == (NO_EOI, HEADER_ONLY) and result.chunk_map == ((0, 256),)


def test_bin_files_are_plain_jpeg() -> None:
    assert registry.find(Path("photo_6.bin"), b"") is not None
    assert registry.find(Path("photo_6.bin"), b"").name == "jpeg"  # type: ignore[union-attr]


# --- data lost inside a file with both markers -------------------------------------------


def _with_restarts() -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.effect_noise((160, 120), 40).convert("RGB").save(
        buffer, "JPEG", quality=90, restart_marker_rows=1
    )
    return buffer.getvalue()


def test_restart_markers_in_order_are_whole() -> None:
    raw = _with_restarts()
    assert restart_problem(raw) is None and restart_problem(make_jpeg()) is None
    assert JpegDecoder().decode(raw, PhotoMeta()).is_complete


def test_lost_piece_between_restart_markers_is_damage() -> None:
    raw = _with_restarts()
    first = raw.index(b"\xff\xd1")
    lost = raw[:first] + raw[raw.index(b"\xff\xd3", first) :]  # two intervals gone
    decoded = JpegDecoder().decode(lost, PhotoMeta())
    assert (decoded.is_complete, decoded.completeness) == (False, None)
    assert decoded.warnings == (f"{DAMAGED}: restart markers out of order",)

    swapped = raw.replace(b"\xff\xd2", b"\xff\xd5", 1)
    assert restart_problem(swapped) == f"{DAMAGED}: restart markers out of order"
    cut_tail = raw[: raw.index(b"\xff\xd6")] + b"\xff\xd9"  # the last intervals are gone
    assert restart_problem(cut_tail) == f"{DAMAGED}: 6 restart markers instead of 7"


def test_damage_does_not_override_transfer() -> None:
    raw = _with_restarts().replace(b"\xff\xd2", b"\xff\xd5", 1)
    meta = PhotoMeta(transfer=TransferInfo(len(raw), len(raw)))
    decoded = JpegDecoder().decode(raw, meta)
    assert decoded.is_complete and decoded.warnings == (f"{DAMAGED}: restart markers out of order",)
