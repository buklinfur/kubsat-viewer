"""The generator and the folder source together: every contract case shows up."""

from __future__ import annotations

from pathlib import Path

from kubsat_viewer.core.analysis import summarize
from kubsat_viewer.core.events import Event, ItemAdded
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from kubsat_viewer.sources.folder import FolderSource
from tools import make_sample_session as gen


def load(root: Path) -> SessionStore:
    store = SessionStore()
    events: list[Event] = []
    FolderSource(str(root)).start(events.append)
    for e in events:
        store.apply(e)
    assert all(isinstance(e, ItemAdded) for e in events)
    return store


def test_sample_session_covers_contract_cases(tmp_path: Path) -> None:
    assert gen.main([str(tmp_path / "s")]) == 0
    store = load(tmp_path / "s")
    photos = {p.id: p for p in store.items(DataKind.PHOTO)}
    assert len(photos) == 14

    assert photos["img_0003.jpg"].meta.taken_at is None  # no JSON
    assert photos["img_0003.jpg"].warnings == ()
    assert photos["img_0005.jpg"].warnings[0].startswith("metadata ignored")
    truncated = photos["photos/img_0007.jpg"]
    assert not truncated.is_complete and truncated.completeness is not None
    assert 0.45 < truncated.completeness < 0.55
    extra = photos["photos/img_0009.jpg"].meta.extra
    assert set(extra) == {"sensors.gyro", "radio.rssi", "radio.snr"}
    bad = photos["photos/img_0010.jpg"]
    assert any(w.startswith("sensors.wheel_rpm") for w in bad.warnings)
    assert bad.meta.taken_at is not None  # naive time accepted as local
    assert "photos/img_0011.JPEG" in photos

    full = photos["photos/img_0012.vc0706"]
    assert full.is_complete and full.completeness == 1.0 and full.jpeg is not None
    assert full.jpeg.startswith(b"\xff\xd8") and full.jpeg.endswith(b"\xff\xd9")
    cut = photos["photos/img_0013.vc0706"]
    assert not cut.is_complete and cut.completeness is not None
    assert 0.5 < cut.completeness < 0.7
    assert cut.chunk_map == ((0, len(cut.jpeg or b"")),)

    v2 = {p.id for p in photos.values() if p.meta.contract == 2}
    assert len(v2) == len(gen.V2_LINKS)
    assert all(p.meta.warnings == () for p in photos.values() if p.id in v2)
    assert cut.meta.transfer is not None and cut.meta.transfer.in_progress

    summary = summarize(store.items(DataKind.PHOTO))
    assert summary.partial == 2
    assert summary.transfer.photos == len(gen.V2_LINKS) - 1  # the running one has no end
    assert summary.transfer.rate is not None and 30 < summary.transfer.rate < 75
    assert summary.transfer.retry_ratio is not None and 0 < summary.transfer.retry_ratio < 0.2
    assert summary.with_position == 12
    assert summary.targets == len(gen.TARGETS)


def test_generator_is_deterministic(tmp_path: Path) -> None:
    a = gen.make_session(tmp_path / "a")
    b = gen.make_session(tmp_path / "b")
    assert [p.read_bytes() for p in a] == [p.read_bytes() for p in b]
