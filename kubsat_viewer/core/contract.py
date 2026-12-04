"""Parsing of photo metadata according to docs/DATA_CONTRACT.md (version 1).

Invariants: no function here raises on bad input. Every value that is dropped produces
exactly one human-readable warning naming its dotted path; unknown fields are kept in
``extra`` under their dotted path. ``taken_at`` is always returned timezone-aware.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType

from kubsat_viewer.core.models import PhotoMeta, Position, SensorData, TransferInfo

CONTRACT_VERSION = 1
JPEG_EOI = b"\xff\xd9"

_KNOWN_TOP = {"contract", "taken_at", "target", "position", "sensors", "transfer"}
_KNOWN_POSITION = {"lat", "lon", "alt_m"}
_KNOWN_SENSORS = {"sun_vector", "wheel_rpm", "orientation_no"}
_KNOWN_TRANSFER = {"bytes_expected", "bytes_received"}


class _Ctx:
    """Collects warnings and unknown fields during one parse."""

    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.extra: dict[str, object] = {}

    def warn(self, path: str, problem: str) -> None:
        self.warnings.append(f"{path}: {problem}")

    def keep_unknown(self, data: Mapping[str, object], known: set[str], prefix: str) -> None:
        for key, value in data.items():
            if key not in known:
                _flatten(self.extra, f"{prefix}{key}", value)


def _flatten(out: dict[str, object], path: str, value: object) -> None:
    if isinstance(value, dict) and value:
        for key, sub in value.items():
            _flatten(out, f"{path}.{key}", sub)
    else:
        out[path] = value


def _type_name(value: object) -> str:
    return "null" if value is None else type(value).__name__


def _number(ctx: _Ctx, data: Mapping[str, object], path: str, key: str) -> float | None:
    if key not in data:
        return None
    value = data[key]
    # bool is an int subclass in Python but never a number in the contract.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        ctx.warn(path, f"expected a number, got {_type_name(value)}")
        return None
    return float(value)


def _integer(
    ctx: _Ctx, data: Mapping[str, object], path: str, key: str, minimum: int | None = None
) -> int | None:
    if key not in data:
        return None
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        ctx.warn(path, f"expected an integer, got {_type_name(value)}")
        return None
    if minimum is not None and value < minimum:
        ctx.warn(path, f"must be >= {minimum}, got {value}")
        return None
    return value


def _section(ctx: _Ctx, raw: Mapping[str, object], key: str) -> Mapping[str, object] | None:
    if key not in raw:
        return None
    value = raw[key]
    if not isinstance(value, dict):
        ctx.warn(key, f"expected an object, got {_type_name(value)}; section ignored")
        return None
    return value


def _parse_taken_at(ctx: _Ctx, raw: Mapping[str, object]) -> datetime | None:
    if "taken_at" not in raw:
        return None
    value = raw["taken_at"]
    if not isinstance(value, str):
        ctx.warn("taken_at", f"expected an ISO 8601 string, got {_type_name(value)}")
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        ctx.warn("taken_at", f"not an ISO 8601 date-time: {value!r}")
        return None
    # A naive time is local time of this computer (contract rule 6); attaching the local
    # offset makes all timestamps comparable.
    return parsed if parsed.tzinfo is not None else parsed.astimezone()


def _parse_position(ctx: _Ctx, raw: Mapping[str, object]) -> Position | None:
    data = _section(ctx, raw, "position")
    if data is None:
        return None
    ctx.keep_unknown(data, _KNOWN_POSITION, "position.")
    lat = _number(ctx, data, "position.lat", "lat")
    lon = _number(ctx, data, "position.lon", "lon")
    alt = _number(ctx, data, "position.alt_m", "alt_m")
    if lat is not None and not -90.0 <= lat <= 90.0:
        ctx.warn("position.lat", f"out of range -90..90: {lat}")
        lat = None
    if lon is not None and not -180.0 <= lon <= 180.0:
        ctx.warn("position.lon", f"out of range -180..180: {lon}")
        lon = None
    if lat is None or lon is None:
        if (lat is None) != (lon is None) or alt is not None:
            ctx.warn("position", "both lat and lon are required; position ignored")
        return None
    return Position(lat=lat, lon=lon, alt_m=alt)


def _parse_sensors(ctx: _Ctx, raw: Mapping[str, object]) -> SensorData | None:
    data = _section(ctx, raw, "sensors")
    if data is None:
        return None
    ctx.keep_unknown(data, _KNOWN_SENSORS, "sensors.")
    sun: tuple[float, float, float] | None = None
    if "sun_vector" in data:
        value = data["sun_vector"]
        if (
            isinstance(value, list)
            and len(value) == 3
            and all(
                isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c)
                for c in value
            )
        ):
            sun = (float(value[0]), float(value[1]), float(value[2]))
        else:
            ctx.warn("sensors.sun_vector", f"expected an array of 3 numbers, got {value!r}")
    return SensorData(
        sun_vector=sun,
        wheel_rpm=_number(ctx, data, "sensors.wheel_rpm", "wheel_rpm"),
        orientation_no=_integer(ctx, data, "sensors.orientation_no", "orientation_no"),
    )


def _parse_transfer(ctx: _Ctx, raw: Mapping[str, object]) -> TransferInfo | None:
    data = _section(ctx, raw, "transfer")
    if data is None:
        return None
    ctx.keep_unknown(data, _KNOWN_TRANSFER, "transfer.")
    expected = _integer(ctx, data, "transfer.bytes_expected", "bytes_expected", minimum=0)
    received = _integer(ctx, data, "transfer.bytes_received", "bytes_received", minimum=0)
    if expected is not None and received is not None and received > expected:
        ctx.warn("transfer", f"bytes_received ({received}) > bytes_expected ({expected})")
    return TransferInfo(bytes_expected=expected, bytes_received=received)


def _broken(problem: str) -> PhotoMeta:
    return PhotoMeta(warnings=(f"metadata ignored: {problem}",))


def parse_meta(raw: bytes | None) -> PhotoMeta:
    """Parse the bytes of a metadata JSON file; ``None`` means there is no file."""
    if raw is None:
        return PhotoMeta()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return _broken(f"not UTF-8 ({exc.reason} at byte {exc.start})")
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        detail = f"line {exc.lineno}: {exc.msg}" if isinstance(exc, json.JSONDecodeError) else ""
        return _broken(f"invalid JSON {detail}".strip())
    if not isinstance(data, dict):
        return _broken(f"top level must be an object, got {_type_name(data)}")

    ctx = _Ctx()
    ctx.keep_unknown(data, _KNOWN_TOP, "")
    contract = _integer(ctx, data, "contract", "contract")
    if contract is not None and contract != CONTRACT_VERSION:
        ctx.warn("contract", f"version {contract} is unknown; parsed as {CONTRACT_VERSION}")
    target: str | None = None
    if "target" in data:
        if isinstance(data["target"], str):
            target = data["target"]
        else:
            ctx.warn("target", f"expected a string, got {_type_name(data['target'])}")
    return PhotoMeta(
        contract=contract,
        taken_at=_parse_taken_at(ctx, data),
        target=target,
        position=_parse_position(ctx, data),
        sensors=_parse_sensors(ctx, data),
        transfer=_parse_transfer(ctx, data),
        extra=MappingProxyType(ctx.extra),
        warnings=tuple(ctx.warnings),
    )


def assess_completeness(
    transfer: TransferInfo | None, file_has_eoi: bool
) -> tuple[float | None, bool, tuple[str, ...]]:
    """Return ``(completeness, is_complete, warnings)`` per the contract's completeness rules.

    ``file_has_eoi`` tells whether the JPEG file ends with the FFD9 marker.
    """
    if (
        transfer is not None
        and transfer.bytes_expected is not None
        and transfer.bytes_received is not None
        and transfer.bytes_expected > 0
    ):
        fraction = min(1.0, transfer.bytes_received / transfer.bytes_expected)
        if fraction < 1.0:
            got, total = transfer.bytes_received, transfer.bytes_expected
            return fraction, False, (f"partial transfer: {got} of {total} bytes received",)
        return 1.0, True, ()
    if file_has_eoi:
        return 1.0, True, ()
    return None, False, ("JPEG is truncated: no FFD9 end marker",)
