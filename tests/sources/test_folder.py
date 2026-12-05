from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from kubsat_viewer.core.events import Event, ItemAdded, SourceError
from kubsat_viewer.core.models import Photo, PhotoMeta, TelemetryLog
from kubsat_viewer.decoders import registry as decoder_registry
from kubsat_viewer.decoders.base import DecodedImage
from tests.factories import T0, tmi_line, write_stand_folder
from tests.vc0706.conftest import make_jpeg
from vc0706.testing import make_stream
from kubsat_viewer.sources import folder as folder_module
from kubsat_viewer.sources.base import SourceOpenError
from kubsat_viewer.sources.folder import FolderSource

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9"


def scan(root: Path) -> tuple[list[Photo], list[SourceError]]:
    events: list[Event] = []
    FolderSource(str(root)).start(events.append)
    photos = [e.item for e in events if isinstance(e, ItemAdded) and isinstance(e.item, Photo)]
    errors = [e for e in events if isinstance(e, SourceError)]
    assert len(photos) + len(errors) == len(events)
    return photos, errors


def test_missing_folder_raises_open_error(tmp_path: Path) -> None:
    with pytest.raises(SourceOpenError):
        FolderSource(str(tmp_path / "nope"))


def test_file_instead_of_folder_raises_open_error(tmp_path: Path) -> None:
    f = tmp_path / "file.jpg"
    f.write_bytes(JPEG)
    with pytest.raises(SourceOpenError):
        FolderSource(str(f))


def test_empty_folder(tmp_path: Path) -> None:
    assert scan(tmp_path) == ([], [])


def test_finds_jpegs_in_root_and_photos_any_case(tmp_path: Path) -> None:
    (tmp_path / "photos").mkdir()
    (tmp_path / "other").mkdir()
    for rel in ["b.jpg", "a.JPG", "c.jpeg", "photos/d.JPEG", "other/x.jpg"]:
        (tmp_path / rel).write_bytes(JPEG)
    (tmp_path / "notes.txt").write_text("v12 not a photo", encoding="utf-8")
    (tmp_path / "e.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    photos, errors = scan(tmp_path)
    assert errors == []
    assert [p.id for p in photos] == ["a.JPG", "b.jpg", "c.jpeg", "photos/d.JPEG"]
    assert all(p.is_complete and p.completeness == 1.0 for p in photos)
    assert photos[-1].path == tmp_path / "photos" / "d.JPEG"


def test_photos_subfolder_name_is_case_insensitive(tmp_path: Path) -> None:
    (tmp_path / "Photos").mkdir()
    (tmp_path / "Photos" / "a.jpg").write_bytes(JPEG)
    photos, _ = scan(tmp_path)
    assert [p.id for p in photos] == ["Photos/a.jpg"]


def test_directory_named_like_jpeg_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "dir.jpg").mkdir()
    assert scan(tmp_path) == ([], [])


