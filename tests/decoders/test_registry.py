from __future__ import annotations

from pathlib import Path

import pytest

from kubsat_viewer.core.models import PhotoMeta
from kubsat_viewer.decoders import registry
from kubsat_viewer.decoders.base import DecodedImage, Decoder
from kubsat_viewer.decoders.jpeg import JpegDecoder

JPEG_HEAD = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01"


class Magic:
    name = "magic"
    extensions = (".mag",)

    def matches(self, path: Path, head: bytes) -> bool:
        return head.startswith(b"MAGIC")

    def decode(self, raw: bytes, meta: PhotoMeta) -> DecodedImage:
        return DecodedImage(jpeg=b"", completeness=None, is_complete=False)


@pytest.fixture
def with_magic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_decoders", list(registry._decoders))
    registry.register(Magic())


def test_jpeg_is_builtin() -> None:
    assert registry.available()[0] == "jpeg"
    decoder: Decoder = JpegDecoder()  # protocol conformance checked by mypy
    assert decoder.name == "jpeg"


def test_find_by_extension_case_insensitive() -> None:
    found = registry.find(Path("A.JPEG"), b"")
    assert found is not None and found.name == "jpeg"


@pytest.mark.usefixtures("with_magic")
def test_signature_wins_over_extension() -> None:
    found = registry.find(Path("photo.jpg"), b"MAGIC....")
    assert found is not None and found.name == "magic"
    found = registry.find(Path("frame.mag"), JPEG_HEAD)
    assert found is not None and found.name == "jpeg"


@pytest.mark.usefixtures("with_magic")
def test_extension_fallback_for_new_decoder() -> None:
    found = registry.find(Path("x.MAG"), b"garbage")
    assert found is not None and found.name == "magic"


def test_unknown_file() -> None:
    assert registry.find(Path("notes.txt"), b"hello") is None
    assert registry.find(Path("noext"), b"") is None


@pytest.mark.usefixtures("with_magic")
def test_duplicate_name_rejected() -> None:
    with pytest.raises(ValueError):
        registry.register(Magic())
