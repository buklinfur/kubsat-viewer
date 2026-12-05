"""Helpers that build domain objects for tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from kubsat_viewer.core.models import Photo, PhotoMeta, Position, SensorData, TransferInfo
from tests.vc0706.conftest import make_jpeg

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


def write_stand_folder(root: Path) -> Path:
    """A folder like the one saved at the stand on 2026-12-05: plain JPEG in .jpg and .bin,
    cut anywhere, of different sizes, no metadata."""
    small, medium, large = make_jpeg(1), make_jpeg(2, (320, 240)), make_jpeg(3, (640, 480))
    files = {
        "photo_1.jpg": small[: len(small) * 85 // 100],  # cut
        "photo_2.jpg": small[: len(small) * 40 // 100],  # cut
        "photo_3.jpg": small,  # whole
        "photo_4.bin": large[:256],  # header only
        "photo_5.bin": medium[:4096],  # cut
        "photo_6.bin": b"",  # empty
        "photo_10.jpg": small,  # sorts after photo_6
    }
    for name, data in files.items():
        (root / name).write_bytes(data)
    return root
