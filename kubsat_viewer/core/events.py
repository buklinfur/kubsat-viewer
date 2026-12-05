"""Events a source emits and the store applies.

Invariants: events are immutable; an event fully describes the change (``ItemUpdated``
carries the whole new item, not a diff), so applying it never needs the source again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from kubsat_viewer.core.models import DataKind, Photo, TelemetryLog

# Union of everything a source can deliver; grows with new data kinds.
Item = Photo | TelemetryLog


@dataclass(frozen=True)
class ItemAdded:
    item: Item


@dataclass(frozen=True)
class ItemUpdated:
    item: Item


@dataclass(frozen=True)
class ItemRemoved:
    kind: DataKind
    item_id: str


@dataclass(frozen=True)
class SourceError:
    """A problem the source could not attribute to a single item, or a skipped item.

    ``fatal`` means the source stopped because of it.
    """

    message: str
    path: str | None = None
    fatal: bool = False


Event = ItemAdded | ItemUpdated | ItemRemoved | SourceError
Emit = Callable[[Event], None]
