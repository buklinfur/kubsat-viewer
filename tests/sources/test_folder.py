from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from kubsat_viewer.core.events import Event, ItemAdded, SourceError
from kubsat_viewer.core.models import Photo
from kubsat_viewer.sources import folder as folder_module
from kubsat_viewer.sources.base import SourceOpenError
from kubsat_viewer.sources.folder import FolderSource

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9"


def scan(root: Path) -> tuple[list[Photo], list[SourceError]]:
    events: list[Event] = []
    FolderSource(str(root)).start(events.append)
    photos = [e.item for e in events if isinstance(e, ItemAdded)]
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
    for rel in ["b.jpg", "a.JPG", "c.jpeg", "photos/d.JPEG", "other/x.jpg", "notes.txt", "e.png"]:
        (tmp_path / rel).write_bytes(JPEG)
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
    assert [p.meta.target for p in photos] == ["moon", "earth", None]
    assert photos[2].warnings == ()


def test_broken_json_photo_still_shown(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG)
    (tmp_path / "a.json").write_text("{oops", encoding="utf-8")
    photos, errors = scan(tmp_path)
    assert errors == []
    assert len(photos) == 1
    assert photos[0].warnings and photos[0].warnings[0].startswith("metadata ignored")


def test_truncated_jpeg_without_transfer(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(JPEG[:20])
    (tmp_path / "tiny.jpg").write_bytes(b"\xff")
    (tmp_path / "zero.jpg").write_bytes(b"")
    photos, _ = scan(tmp_path)
    for p in photos:
        assert not p.is_complete and p.completeness is None
        assert "JPEG is truncated: no FFD9 end marker" in p.warnings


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
    real = folder_module._file_ends_with_eoi

    def flaky(path: Path) -> bool:
        if path.name == "a.jpg":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(folder_module, "_file_ends_with_eoi", flaky)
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
