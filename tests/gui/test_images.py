from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.images import FULL, THUMB_SIZE, ImageLoader, decode
from kubsat_viewer.core.models import DataKind
from tests.factories import photo as make_photo


def jpeg(sample_session: Path, rel: str) -> Path:
    return sample_session / rel


def test_decode_full_and_thumbnail(sample_session: Path) -> None:
    path = sample_session / "img_0000.jpg"
    full = decode(path)
    assert (full.width(), full.height()) == (640, 480)
    thumb = decode(path, THUMB_SIZE)
    assert max(thumb.width(), thumb.height()) == THUMB_SIZE


def test_decode_truncated_jpeg(sample_session: Path) -> None:
    image = decode(sample_session / "photos" / "img_0007.jpg")
    assert not image.isNull() and image.width() == 640


def test_decode_garbage_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not a jpeg at all")
    with pytest.raises(Exception):
        decode(bad)


@pytest.fixture
def loader() -> Iterator[ImageLoader]:
    instance = ImageLoader()
    yield instance
    instance.shutdown()


def test_request_then_cached(qtbot: QtBot, loader: ImageLoader, sample_session: Path) -> None:
    p = make_photo("img_0000.jpg")
    p = type(p)(**{**p.__dict__, "path": sample_session / "img_0000.jpg"})
    with qtbot.waitSignal(loader.ready, timeout=5000) as ready:
        assert loader.request(p, THUMB_SIZE) is None
    assert ready.args is not None and ready.args[:2] == [p.id, THUMB_SIZE]
    assert loader.request(p, THUMB_SIZE) is not None
    assert loader.cached(p.id, FULL) is None
    loader.invalidate(p.id)
    assert loader.cached(p.id, THUMB_SIZE) is None
    assert p.kind is DataKind.PHOTO


def test_updated_item_keeps_its_old_image_until_the_new_one(
    qtbot: QtBot, loader: ImageLoader, sample_session: Path
) -> None:
    p = make_photo("img_0001.jpg")
    p = type(p)(**{**p.__dict__, "path": sample_session / "img_0001.jpg"})
    with qtbot.waitSignal(loader.ready, timeout=5000):
        loader.request(p, FULL)
    old = loader.cached(p.id, FULL)
    assert old is not None
    loader.invalidate(p.id)  # the frame grew
    assert loader.cached(p.id, FULL) is None and loader.stale(p.id, FULL) is old
    with qtbot.waitSignal(loader.ready, timeout=5000):
        assert loader.request(p, FULL) is old  # shown while the new one is decoded
    assert loader.stale(p.id, FULL) is None and loader.cached(p.id, FULL) is not None
    loader.invalidate(p.id)
    loader.forget(p.id)  # removed: nothing kept
    assert loader.stale(p.id, FULL) is None


def test_failure_is_reported_once(qtbot: QtBot, loader: ImageLoader, tmp_path: Path) -> None:
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"garbage")
    p = make_photo("bad.jpg")
    p = type(p)(**{**p.__dict__, "path": bad})
    with qtbot.waitSignal(loader.failed, timeout=5000):
        loader.request(p, FULL)
    assert loader.failure(p.id, FULL)
    with qtbot.assertNotEmitted(loader.failed, wait=100):
        assert loader.request(p, FULL) is None


def test_lru_capacity(qtbot: QtBot, sample_session: Path) -> None:
    loader = ImageLoader(full_capacity=2)
    try:
        photos = []
        for name in ["img_0000.jpg", "img_0001.jpg", "img_0002.jpg"]:
            p = make_photo(name)
            photos.append(type(p)(**{**p.__dict__, "path": sample_session / name}))
        for p in photos:
            with qtbot.waitSignal(loader.ready, timeout=5000):
                loader.request(p, FULL)
        assert loader.cached(photos[0].id, FULL) is None
        assert loader.cached(photos[2].id, FULL) is not None
    finally:
        loader.shutdown()


def test_loader_prefers_assembled_bytes(
    qtbot: QtBot, loader: ImageLoader, sample_session: Path, tmp_path: Path
) -> None:
    data = (sample_session / "img_0000.jpg").read_bytes()
    p = make_photo("raw.vc0706")
    # The file on disk is not a JPEG at all; only Photo.jpeg is.
    (tmp_path / "raw.vc0706").write_bytes(b"\x76\x00\x32\x00\x00not a jpeg")
    p = type(p)(**{**p.__dict__, "path": tmp_path / "raw.vc0706", "jpeg": data})
    with qtbot.waitSignal(loader.ready, timeout=5000) as ready:
        loader.request(p, FULL)
    assert ready.args is not None and ready.args[2].width() == 640
