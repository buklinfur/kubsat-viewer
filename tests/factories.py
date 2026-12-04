"""Helpers that build domain objects for tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from kubsat_viewer.core.models import Photo, PhotoMeta, Position, SensorData, TransferInfo

T0 = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)


def photo(
    item_id: str = "a.jpg",
    *,
    taken_at: datetime | None = None,
    target: str | None = None,
    position: Position | None = None,
    sensors: SensorData | None = None,
    complete: bool = True,
    warnings: tuple[str, ...] = (),
    transfer: TransferInfo | None = None,
    chunk_map: tuple[tuple[int, int], ...] = (),
) -> Photo:
    meta = PhotoMeta(
        taken_at=taken_at, target=target, position=position, sensors=sensors, transfer=transfer
    )
    return Photo(
        id=item_id,
        path=Path(item_id),
        meta=meta,
        completeness=1.0 if complete else 0.5,
        is_complete=complete,
        warnings=warnings,
        chunk_map=chunk_map,
    )
