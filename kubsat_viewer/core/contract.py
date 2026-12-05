"""Parsing of photo metadata JSON according to docs/DATA_CONTRACT.md (version 2).

Only the JSON part of the contract lives here; image formats belong to ``decoders``.

Invariants: no function here raises on bad input. Every value that is dropped produces
exactly one human-readable warning naming its dotted path; unknown fields are kept in
``extra`` under their dotted path. All date-times are returned timezone-aware. Version 1
is a subset of version 2, so both parse by the same rules without a warning.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType

from kubsat_viewer.core.models import PhotoMeta, TransferInfo

CONTRACT_VERSION = 2
KNOWN_VERSIONS = (1, 2)

# Telemetry comes from the session's telemetry log (core.telemetry); older fields such as
# target, position and sensors are no longer interpreted and land in ``extra`` (D-023).
_KNOWN_TOP = {"contract", "taken_at", "transfer"}
_KNOWN_TRANSFER = {
    "bytes_expected",
    "bytes_received",
    "started_at",
    "finished_at",
    "chunks_sent",
    "chunks_retried",
}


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


def _datetime(ctx: _Ctx, data: Mapping[str, object], path: str, key: str) -> datetime | None:
    if key not in data:
        return None
    value = data[key]
    if not isinstance(value, str):
        ctx.warn(path, f"expected an ISO 8601 string, got {_type_name(value)}")
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        ctx.warn(path, f"not an ISO 8601 date-time: {value!r}")
        return None
    # A naive time is local time of this computer (contract rule 6); attaching the local
    # offset makes all timestamps comparable.
    return parsed if parsed.tzinfo is not None else parsed.astimezone()


def _parse_transfer(ctx: _Ctx, raw: Mapping[str, object]) -> TransferInfo | None:
    data = _section(ctx, raw, "transfer")
    if data is None:
        return None
    ctx.keep_unknown(data, _KNOWN_TRANSFER, "transfer.")
    expected = _integer(ctx, data, "transfer.bytes_expected", "bytes_expected", minimum=0)
    received = _integer(ctx, data, "transfer.bytes_received", "bytes_received", minimum=0)
    if expected is not None and received is not None and received > expected:
        ctx.warn("transfer", f"bytes_received ({received}) > bytes_expected ({expected})")
    started = _datetime(ctx, data, "transfer.started_at", "started_at")
    finished = _datetime(ctx, data, "transfer.finished_at", "finished_at")
    if started is not None and finished is not None and finished < started:
        ctx.warn("transfer", "finished_at is earlier than started_at")
    sent = _integer(ctx, data, "transfer.chunks_sent", "chunks_sent", minimum=0)
    retried = _integer(ctx, data, "transfer.chunks_retried", "chunks_retried", minimum=0)
    if sent is not None and retried is not None and retried > sent:
        ctx.warn("transfer", f"chunks_retried ({retried}) > chunks_sent ({sent})")
    return TransferInfo(
        bytes_expected=expected,
        bytes_received=received,
        started_at=started,
        finished_at=finished,
        chunks_sent=sent,
        chunks_retried=retried,
    )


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
    if contract is not None and contract not in KNOWN_VERSIONS:
        ctx.warn("contract", f"version {contract} is unknown; parsed as {CONTRACT_VERSION}")
    return PhotoMeta(
        contract=contract,
        taken_at=_datetime(ctx, data, "taken_at", "taken_at"),
        transfer=_parse_transfer(ctx, data),
        extra=MappingProxyType(ctx.extra),
        warnings=tuple(ctx.warnings),
    )
