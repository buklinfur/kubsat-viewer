"""FolderSource with ``watch=True``: polling a folder that the radio program writes into."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from kubsat_viewer.core.events import Event, ItemAdded, ItemRemoved, ItemUpdated, SourceError
from kubsat_viewer.core.models import DataKind, Photo, TelemetryLog
from kubsat_viewer.sources import folder as folder_module
from kubsat_viewer.sources.folder import FolderSource
from tests.factories import T0, tmi_line
from tests.vc0706.conftest import make_jpeg
from vc0706 import MAGIC
from vc0706.testing import offsets_record

POLL = 0.02


class Watcher:
    """A watching FolderSource in a thread, with the events it emitted so far."""

    def __init__(self, root: Path) -> None:
        self.source = FolderSource(str(root), watch=True)
        self.events: list[Event] = []
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self.source.start, args=(self._emit,), daemon=True)

    def _emit(self, event: Event) -> None:
        with self._lock:
            self.events.append(event)

    def snapshot(self) -> list[Event]:
        with self._lock:
            return list(self.events)

    def wait_for(self, predicate: Callable[[Event], bool], timeout: float = 5.0) -> Event:
        deadline = time.monotonic() + timeout
        seen = 0
        while time.monotonic() < deadline:
            events = self.snapshot()
            for event in events[seen:]:
                if predicate(event):
                    return event
            seen = len(events)
            time.sleep(POLL / 2)
        raise AssertionError(f"no matching event; got {self.snapshot()}")

    def quiet(self, polls: int = 5) -> list[Event]:
        """Events emitted while nothing changes for a few polls."""
        before = len(self.snapshot())
        time.sleep(POLL * polls)
        return self.snapshot()[before:]


@pytest.fixture
def watch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], Watcher]]:
    monkeypatch.setattr(folder_module, "POLL_INTERVAL", POLL)
    started: list[Watcher] = []

    def start() -> Watcher:
        w = Watcher(tmp_path)
        started.append(w)
        w.thread.start()
        return w

    yield start
    for w in started:
        w.source.stop()
        w.thread.join(5)


def photo_event(kind: type, item_id: str) -> Callable[[Event], bool]:
    return lambda e: isinstance(e, kind) and isinstance(e.item, Photo) and e.item.id == item_id


def write_json(path: Path, data: dict[str, object]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def test_growing_offsets_file_is_updated_until_complete(
    tmp_path: Path, watch: Callable[[], Watcher]
) -> None:
    jpeg = make_jpeg(3)
    padded = jpeg + b"\x00" * (-len(jpeg) % 4)
    chunks = [padded[o : o + 64] for o in range(0, len(padded), 64)]
    write_json(tmp_path / "0007.json", {"contract": 2, "transfer": {"bytes_expected": len(jpeg)}})
    data = tmp_path / "0007.vc0706"
    with data.open("ab") as fh:
        fh.write(MAGIC + offsets_record(0, chunks[0]))
        fh.flush()
        w = watch()
        first = w.wait_for(photo_event(ItemAdded, "0007.vc0706"))
        assert isinstance(first, ItemAdded) and not first.item.is_complete
        last = first.item.completeness or 0.0
        for i, chunk in enumerate(chunks[1:], start=1):
            fh.write(offsets_record(i * 64, chunk))
            fh.flush()  # the writer keeps the file open, as the simulator does
            if i % 10 == 0:
                event = w.wait_for(
                    lambda e: isinstance(e, ItemUpdated)
                    and (e.item.completeness or 0) >= (i + 1) * 64 / len(jpeg) - 1e-9
                )
                assert isinstance(event, ItemUpdated)
                assert (event.item.completeness or 0) > last
                last = event.item.completeness or 0
    done = w.wait_for(lambda e: isinstance(e, ItemUpdated) and e.item.is_complete)
    assert isinstance(done, ItemUpdated) and done.item.jpeg == jpeg


def test_metadata_replaced_updates_and_unchanged_files_stay_quiet(
    tmp_path: Path, watch: Callable[[], Watcher]
) -> None:
    jpeg = make_jpeg(1)
    (tmp_path / "a.jpg").write_bytes(jpeg)
    write_json(tmp_path / "a.json", {"target": "moon"})
    w = watch()
    w.wait_for(photo_event(ItemAdded, "a.jpg"))
    assert w.quiet() == []
    write_json(tmp_path / "a.json", {"target": "mars"})  # same length: inode tells the change
    event = w.wait_for(photo_event(ItemUpdated, "a.jpg"))
    assert isinstance(event, ItemUpdated) and event.item.meta.extra.get("target") == "mars"
    os.utime(tmp_path / "a.jpg", (1_000_000_000, 1_000_000_000))  # touched: only the time
    w.wait_for(
        lambda e: isinstance(e, ItemUpdated)
        and isinstance(e.item, Photo)
        and e.item.file_time is not None
        and e.item.file_time.timestamp() == 1_000_000_000
    )
    assert w.quiet() == []


def test_new_removed_and_late_subfolder(tmp_path: Path, watch: Callable[[], Watcher]) -> None:
    jpeg = make_jpeg(2)
    (tmp_path / "a.jpg").write_bytes(jpeg)
    w = watch()
    w.wait_for(photo_event(ItemAdded, "a.jpg"))
    (tmp_path / "b.jpg").write_bytes(jpeg)
    w.wait_for(photo_event(ItemAdded, "b.jpg"))
    (tmp_path / "Photos").mkdir()
    (tmp_path / "Photos" / "c.jpg").write_bytes(jpeg)
    w.wait_for(photo_event(ItemAdded, "Photos/c.jpg"))
    (tmp_path / "a.jpg").unlink()
    removed = w.wait_for(lambda e: isinstance(e, ItemRemoved))
    assert removed == ItemRemoved(DataKind.PHOTO, "a.jpg")
    assert w.quiet() == []


def test_broken_json_warns_only_until_it_is_fixed(
    tmp_path: Path, watch: Callable[[], Watcher]
) -> None:
    (tmp_path / "a.jpg").write_bytes(make_jpeg(4))
    (tmp_path / "a.json").write_text('{"target": "mo', encoding="utf-8")  # half-written
    w = watch()
    added = w.wait_for(photo_event(ItemAdded, "a.jpg"))
    assert isinstance(added, ItemAdded) and added.item.warnings[0].startswith("metadata ignored")
    (tmp_path / "a.json").write_text('{"target": "moon"}', encoding="utf-8")
    fixed = w.wait_for(photo_event(ItemUpdated, "a.jpg"))
    assert isinstance(fixed, ItemUpdated)
    assert fixed.item.warnings == () and fixed.item.meta.extra.get("target") == "moon"


def test_unreadable_file_is_reported_once(
    tmp_path: Path, watch: Callable[[], Watcher], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.jpg").write_bytes(make_jpeg(5))

    def locked(*_args: object) -> Photo:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(folder_module, "load_photo", locked)
    w = watch()
    w.wait_for(lambda e: isinstance(e, SourceError))
    assert w.quiet() == []
    monkeypatch.undo()
    monkeypatch.setattr(folder_module, "POLL_INTERVAL", POLL)
    with (tmp_path / "a.jpg").open("ab") as fh:
        fh.write(b"\x00")  # the file changes: it is tried again and now works
    w.wait_for(photo_event(ItemAdded, "a.jpg"))


def test_files_no_decoder_knows_are_not_read_again(
    tmp_path: Path, watch: Callable[[], Watcher], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    reads: list[Path] = []
    real = folder_module.read_head

    def counting(path: Path) -> bytes:
        reads.append(path)
        return real(path)

    monkeypatch.setattr(folder_module, "read_head", counting)
    w = watch()
    w.quiet(10)
    assert reads == [tmp_path / "notes.txt"]
    assert w.snapshot() == []


def test_stop_interrupts_the_wait_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(folder_module, "POLL_INTERVAL", 30.0)
    source = FolderSource(str(tmp_path), watch=True)
    thread = threading.Thread(target=source.start, args=(lambda _e: None,), daemon=True)
    thread.start()
    time.sleep(0.1)  # first scan done, now waiting for the next poll
    t0 = time.monotonic()
    source.stop()
    thread.join(5)
    assert not thread.is_alive() and time.monotonic() - t0 < 0.5


def test_without_watch_start_returns_after_the_scan(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(make_jpeg(6))
    events: list[Event] = []
    FolderSource(str(tmp_path)).start(events.append)
    assert [type(e) for e in events] == [ItemAdded]


def test_growing_telemetry_log_is_updated(tmp_path: Path, watch: Callable[[], Watcher]) -> None:
    path = tmp_path / "telemetry.jsonl"
    path.write_text(tmi_line(T0, gyro=[1]) + "\n", encoding="utf-8")
    w = watch()
    w.wait_for(lambda e: isinstance(e, ItemAdded) and isinstance(e.item, TelemetryLog))
    with path.open("a", encoding="utf-8") as fh:
        fh.write(tmi_line(T0, "TMI_11", poll_period=5) + "\n" + '{"timestamp": 4')  # mid-line
    event = w.wait_for(lambda e: isinstance(e, ItemUpdated))
    assert isinstance(event, ItemUpdated) and isinstance(event.item, TelemetryLog)
    assert len(event.item.records) == 2 and event.item.warnings == ()
    path.unlink()
    gone = w.wait_for(lambda e: isinstance(e, ItemRemoved))
    assert gone == ItemRemoved(DataKind.TELEMETRY, "telemetry.jsonl")
