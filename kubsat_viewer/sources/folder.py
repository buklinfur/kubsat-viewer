"""FolderSource: a session folder of files that some registered decoder understands.

Layout and rules: docs/DATA_CONTRACT.md. The source answers "where are the bytes"; the
format is decided by ``decoders.registry`` from the first bytes and the extension.

Invariants:
- The first scan emits one ``ItemAdded`` per decodable file, root folder first, then
  ``photos/``, each in name order, so repeated scans produce the same sequence.
- With ``watch`` the folder is then polled every ``POLL_INTERVAL`` seconds (D-020) until
  ``stop()``: a new file -> ``ItemAdded``; a changed file or a changed/added/removed
  ``.json`` -> the file is decoded again and ``ItemUpdated`` is emitted if the photo differs;
  a vanished file -> ``ItemRemoved``. Unchanged files are never read again. A file that is
  being written is decoded as it is: decoders tolerate partial data.
- A change is noticed by ``(size, mtime_ns, inode)`` from ``os.stat`` taken *before* reading,
  so a file that changes while it is read is read again on the next poll. ``os.stat``, not
  the cached ``DirEntry.stat``: on Windows the directory entry of a file another process
  keeps open is updated lazily.
- ``<stem>.json`` next to any decodable file is its metadata; ``*.json`` files themselves
  and ``*.tmp`` files (half-written, see the atomic write rule) are never offered to
  decoders. ``*.jsonl`` files are telemetry logs (one ``TelemetryLog`` item each) and are
  watched like photos. Files no decoder knows are skipped with a debug log line.
- File-system problems become ``SourceError`` events; a file that cannot be read is
  skipped with a ``SourceError`` (once per state of the file, not on every poll), while
  unreadable metadata only adds a warning. A decoder that raises despite its contract is
  reported the same way and never stops the scan. A folder that cannot be listed while
  watching removes nothing: its photos stay until it can be listed again.
- ``stop()`` ends a scan or the waiting between polls at once.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from kubsat_viewer.core.contract import parse_meta
from kubsat_viewer.core.events import (
    Emit,
    Item,
    ItemAdded,
    ItemRemoved,
    ItemUpdated,
    SourceError,
)
from kubsat_viewer.core.models import Photo, TelemetryLog
from kubsat_viewer.core.telemetry import parse_log
from kubsat_viewer.decoders import registry as decoders
from kubsat_viewer.decoders.base import HEAD_SIZE, Decoder
from kubsat_viewer.sources.base import SourceOpenError

log = logging.getLogger(__name__)

PHOTOS_SUBDIR = "photos"
META_SUFFIX = ".json"
TELEMETRY_SUFFIX = ".jsonl"
TEMP_SUFFIX = ".tmp"
POLL_INTERVAL = 0.5  # seconds between polls while watching; read at every wait (tests patch it)


def read_head(path: Path) -> bytes:
    with path.open("rb") as fh:
        return fh.read(HEAD_SIZE)


def load_photo(root: Path, path: Path, meta_file: Path | None, decoder: Decoder) -> Photo:
    """Build a ``Photo`` from files on disk. Raises ``OSError`` only if ``path`` is unreadable."""
    raw = path.read_bytes()
    meta_warnings: tuple[str, ...] = ()
    meta_raw: bytes | None = None
    if meta_file is not None:
        try:
            meta_raw = meta_file.read_bytes()
        except OSError as exc:
            meta_warnings = (f"metadata ignored: cannot read {meta_file.name}: {exc.strerror}",)
    meta = parse_meta(meta_raw)
    if meta_warnings:
        meta = dataclasses.replace(meta, warnings=meta.warnings + meta_warnings)
    decoded = decoder.decode(raw, meta)
    mtime = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    return Photo(
        id=path.relative_to(root).as_posix(),
        path=path,
        meta=meta,
        completeness=decoded.completeness,
        is_complete=decoded.is_complete,
        warnings=meta.warnings + decoded.warnings,
        chunk_map=decoded.chunk_map,
        gaps=decoded.gaps,
        # Keep bytes in memory only when they are not simply the file (D-015).
        jpeg=None if decoded.jpeg == raw else decoded.jpeg,
        file_time=mtime,
    )


def load_log(root: Path, path: Path) -> TelemetryLog:
    """Build a ``TelemetryLog`` from a JSON Lines file. Raises ``OSError`` if unreadable."""
    records, warnings = parse_log(path.read_bytes())
    return TelemetryLog(
        id=path.relative_to(root).as_posix(), path=path, records=records, warnings=warnings
    )


_Stamp = tuple[int, int, int]  # size, mtime_ns, inode


def _stamp(path: Path) -> _Stamp:
    st = os.stat(path)
    return (st.st_size, st.st_mtime_ns, st.st_ino)


@dataclass(frozen=True)
class _Known:
    stamps: tuple[_Stamp, _Stamp | None]  # the file and its metadata when it was read
    item: Item


class FolderSource:
    name = "folder"

    def __init__(self, uri: str, *, watch: bool = False) -> None:
        self.root = Path(uri)
        if not self.root.is_dir():
            raise SourceOpenError(f"not a folder: {self.root}")
        self.watch = watch
        self._stopped = threading.Event()
        self._known: dict[Path, _Known] = {}
        # Files left out at a given state: unreadable/failing ones (already reported) and
        # ones no decoder knows. They are looked at again only when the state changes.
        self._skipped: dict[Path, tuple[_Stamp, _Stamp | None]] = {}
        self._unlisted: set[Path] = set()  # folders whose listing failed while watching

    def stop(self) -> None:
        self._stopped.set()

    def start(self, emit: Emit) -> None:
        log.info("Scanning %s", self.root)
        count = self._poll(emit, initial=True)
        stopped = " (stopped)" if self._stopped.is_set() else ""
        log.info("Scan of %s finished: %d items%s", self.root, count, stopped)
        if not self.watch or self._stopped.is_set():
            return
        log.info("Watching %s every %.1f s", self.root, POLL_INTERVAL)
        while not self._stopped.wait(POLL_INTERVAL):
            self._poll(emit, initial=False)
        log.info("Stopped watching %s", self.root)

    def _poll(self, emit: Emit, *, initial: bool) -> int:
        """One pass over the folders; returns how many items were added."""
        directories = self._directories(emit, initial)
        if directories is None:
            return 0
        seen: set[Path] = set()
        added = 0
        for directory in directories:
            if self._stopped.is_set():
                return added
            entries = self._list(directory, emit, initial)
            if entries is None:
                continue
            added += self._scan_entries(entries, seen, emit)
        if self._stopped.is_set():
            return added
        for path in sorted(p for p in self._known if p not in seen):
            if path.parent not in self._unlisted:
                item = self._known.pop(path).item
                emit(ItemRemoved(item.kind, item.id))
        for path in [p for p in self._skipped if p not in seen]:
            del self._skipped[path]
        return added

    def _directories(self, emit: Emit, initial: bool) -> list[Path] | None:
        try:
            subdirs = sorted(
                entry.path
                for entry in os.scandir(self.root)
                if entry.name.lower() == PHOTOS_SUBDIR and entry.is_dir()
            )
        except OSError as exc:
            if initial:
                emit(SourceError(f"cannot list folder: {exc.strerror}", str(self.root), fatal=True))
            elif self.root not in self._unlisted:
                log.warning("Cannot list %s: %s", self.root, exc.strerror)
            self._unlisted.add(self.root)
            return None
        self._unlisted.discard(self.root)
        return [self.root, *(Path(p) for p in subdirs)]

    def _list(self, directory: Path, emit: Emit, initial: bool) -> list[os.DirEntry[str]] | None:
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError as exc:
            if directory not in self._unlisted:
                emit(SourceError(f"cannot list folder: {exc.strerror}", str(directory)))
            self._unlisted.add(directory)
            return None
        self._unlisted.discard(directory)
        return entries

    def _scan_entries(self, entries: list[os.DirEntry[str]], seen: set[Path], emit: Emit) -> int:
        json_files = {
            e.name.lower(): Path(e.path) for e in entries if e.name.lower().endswith(META_SUFFIX)
        }
        added = 0
        for entry in entries:
            if self._stopped.is_set():
                break
            path = Path(entry.path)
            if path.suffix.lower() in (META_SUFFIX, TEMP_SUFFIX):
                continue
            try:
                if not entry.is_file():
                    continue
                seen.add(path)
                meta_file = json_files.get(f"{path.stem}{META_SUFFIX}".lower())
                stamps = (_stamp(path), self._meta_stamp(meta_file))
            except OSError:
                continue  # vanished between listing and stat; the next poll decides
            known = self._known.get(path)
            if (known is not None and known.stamps == stamps) or self._skipped.get(path) == stamps:
                continue
            item = self._load(path, meta_file, stamps, emit)
            if item is None:
                if known is not None:  # was an item, no longer decodable or readable
                    del self._known[path]
                    emit(ItemRemoved(known.item.kind, known.item.id))
                continue
            self._known[path] = _Known(stamps, item)
            if known is None:
                emit(ItemAdded(item))
                added += 1
            elif item != known.item:
                emit(ItemUpdated(item))
        return added

    @staticmethod
    def _meta_stamp(meta_file: Path | None) -> _Stamp | None:
        if meta_file is None:
            return None
        try:
            return _stamp(meta_file)
        except OSError:
            return None  # load_photo reports it as a warning

    def _load(
        self, path: Path, meta_file: Path | None, stamps: tuple[_Stamp, _Stamp | None], emit: Emit
    ) -> Item | None:
        try:
            if path.suffix.lower() == TELEMETRY_SUFFIX:
                item: Item = load_log(self.root, path)
            else:
                decoder = decoders.find(path, read_head(path))
                if decoder is None:
                    log.debug("No decoder for %s, skipped", path)
                    self._skipped[path] = stamps
                    return None
                item = load_photo(self.root, path, meta_file, decoder)
        except OSError as exc:
            emit(SourceError(f"cannot read file: {exc.strerror or exc}", str(path)))
            self._skipped[path] = stamps
            return None
        except Exception as exc:
            log.exception("Decoder failed on %s", path)
            emit(SourceError(f"decoder failed: {exc}", str(path)))
            self._skipped[path] = stamps
            return None
        self._skipped.pop(path, None)
        return item
