"""Telemetry logs (ТМИ) and how photos are tied to them; format in docs/DATA_CONTRACT.md.

A log is JSON Lines; only the envelope of a line is fixed:
``{"timestamp": <int seconds since 1900-01-01 UTC>, "type": "<str>", "data": {...}}``.
``data`` is kept as received and never interpreted (D-023): the viewer shows the fields a
record really has. A record of type ``PHOTO`` names a photo file in ``data.name`` and marks
the moment it was taken; it ties a photo to the timeline and is not telemetry itself.

Invariants: nothing here raises on bad input. Every skipped line produces one warning
with its line number, except an unfinished last line (no newline yet: the file is being
written), which is skipped silently. All times are UTC-aware.
"""

from __future__ import annotations

import bisect
import json
import math
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from kubsat_viewer.core.models import Photo, TelemetryLog, TelemetryRecord

EPOCH = datetime(1900, 1, 1, tzinfo=timezone.utc)
PHOTO_TYPE = "PHOTO"
# The stand sends a record every 3-4 s; a longer silence is a pause (a photo being sent).
COVERAGE_GAP_S = 30.0
# The stand names a photo after the moment of the shot, in telemetry seconds: photo_4005518530.
_NAME_STAMP = re.compile(r"(?<!\d)(\d{10})(?!\d)")
_NAME_YEARS = range(2000, 2100)  # a 10-digit number outside this is not a time


