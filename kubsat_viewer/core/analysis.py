"""Session summary and CSV export.

Invariants: pure functions of the given photos; the input order is preserved in the
export and in each target's position list. A photo without a target is counted in the
totals but in no target group.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from kubsat_viewer.core.models import Photo, Position


@dataclass(frozen=True)
class TargetSummary:
    target: str
    photos: int
    complete: int
    positions: tuple[Position, ...]


@dataclass(frozen=True)
class Summary:
    total: int
    complete: int
    partial: int
    with_position: int
    without_telemetry: int
    without_target: int
    by_target: tuple[TargetSummary, ...]  # sorted by target name

    @property
    def targets(self) -> int:
        """How many distinct objects were photographed."""
        return len(self.by_target)


def summarize(photos: Iterable[Photo]) -> Summary:
    photos = list(photos)
    groups: dict[str, list[Photo]] = {}
    for photo in photos:
        if photo.meta.target is not None:
            groups.setdefault(photo.meta.target, []).append(photo)
    by_target = tuple(
        TargetSummary(
            target=name,
            photos=len(group),
            complete=sum(p.is_complete for p in group),
            positions=tuple(p.meta.position for p in group if p.meta.position is not None),
        )
        for name, group in sorted(groups.items())
    )
    complete = sum(p.is_complete for p in photos)
    return Summary(
        total=len(photos),
        complete=complete,
        partial=len(photos) - complete,
        with_position=sum(p.meta.position is not None for p in photos),
        without_telemetry=sum(not p.meta.has_telemetry for p in photos),
        without_target=sum(p.meta.target is None for p in photos),
        by_target=by_target,
    )


CSV_COLUMNS = (
    "id",
    "taken_at",
    "target",
    "lat",
    "lon",
    "alt_m",
    "sun_vector",
    "wheel_rpm",
    "orientation_no",
    "bytes_expected",
    "bytes_received",
    "completeness",
    "is_complete",
    "warnings",
)


def _cell(value: object) -> str:
    return "" if value is None else str(value)


def photo_row(photo: Photo) -> list[str]:
    meta = photo.meta
    pos, sensors, transfer = meta.position, meta.sensors, meta.transfer
    sun = sensors.sun_vector if sensors else None
    return [
        photo.id,
        meta.taken_at.isoformat() if meta.taken_at else "",
        _cell(meta.target),
        _cell(pos.lat if pos else None),
        _cell(pos.lon if pos else None),
        _cell(pos.alt_m if pos else None),
        " ".join(str(c) for c in sun) if sun else "",
        _cell(sensors.wheel_rpm if sensors else None),
        _cell(sensors.orientation_no if sensors else None),
        _cell(transfer.bytes_expected if transfer else None),
        _cell(transfer.bytes_received if transfer else None),
        f"{photo.completeness:.3f}" if photo.completeness is not None else "",
        "1" if photo.is_complete else "0",
        "; ".join(photo.warnings),
    ]


def export_csv(photos: Iterable[Photo], path: Path) -> None:
    """Write one row per photo. UTF-8 with BOM so Excel on Windows opens it correctly.

    Raises ``OSError`` if the file cannot be written; the caller reports it.
    """
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(photo_row(p) for p in photos)