def test_metadata_is_attached(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    (tmp_path / "a.json").write_text(json.dumps({"target": "moon"}), encoding="utf-8")
    (tmp_path / "b.jpg").write_bytes(JPEG)
    (tmp_path / "B.JSON").write_text(json.dumps({"target": "earth"}), encoding="utf-8")
    (tmp_path / "c.jpg").write_bytes(JPEG)
    photos, _ = scan(tmp_path)
    assert [p.meta.extra.get("target") for p in photos] == ["moon", "earth", None]
    assert photos[2].warnings == ()


def test_broken_json_photo_still_shown(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    (tmp_path / "a.json").write_text("{oops", encoding="utf-8")
    photos, errors = scan(tmp_path)
    assert errors == []
    assert len(photos) == 1
    assert photos[0].warnings and photos[0].warnings[0].startswith("metadata ignored")


def test_truncated_jpeg_without_transfer(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(make_jpeg()[:2000])
    (tmp_path / "tiny.jpg").write_bytes(b"\xff")
    photos, _ = scan(tmp_path)
    assert len(photos) == 2
    for p in photos:
        assert not p.is_complete and p.completeness is None
        assert "JPEG is truncated: no FFD9 end marker" in p.warnings


def test_stand_folder(tmp_path: Path) -> None:
    photos, errors = scan(write_stand_folder(tmp_path))
    assert not errors
    found = {p.id: (p.is_complete, p.completeness, p.received_bytes) for p in photos}
    assert found["photo_3.jpg"][:2] == found["photo_10.jpg"][:2] == (True, 1.0)
    assert found["photo_1.jpg"][:2] == found["photo_5.bin"][:2] == (False, None)
    assert found["photo_5.bin"][2] == 4096
    assert found["photo_4.bin"] == (False, 0.0, 256)  # header only
    assert found["photo_6.bin"] == (False, 0.0, 0)  # empty
    assert len(found) == 7


def test_transfer_overrides_file_check(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG[:20])
    meta = {"transfer": {"bytes_expected": 40, "bytes_received": 20}}
    (tmp_path / "a.json").write_text(json.dumps(meta), encoding="utf-8")
    (photo,), _ = scan(tmp_path)
    assert photo.completeness == 0.5 and not photo.is_complete
    assert photo.warnings == ("partial transfer: 20 of 40 bytes received",)


def test_unreadable_jpeg_becomes_source_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    (tmp_path / "b.jpg").write_bytes(JPEG)
    real = folder_module.read_head

    def flaky(path: Path) -> bytes:
        if path.name == "a.jpg":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(folder_module, "read_head", flaky)
    photos, errors = scan(tmp_path)
    assert [p.id for p in photos] == ["b.jpg"]
    assert len(errors) == 1 and errors[0].path == str(tmp_path / "a.jpg")
    assert not errors[0].fatal


def test_unreadable_metadata_becomes_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")
    real_read = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self.suffix == ".json":
            raise PermissionError(13, "Permission denied")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    (photo,), errors = scan(tmp_path)
    assert errors == []
    assert photo.warnings == ("metadata ignored: cannot read a.json: Permission denied",)


def test_unlistable_root_is_fatal_source_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = FolderSource(str(tmp_path))

    def denied(path: object) -> object:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "scandir", denied)
    events: list[Event] = []
    source.start(events.append)
    assert len(events) == 1
    assert isinstance(events[0], SourceError) and events[0].fatal


def test_stop_before_start_emits_nothing(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    source = FolderSource(str(tmp_path))
    source.stop()
    events: list[Event] = []
    source.start(events.append)
    assert events == []


def test_stop_during_scan_interrupts(tmp_path: Path) -> None:
    for i in range(20):
        (tmp_path / f"{i:02d}.jpg").write_bytes(JPEG)
    source = FolderSource(str(tmp_path))
    events: list[Event] = []

    def emit(event: Event) -> None:
        events.append(event)
        if len(events) == 3:
            source.stop()

    source.start(emit)
    assert len(events) == 3


def test_stop_from_another_thread(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"{i}.jpg").write_bytes(JPEG)
    source = FolderSource(str(tmp_path))
    first = threading.Event()
    release = threading.Event()
    events: list[Event] = []

    def emit(event: Event) -> None:
        events.append(event)
        first.set()
        release.wait(5)

    worker = threading.Thread(target=source.start, args=(emit,))
    worker.start()
    assert first.wait(5)
    source.stop()
    release.set()
    worker.join(5)
    assert not worker.is_alive()
    assert len(events) == 1


def test_signature_wins_over_extension(tmp_path: Path) -> None:
    (tmp_path / "frame.bin").write_bytes(JPEG)
    (tmp_path / "frame.json").write_text(json.dumps({"target": "moon"}), encoding="utf-8")
    (photo,), errors = scan(tmp_path)
    assert errors == []
    assert photo.id == "frame.bin" and photo.meta.extra.get("target") == "moon"
    assert photo.jpeg is None  # plain JPEG: bytes stay on disk


def test_unknown_files_are_skipped_silently(tmp_path: Path) -> None:
    (tmp_path / "log.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "meta.json").write_text("{}", encoding="utf-8")
    assert scan(tmp_path) == ([], [])


def test_temporary_files_are_never_photos(tmp_path: Path) -> None:
    (tmp_path / "0007.json.tmp").write_text("{}", encoding="utf-8")
    (tmp_path / "0008.jpg.tmp").write_bytes(JPEG)  # signature alone must not make it a photo
    assert scan(tmp_path) == ([], [])


def test_vc0706_stream_is_found_and_assembled(tmp_path: Path) -> None:
    jpeg = make_jpeg(5)
    stream = make_stream(jpeg)
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "0007.vc0706").write_bytes(stream)
    cut = stream[: len(stream) * 6 // 10]
    (tmp_path / "0008.vc0706").write_bytes(cut)
    meta = {"target": "moon", "transfer": {"bytes_expected": len(jpeg)}}
    (tmp_path / "0008.json").write_text(json.dumps(meta), encoding="utf-8")
    photos, errors = scan(tmp_path)
    assert errors == []
    by_id = {p.id: p for p in photos}
    full, partial = by_id["photos/0007.vc0706"], by_id["0008.vc0706"]
    assert full.is_complete and full.completeness == 1.0 and full.jpeg == jpeg
    assert partial.meta.extra.get("target") == "moon" and not partial.is_complete
    assert partial.completeness is not None and 0.5 < partial.completeness < 0.7
    assert partial.jpeg is not None and partial.chunk_map == ((0, len(partial.jpeg)),)


def test_photo_gets_decoder_results(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    (photo,), _ = scan(tmp_path)
    assert photo.chunk_map == ((0, len(JPEG)),)
    assert photo.gaps == ()


class _ConvertingDecoder:
    """Pretends to assemble a JPEG from a foreign format."""

    name = "fake"
    extensions = (".fake",)

    def matches(self, path: Path, head: bytes) -> bool:
        return False

    def decode(self, raw: bytes, meta: PhotoMeta) -> DecodedImage:
        if raw == b"boom":
            raise RuntimeError("decoder bug")
        return DecodedImage(jpeg=JPEG, completeness=None, is_complete=False, warnings=("w",))


def test_assembled_bytes_are_kept_and_decoder_bugs_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        decoder_registry, "_decoders", [*decoder_registry._decoders, _ConvertingDecoder()]
    )
    (tmp_path / "a.fake").write_bytes(b"raw camera bytes")
    (tmp_path / "b.fake").write_bytes(b"boom")
    photos, errors = scan(tmp_path)
    assert [p.id for p in photos] == ["a.fake"]
    assert photos[0].jpeg == JPEG and photos[0].warnings == ("w",)
    assert photos[0].completeness is None
    assert len(errors) == 1 and "decoder bug" in errors[0].message


def test_telemetry_log_is_an_item_and_file_time_is_set(tmp_path: Path) -> None:
    (tmp_path / "photo_1.jpg").write_bytes(make_jpeg(1))
    os.utime(tmp_path / "photo_1.jpg", (1_800_000_000, 1_800_000_000))
    lines = [tmi_line(T0, gyro=[1, 2, 3]), "garbage", tmi_line(T0, "TMI_11", poll_period=5)]
    (tmp_path / "telemetry.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    events: list[Event] = []
    FolderSource(str(tmp_path)).start(events.append)
    items = [e.item for e in events if isinstance(e, ItemAdded)]
    logs = [i for i in items if isinstance(i, TelemetryLog)]
    photos = [i for i in items if isinstance(i, Photo)]
    assert [log.id for log in logs] == ["telemetry.jsonl"]
    assert [r.type for r in logs[0].records] == ["TMI_8", "TMI_11"]
    assert logs[0].warnings == ("line 2: invalid JSON",)
    assert photos[0].file_time is not None and photos[0].file_time.timestamp() == 1_800_000_000