def _freeze(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def _record(line: str) -> TelemetryRecord | str:
    """The record of one line, or what is wrong with it."""
    try:
        raw = json.loads(line)
    except (json.JSONDecodeError, RecursionError):
        return "invalid JSON"
    if not isinstance(raw, dict):
        return "not a JSON object"
    stamp, kind, data = raw.get("timestamp"), raw.get("type"), raw.get("data")
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not math.isfinite(stamp):
        return "timestamp is not a number"
    if not isinstance(kind, str) or not kind:
        return "type is not a string"
    if not isinstance(data, dict):
        return "data is not an object"
    try:
        time = EPOCH + timedelta(seconds=stamp)
    except OverflowError:
        return f"timestamp out of range: {stamp}"
    frozen = _freeze(data)
    assert isinstance(frozen, Mapping)
    return TelemetryRecord(time=time, type=kind, data=frozen)


def parse_log(raw: bytes) -> tuple[tuple[TelemetryRecord, ...], tuple[str, ...]]:
    """Records of a log file in file order, and warnings about skipped lines."""
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    unfinished = bool(text) and not text.endswith(("\n", "\r"))
    records: list[TelemetryRecord] = []
    warnings: list[str] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        result = _record(line)
        if isinstance(result, TelemetryRecord):
            records.append(result)
        elif not (unfinished and number == len(lines)):
            warnings.append(f"line {number}: {result}")
    return tuple(records), tuple(warnings)


def name_time(name: str) -> datetime | None:
    """Time of the shot from a file name with 10 digits of seconds since 1900 (UTC), if any."""
    found = _NAME_STAMP.findall(name.replace("\\", "/").rsplit("/", 1)[-1])
    if len(found) != 1:
        return None
    time = EPOCH + timedelta(seconds=int(found[0]))
    return time if time.year in _NAME_YEARS else None


def leaves(value: object, path: str = "") -> Iterator[tuple[str, float]]:
    """Numbers inside ``value`` with their paths: ``gyro[0]``, ``dsg_gyro[1][2]``, ``a.b``."""
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        if math.isfinite(value):
            yield path, float(value)
    elif isinstance(value, Mapping):
        for key, sub in value.items():
            yield from leaves(sub, f"{path}.{key}" if path else str(key))
    elif isinstance(value, tuple):
        for i, sub in enumerate(value):
            yield from leaves(sub, f"{path}[{i}]")


def field_of(path: str) -> str:
    """The top-level field a leaf path belongs to: ``dsg_gyro[1][2]`` -> ``dsg_gyro``."""
    return path.split("[", 1)[0].split(".", 1)[0]


@dataclass(frozen=True)
class Nearest:
    record: TelemetryRecord
    offset_s: float  # record time minus photo time: negative = recorded before the photo


@dataclass(frozen=True)
class PhotoTime:
    time: datetime
    source: str  # "tmi" (PHOTO record), "meta" (photo JSON), "name" (file name) or "file"

    @property
    def approximate(self) -> bool:
        """The file time is the end of the reception, not the moment of the shot."""
        return self.source == "file"


class Timeline:
    """All records of the session's logs merged by time, with lookups by type.

    Invariants: records are sorted by time, in file order within a second; a record repeated
    in several logs (same time, type and data) is kept once; ``types`` never contains
    ``PHOTO``. Read-only after creation.
    """

    def __init__(self, logs: Iterable[TelemetryLog]) -> None:
        unique: dict[tuple[datetime, str, str], TelemetryRecord] = {}
        for log in logs:
            for record in log.records:
                # Several records of a type within one second are real (the stand does it);
                # only the same record seen again (logs that overlap) is dropped.
                data = json.dumps(record.data, default=dict)
                unique.setdefault((record.time, record.type, data), record)
        self.records = tuple(sorted(unique.values(), key=lambda r: r.time))
        by_type: dict[str, list[TelemetryRecord]] = {}
        self._photos: dict[str, datetime] = {}
        for record in self.records:
            if record.type == PHOTO_TYPE:
                name = record.data.get("name")
                if isinstance(name, str) and name:
                    self._photos[name.replace("\\", "/").rsplit("/", 1)[-1].lower()] = record.time
            else:
                by_type.setdefault(record.type, []).append(record)
        self._by_type = {kind: tuple(records) for kind, records in sorted(by_type.items())}
        self._stamps = {
            kind: [r.time.timestamp() for r in records] for kind, records in self._by_type.items()
        }

    @property
    def types(self) -> tuple[str, ...]:
        return tuple(self._by_type)

    def of_type(self, kind: str) -> tuple[TelemetryRecord, ...]:
        return self._by_type.get(kind, ())

    @property
    def span(self) -> tuple[datetime, datetime] | None:
        """First and last time of the telemetry (``PHOTO`` records not counted)."""
        times = [t for stamps in self._stamps.values() for t in (stamps[0], stamps[-1])]
        if not times:
            return None
        return (
            datetime.fromtimestamp(min(times), timezone.utc),
            datetime.fromtimestamp(max(times), timezone.utc),
        )

    def coverage(self, gap_s: float = COVERAGE_GAP_S) -> list[tuple[float, float]]:
        """POSIX (start, end) of the runs of telemetry with no silence longer than ``gap_s``."""
        stamps = sorted(t for kind_stamps in self._stamps.values() for t in kind_stamps)
        runs: list[tuple[float, float]] = []
        for t in stamps:
            if runs and t - runs[-1][1] <= gap_s:
                runs[-1] = (runs[-1][0], t)
            else:
                runs.append((t, t))
        return runs

    def photo_time(self, photo: Photo) -> PhotoTime | None:
        """When the photo was taken: ``PHOTO`` record, its JSON, its file name, its file time."""
        name = photo.path.name.lower()
        for key in (name, name.rsplit(".", 1)[0]):
            if key in self._photos:
                return PhotoTime(self._photos[key], "tmi")
        if photo.meta.taken_at is not None:
            return PhotoTime(photo.meta.taken_at, "meta")
        from_name = name_time(photo.id)
        if from_name is not None:
            return PhotoTime(from_name, "name")
        if photo.file_time is not None:
            return PhotoTime(photo.file_time, "file")
        return None

    def nearest(self, time: datetime) -> list[Nearest]:
        """The record closest to ``time`` of every type, in type order (no distance limit)."""
        t = time.timestamp()
        out: list[Nearest] = []
        for kind, stamps in self._stamps.items():
            i = bisect.bisect_left(stamps, t)
            candidates = [j for j in (i - 1, i) if 0 <= j < len(stamps)]
            best = min(candidates, key=lambda j: abs(stamps[j] - t))
            out.append(Nearest(self._by_type[kind][best], stamps[best] - t))
        return out

    def series(self, kind: str) -> dict[str, tuple[list[float], list[float]]]:
        """Every numeric leaf of the type's records as (POSIX times, values), in leaf order."""
        out: dict[str, tuple[list[float], list[float]]] = {}
        for record, stamp in zip(self.of_type(kind), self._stamps.get(kind, [])):
            for path, value in leaves(record.data):
                xs, ys = out.setdefault(path, ([], []))
                xs.append(stamp)
                ys.append(value)
        return out
