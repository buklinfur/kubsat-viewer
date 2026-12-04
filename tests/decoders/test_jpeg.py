from __future__ import annotations

from pathlib import Path

import pytest

from kubsat_viewer.core.models import PhotoMeta, TransferInfo
from kubsat_viewer.decoders.jpeg import NO_EOI, NO_SOI, JpegDecoder, assess_completeness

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
    assert d.extensions == (".jpg", ".jpeg")


def test_decode_full() -> None:
    result = JpegDecoder().decode(JPEG, PhotoMeta())
    assert result.jpeg is JPEG
    assert (result.completeness, result.is_complete, result.warnings) == (1.0, True, ())
    assert result.chunk_map == ((0, len(JPEG)),)
    assert result.gaps == ()


def test_decode_truncated() -> None:
    result = JpegDecoder().decode(JPEG[:20], PhotoMeta())
    assert (result.completeness, result.is_complete) == (None, False)
    assert result.warnings == (NO_EOI,)
    assert result.chunk_map == ((0, 20),)


def test_decode_uses_transfer_from_meta() -> None:
    meta = PhotoMeta(transfer=TransferInfo(len(JPEG) * 2, 20))
    result = JpegDecoder().decode(JPEG[:20], meta)
    assert result.completeness == pytest.approx(20 / (len(JPEG) * 2))
    assert not result.is_complete


def test_decode_empty() -> None:
    result = JpegDecoder().decode(b"", PhotoMeta())
    assert not result.is_complete and result.chunk_map == ()
