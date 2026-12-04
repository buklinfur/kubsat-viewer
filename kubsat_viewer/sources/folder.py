"""FolderSource: a session folder of files that some registered decoder understands.

Layout and rules: docs/DATA_CONTRACT.md. The source answers "where are the bytes"; the
format is decided by ``decoders.registry`` from the first bytes and the extension.
Invariants:
- Emits one ``ItemAdded`` per decodable file, root folder first, then ``photos/``, each in
  name order, so repeated scans produce the same sequence.
- ``<stem>.json`` next to any decodable file is its metadata; ``*.json`` files themselves
  and ``*.tmp`` files (half-written, see the atomic write rule) are never offered to
  decoders. Files no decoder knows are skipped with a debug log line.
- File-system problems become ``SourceError`` events; a file that cannot be read is
  skipped with a ``SourceError``, while unreadable metadata only adds a warning. A decoder
  that raises despite its contract is reported the same way and never stops the scan.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
from pathlib import Path

from kubsat_viewer.core.contract import parse_meta
from kubsat_viewer.core.events import Emit, ItemAdded, SourceError
from kubsat_viewer.core.models import Photo
from kubsat_viewer.decoders import registry as decoders
from kubsat_viewer.decoders.base import HEAD_SIZE, Decoder
from kubsat_viewer.sources.base import SourceOpenError

log = logging.getLogger(__name__)

PHOTOS_SUBDIR = "photos"
META_SUFFIX = ".json"
TEMP_SUFFIX = ".tmp"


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
    )


class FolderSource:
    name = "folder"

    def __init__(self, uri: str) -> None:
        self.root = Path(uri)
        if not self.root.is_dir():
            raise SourceOpenError(f"not a folder: {self.root}")
        self._stopped = threading.Event()

    def stop(self) -> None:
        self._stopped.set()

    def start(self, emit: Emit) -> None:
        log.info("Scanning %s", self.root)
        count = 0
        for directory in self._directories(emit):
            if self._stopped.is_set():
                break
            count += self._scan_directory(directory, emit)
        stopped = " (stopped)" if self._stopped.is_set() else ""
        log.info("Scan of %s finished: %d photos%s", self.root, count, stopped)

    def _directories(self, emit: Emit) -> list[Path]:
        try:
            subdirs = sorted(
                entry.path
                for entry in os.scandir(self.root)
                if entry.name.lower() == PHOTOS_SUBDIR and entry.is_dir()
            )
        except OSError as exc:
            emit(SourceError(f"cannot list folder: {exc.strerror}", str(self.root), fatal=True))
            return []
        return [self.root, *(Path(p) for p in subdirs)]

    def _scan_directory(self, directory: Path, emit: Emit) -> int:
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError as exc:
            emit(SourceError(f"cannot list folder: {exc.strerror}", str(directory)))
            return 0
        json_files = {
            e.name.lower(): Path(e.path) for e in entries if e.name.lower().endswith(META_SUFFIX)
        }
        count = 0
        for entry in entries:
            if self._stopped.is_set():
                break
            path = Path(entry.path)
            if path.suffix.lower() in (META_SUFFIX, TEMP_SUFFIX):
                continue
            try:
                if not entry.is_file():
                    continue
                decoder = decoders.find(path, read_head(path))
                if decoder is None:
                    log.debug("No decoder for %s, skipped", path)
                    continue
                meta_file = json_files.get(f"{path.stem}{META_SUFFIX}".lower())
                photo = load_photo(self.root, path, meta_file, decoder)
            except OSError as exc:
                emit(SourceError(f"cannot read file: {exc.strerror or exc}", str(path)))
                continue
            except Exception as exc:
                log.exception("Decoder failed on %s", path)
                emit(SourceError(f"decoder failed: {exc}", str(path)))
                continue
            emit(ItemAdded(photo))
            count += 1
        return count
