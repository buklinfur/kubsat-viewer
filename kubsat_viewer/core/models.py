"""Domain value objects.

Invariants: every model is a frozen dataclass and is never mutated; an update is a new
object carried by an event. Objects are therefore safe to pass between threads. Values
held here are already validated by ``core.contract`` and ``core.telemetry``.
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
    TELEMETRY = "telemetry"  # one item per telemetry log file
    LOG = "log"  # reserved, no source produces it yet


@dataclass(frozen=True)
class TransferInfo:
    """How the frame travelled over the radio (contract version 2 adds the timing fields).

    Inconsistent values are kept as parsed (the parser warns); the derived properties
    return ``None`` instead of a meaningless number.
    """

    bytes_expected: int | None = None
    bytes_received: int | None = None
    started_at: datetime | None = None  # always timezone-aware when set
    finished_at: datetime | None = None  # always timezone-aware when set
    chunks_sent: int | None = None
    chunks_retried: int | None = None

    @property
    def duration_s(self) -> float | None:
        """Seconds from start to end of the transfer; ``None`` if unknown or negative."""
        if self.started_at is None or self.finished_at is None:
            return None
        seconds = (self.finished_at - self.started_at).total_seconds()
        return seconds if seconds >= 0 else None

    @property
    def retry_ratio(self) -> float | None:
        """Share of READ_FBUF requests that were repeats; ``None`` if it cannot be known."""
        sent, retried = self.chunks_sent, self.chunks_retried
        if sent is None or retried is None or sent == 0 or retried > sent:
            return None
        return retried / sent

    @property
    def in_progress(self) -> bool:
        """The writer announced a start but no end: the frame is still being received."""
        return self.started_at is not None and self.finished_at is None


def _empty_extra() -> Mapping[str, object]:
    return MappingProxyType({})


@dataclass(frozen=True)
class PhotoMeta:
    """Metadata of one photo as described by docs/DATA_CONTRACT.md (version 2).

    ``extra`` holds unknown fields keyed by dotted path (``radio.rssi``);
    ``warnings`` explains every value that was dropped while parsing.
    """

    contract: int | None = None
    taken_at: datetime | None = None  # always timezone-aware when set
    transfer: TransferInfo | None = None
    extra: Mapping[str, object] = field(default_factory=_empty_extra)
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Photo:
    """One photo of a session.

    ``id`` is the path relative to the session root with forward slashes and is unique
    within a session. ``completeness`` is the received fraction in 0..1, or ``None`` when
    it cannot be known (no transfer info and the file is truncated). ``warnings`` contains
    the metadata warnings plus the decoder's ones (e.g. a truncated JPEG).

    ``chunk_map`` holds received ``[start, end)`` byte ranges of the frame (they may lie past
    the end of ``jpeg`` when a hole cuts the frame); ``gaps`` holds offsets after which data
    was lost. A gap inside a received range is a loss of unknown length and position.
    ``jpeg`` carries the assembled JPEG only when it differs from the file on disk; ``None``
    means "read ``path``". ``file_time`` is the modification time of the file (UTC): for a
    frame written while it was received, that is the end of the reception.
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
    file_time: datetime | None = None

    @property
    def received_bytes(self) -> int:
        return sum(end - start for start, end in self.chunk_map)


@dataclass(frozen=True)
class TelemetryRecord:
    """One line of a telemetry log: ``data`` exactly as received, deeply read-only.

    ``data`` holds JSON objects as read-only mappings and arrays as tuples; nothing in it is
    interpreted, because the onboard formats still change (D-023).
    """

    time: datetime  # always UTC-aware
    type: str
    data: Mapping[str, object]


@dataclass(frozen=True)
class TelemetryLog:
    """A telemetry log file (JSON Lines) of the session; ``records`` are in file order."""

    id: str
    path: Path
    records: tuple[TelemetryRecord, ...]
    warnings: tuple[str, ...] = ()
    kind: DataKind = DataKind.TELEMETRY
