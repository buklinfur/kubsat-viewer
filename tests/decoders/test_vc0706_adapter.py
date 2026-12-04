from __future__ import annotations

from pathlib import Path

import pytest

from kubsat_viewer.core.models import PhotoMeta, TransferInfo
from kubsat_viewer.decoders import registry
from kubsat_viewer.decoders.vc0706_adapter import Vc0706Decoder, has_response_header
from tests.vc0706.conftest import make_jpeg
from vc0706 import MAGIC
from vc0706.testing import error_response, make_offsets, make_responses, make_stream


@pytest.fixture(scope="module")
def jpeg() -> bytes:
    return make_jpeg(11)


def test_full_frame(jpeg: bytes) -> None:
    result = Vc0706Decoder().decode(make_stream(jpeg), PhotoMeta())
    assert result.jpeg == jpeg
    assert (result.completeness, result.is_complete) == (1.0, True)
    assert result.chunk_map == ((0, len(jpeg)),) and result.gaps == ()


def test_partial_frame_without_metadata_has_unknown_share(jpeg: bytes) -> None:
    stream = make_stream(jpeg)
    result = Vc0706Decoder().decode(stream[: len(stream) // 2], PhotoMeta())
    assert not result.is_complete and result.completeness is None
    assert jpeg.startswith(result.jpeg)


def test_expected_length_comes_from_metadata(jpeg: bytes) -> None:
    stream = make_stream(jpeg)
    cut = stream[: len(stream) * 6 // 10]
    meta = PhotoMeta(transfer=TransferInfo(bytes_expected=len(jpeg)))
    result = Vc0706Decoder().decode(cut, meta)
    assert result.completeness == pytest.approx(len(result.jpeg) / len(jpeg))
    assert 0.5 < (result.completeness or 0) < 0.7
    assert result.chunk_map == ((0, len(result.jpeg)),)


def test_gap_is_passed_through(jpeg: bytes) -> None:
    parts = make_responses(jpeg, seed=3)
    stream = b"".join(parts[:2]) + error_response(1) + b"".join(parts[3:])
    result = Vc0706Decoder().decode(stream, PhotoMeta())
    assert not result.is_complete and len(result.gaps) == 1
    assert any("gap after offset" in w for w in result.warnings)


def test_no_responses_is_reported() -> None:
    result = Vc0706Decoder().decode(b"nothing", PhotoMeta())
    assert result.jpeg == b"" and not result.is_complete
    assert "no camera READ_FBUF responses found" in result.warnings


def test_signature_and_extension(jpeg: bytes) -> None:
    stream = make_stream(jpeg, echo=False)
    assert has_response_header(stream[:16])
    assert not has_response_header(b"v12 is a version")  # 76 31 32 but no 00 00
    assert not has_response_header(b"")
    found = registry.find(Path("capture.bin"), stream[:16])
    assert found is not None and found.name == "vc0706"
    # A recording that starts with a 16-byte command echo is found by its extension.
    found = registry.find(Path("0007.VC0706"), make_stream(jpeg)[:16])
    assert found is not None and found.name == "vc0706"
    jpeg_decoder = registry.find(Path("0007.vc0706"), jpeg[:16])
    assert jpeg_decoder is not None and jpeg_decoder.name == "jpeg"  # signature wins


def test_offsets_recording_by_signature_with_holes_in_place(jpeg: bytes) -> None:
    data = make_offsets(jpeg, loss=0.3, seed=2, retry=False)
    found = registry.find(Path("capture.bin"), data[:16])
    assert found is not None and found.name == "vc0706"
    meta = PhotoMeta(transfer=TransferInfo(bytes_expected=len(jpeg)))
    result = Vc0706Decoder().decode(data, meta)
    assert not result.is_complete and len(result.chunk_map) > 1
    assert result.gaps and result.gaps[0] == result.chunk_map[0][1]
    assert jpeg.startswith(result.jpeg) and len(result.jpeg) == result.gaps[0]


def test_freshly_created_offsets_file(jpeg: bytes) -> None:
    for data in (MAGIC[:3], MAGIC):
        result = Vc0706Decoder().decode(data, PhotoMeta())
        assert result.jpeg == b"" and not result.is_complete
        assert result.warnings == ("no chunk records received yet",)
