"""Session summary and CSV export.

Invariants: pure functions of the given photos; the input order is preserved in the
export and in each target's position list. A photo without a target is counted in the
totals but in no target group. A value that cannot be known (no timing in the metadata,
transfer still running) is ``None`` / an empty cell, never zero. Session averages are
weighted: total bytes over total time, total retries over total requests.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from kubsat_viewer.core.models import Photo, Position


def received_bytes(photo: Photo) -> int | None:
    """Bytes of the frame actually received.

    The decoder's ``chunk_map`` is the best evidence (clipped to ``bytes_expected``: the
    last read may run past the frame end); without it, ``transfer.bytes_received``.
    """
    transfer = photo.meta.transfer
    if photo.chunk_map:
        covered = sum(end - start for start, end in photo.chunk_map)
        if transfer is not None and transfer.bytes_expected:
            covered = min(covered, transfer.bytes_expected)
        return covered
    return transfer.bytes_received if transfer is not None else None


def transfer_rate(photo: Photo) -> float | None:
    """Useful payload speed in bytes per second (received bytes over transfer time)."""
    transfer = photo.meta.transfer
    duration = transfer.duration_s if transfer is not None else None
    received = received_bytes(photo)
    if duration is None or duration <= 0 or received is None:
        return None
    return received / duration


@dataclass(frozen=True)
class TransferTotals:
    """Session-wide transfer statistics for the photos whose transfer was timed."""

    photos: int  # photos with a known duration and received byte count
    bytes: int
    seconds: float
    rate: float | None  # bytes / seconds
    retry_ratio: float | None  # sum of retried / sum of sent over photos with both counters


def transfer_totals(photos: Iterable[Photo]) -> TransferTotals:
    count, total_bytes, seconds, sent, retried = 0, 0, 0.0, 0, 0
    for photo in photos:
        transfer = photo.meta.transfer
        if transfer is None:
            continue
        duration, received = transfer.duration_s, received_bytes(photo)
        if duration is not None and received is not None:
            count += 1
            total_bytes += received
            seconds += duration
        if transfer.retry_ratio is not None:
            assert transfer.chunks_sent is not None and transfer.chunks_retried is not None
            sent += transfer.chunks_sent
            retried += transfer.chunks_retried
    return TransferTotals(
        photos=count,
        bytes=total_bytes,
        seconds=seconds,
        rate=total_bytes / seconds if seconds > 0 else None,
        retry_ratio=retried / sent if sent > 0 else None,
    )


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
    transfer: TransferTotals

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
        transfer=transfer_totals(photos),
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
    "transfer_started_at",
    "transfer_finished_at",
    "chunks_sent",
    "chunks_retried",
    "transfer_s",
    "bytes_per_s",
    "retry_ratio",
    "completeness",
    "is_complete",
    "warnings",
)


def _cell(value: object) -> str:
    return "" if value is None else str(value)


def _fixed(value: float | None, digits: int) -> str:
    return "" if value is None else f"{value:.{digits}f}"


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
        transfer.started_at.isoformat() if transfer and transfer.started_at else "",
        transfer.finished_at.isoformat() if transfer and transfer.finished_at else "",
        _cell(transfer.chunks_sent if transfer else None),
        _cell(transfer.chunks_retried if transfer else None),
        _fixed(transfer.duration_s if transfer else None, 1),
        _fixed(transfer_rate(photo), 1),
        _fixed(transfer.retry_ratio if transfer else None, 3),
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
