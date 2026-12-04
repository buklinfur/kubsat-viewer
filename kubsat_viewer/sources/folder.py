"""FolderSource: a session folder of JPEG files with optional JSON metadata.

Layout and rules: docs/DATA_CONTRACT.md. Invariants:
- Emits one ``ItemAdded`` per photo, root folder first, then ``photos/``, each in name
  order, so repeated scans produce the same sequence.
- File-system problems become ``SourceError`` events; a photo whose JPEG cannot be read
  is skipped with a ``SourceError``, while unreadable metadata only adds a warning.
- Reads only the last bytes of each JPEG; decoding images is not the source's job.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
from pathlib import Path

from kubsat_viewer.core.contract import JPEG_EOI, assess_completeness, parse_meta
from kubsat_viewer.core.events import Emit, ItemAdded, SourceError
from kubsat_viewer.core.models import Photo
from kubsat_viewer.sources.base import SourceOpenError

log = logging.getLogger(__name__)

PHOTO_SUFFIXES = frozenset({".jpg", ".jpeg"})
PHOTOS_SUBDIR = "photos"


def _file_ends_with_eoi(path: Path) -> bool:
    with path.open("rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        if size < len(JPEG_EOI):
            return False
        fh.seek(-len(JPEG_EOI), os.SEEK_END)
        return fh.read(len(JPEG_EOI)) == JPEG_EOI


def load_photo(root: Path, jpeg: Path, meta_file: Path | None) -> Photo:
    """Build a ``Photo`` from files on disk. Raises ``OSError`` only if the JPEG is unreadable."""
    has_eoi = _file_ends_with_eoi(jpeg)
    meta_warnings: tuple[str, ...] = ()
    raw: bytes | None = None
    if meta_file is not None:
        try:
            raw = meta_file.read_bytes()
        except OSError as exc:
            meta_warnings = (f"metadata ignored: cannot read {meta_file.name}: {exc.strerror}",)
    meta = parse_meta(raw)
    if meta_warnings:
        meta = dataclasses.replace(meta, warnings=meta.warnings + meta_warnings)
    completeness, is_complete, file_warnings = assess_completeness(meta.transfer, has_eoi)
    return Photo(
        id=jpeg.relative_to(root).as_posix(),
        path=jpeg,
        meta=meta,
        completeness=completeness,
        is_complete=is_complete,
        warnings=meta.warnings + file_warnings,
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
        log.info(
            "Scan of %s finished: %d photos%s",
            self.root,
            count,
            " (stopped)" if self._stopped.is_set() else "",
        )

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
            e.name.lower(): Path(e.path) for e in entries if e.name.lower().endswith(".json")
        }
        count = 0
        for entry in entries:
            if self._stopped.is_set():
                break
            path = Path(entry.path)
            if path.suffix.lower() not in PHOTO_SUFFIXES:
                continue
            try:
                if not entry.is_file():
                    continue
                photo = load_photo(self.root, path, json_files.get(f"{path.stem}.json".lower()))
            except OSError as exc:
                emit(SourceError(f"cannot read photo: {exc.strerror or exc}", str(path)))
                continue
            emit(ItemAdded(photo))
            count += 1
        return count
