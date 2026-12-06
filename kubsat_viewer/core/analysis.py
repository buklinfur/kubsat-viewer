"""Session summary ("how much was captured") and CSV export of photos with telemetry.

Invariants: pure functions of the given photos and timeline; the summary counts photos, not
files (D-030); the input order is preserved in the export. The export carries, for every
telemetry type of the timeline, the record nearest to the photo, its offset and its ``data``
as JSON exactly as received, so the CSV shows the same telemetry as the photo panel. An
unknown value is an empty cell, never zero.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from kubsat_viewer.core.models import Photo
from kubsat_viewer.core.store import variant_key
from kubsat_viewer.core.telemetry import Timeline


@dataclass(frozen=True)
class Summary:
    total: int
    complete: int
    partial: int


def summarize(photos: Iterable[Photo]) -> Summary:
    """Counts photos, not files: variants (photo_2.jpg, photo_2.bin) are one photo, complete
    when any of its files is."""
    whole: dict[str, bool] = {}
    for p in photos:
        key = variant_key(p.id)
        whole[key] = whole.get(key, False) or p.is_complete
    complete = sum(whole.values())
    return Summary(total=len(whole), complete=complete, partial=len(whole) - complete)


PHOTO_COLUMNS = ("id", "time", "time_source", "completeness", "is_complete", "warnings")


def csv_columns(timeline: Timeline) -> list[str]:
    return [*PHOTO_COLUMNS, *(f"{t}_{c}" for t in timeline.types for c in ("time", "dt_s", "data"))]


def photo_row(photo: Photo, timeline: Timeline) -> list[str]:
    when = timeline.photo_time(photo)
    row = [
        photo.id,
        when.time.isoformat() if when else "",
        when.source if when else "",
        f"{photo.completeness:.3f}" if photo.completeness is not None else "",
        "1" if photo.is_complete else "0",
        "; ".join(photo.warnings),
    ]
    nearest = {n.record.type: n for n in timeline.nearest(when.time)} if when else {}
    for kind in timeline.types:
        n = nearest.get(kind)
        if n is None:
            row += ["", "", ""]
        else:
            data = json.dumps(n.record.data, default=dict, ensure_ascii=False)
            row += [n.record.time.isoformat(), f"{n.offset_s:.0f}", data]
    return row


def export_csv(photos: Iterable[Photo], timeline: Timeline, path: Path) -> None:
    """Write one row per photo. UTF-8 with BOM so Excel on Windows opens it correctly.

    Raises ``OSError`` if the file cannot be written; the caller reports it.
    """
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(csv_columns(timeline))
        writer.writerows(photo_row(p, timeline) for p in photos)
