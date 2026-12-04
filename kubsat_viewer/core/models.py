"""Domain value objects.

Invariants: every model is a frozen dataclass and is never mutated; an update is a new
object carried by an event. Objects are therefore safe to pass between threads. Values
held here are already validated by ``core.contract`` (e.g. ``Position.lat`` is in range).
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import MappingProxyType


class DataKind(enum.Enum):
    """What an item is. Store and modes are keyed by kind so new kinds slot in."""

    PHOTO = "photo"
    TELEMETRY = "telemetry"  # reserved, no source produces it yet
    LOG = "log"  # reserved, no source produces it yet


@dataclass(frozen=True)
class Position:
    """GLONASS fix. ``lat``/``lon`` are always both known; altitude is optional."""

    lat: float
    lon: float
    alt_m: float | None = None


@dataclass(frozen=True)
class SensorData:
    sun_vector: tuple[float, float, float] | None = None
    wheel_rpm: float | None = None
    orientation_no: int | None = None

    @property
    def is_empty(self) -> bool:
        return self.sun_vector is None and self.wheel_rpm is None and self.orientation_no is None


@dataclass(frozen=True)
class TransferInfo:
    bytes_expected: int | None = None
    bytes_received: int | None = None


def _empty_extra() -> Mapping[str, object]:
    return MappingProxyType({})


@dataclass(frozen=True)
class PhotoMeta:
    """Metadata of one photo as described by docs/DATA_CONTRACT.md (version 1).

    ``extra`` holds unknown fields keyed by dotted path (``sensors.gyro``);
    ``warnings`` explains every value that was dropped while parsing.
    """

    contract: int | None = None
    taken_at: datetime | None = None  # always timezone-aware when set
    target: str | None = None
    position: Position | None = None
    sensors: SensorData | None = None
    transfer: TransferInfo | None = None
    extra: Mapping[str, object] = field(default_factory=_empty_extra)
    warnings: tuple[str, ...] = ()

    @property
    def has_telemetry(self) -> bool:
        """True when the photo carries a position or any sensor reading."""
        return self.position is not None or (self.sensors is not None and not self.sensors.is_empty)


@dataclass(frozen=True)
class Photo:
    """One photo of a session.

    ``id`` is the path relative to the session root with forward slashes and is unique
    within a session. ``completeness`` is the received fraction in 0..1, or ``None`` when
    it cannot be known (no transfer info and the file is truncated). ``warnings`` contains
    the metadata warnings plus the decoder's ones (e.g. a truncated JPEG).

    ``chunk_map`` holds received ``[start, end)`` byte ranges of the JPEG; ``gaps`` holds
    offsets after which data of unknown length was lost. ``jpeg`` carries the assembled
    JPEG only when it differs from the file on disk; ``None`` means "read ``path``".
    """

    id: str
    path: Path
    meta: PhotoMeta
    completeness: float | None
    is_complete: bool
    warnings: tuple[str, ...] = ()
    kind: DataKind = DataKind.PHOTO
    chunk_map: tuple[tuple[int, int], ...] = ()
    gaps: tuple[int, ...] = ()
    jpeg: bytes | None = field(default=None, repr=False)
