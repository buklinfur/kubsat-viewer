"""SessionStore: the single source of truth for the open session.

Invariants:
- State changes only through ``apply`` (and ``clear``), always from one thread - the GUI
  thread in the application. The store has no locks on purpose.
- Listeners receive the *normalized* event: adding an existing id is reported as
  ``ItemUpdated``, updating an unknown id as ``ItemAdded``, removing an unknown id is
  silently ignored. So listeners can trust the event to match the store.
- ``items(kind)`` is ordered by the photo's ``taken_at``, else the time in its file name
  (missing last, logs have none),
  then by id with numbers compared as numbers (photo_2 before photo_10).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime

from kubsat_viewer.core.events import Event, Item, ItemAdded, ItemRemoved, ItemUpdated, SourceError
from kubsat_viewer.core.models import DataKind, Photo, TelemetryLog
from kubsat_viewer.core.telemetry import name_time

log = logging.getLogger(__name__)

_DIGITS = re.compile(r"(\d+)")

Listener = Callable[[Event], None]


def natural_key(text: str) -> tuple[str | int, ...]:
    """``photo_2`` before ``photo_10``. Parts alternate str, int, str…, so tuples compare."""
    return tuple(int(part) if i % 2 else part for i, part in enumerate(_DIGITS.split(text)))


def variant_key(item_id: str) -> str:
    """Files that differ only in extension (photo_2.jpg, photo_2.bin) share this key (D-024)."""
    stem, dot, suffix = item_id.rpartition(".")
    return (stem if dot and "/" not in suffix else item_id).lower()


def suffix_of(item_id: str) -> str:
    """Lower-case extension with the dot, ``""`` if none."""
    return item_id[len(variant_key(item_id)) :].lower()


def sort_key(item: Item) -> tuple[bool, float, tuple[str | int, ...]]:
    taken: datetime | None = None
    if isinstance(item, Photo):
        taken = item.meta.taken_at or name_time(item.id)
    return (taken is None, taken.timestamp() if taken is not None else 0.0, natural_key(item.id))


class SessionStore:
    def __init__(self) -> None:
        self._items: dict[DataKind, dict[str, Item]] = {}
        self._sorted: dict[DataKind, list[Item]] = {}
        self._errors: list[SourceError] = []
        self._listeners: list[Listener] = []

    # --- reading -------------------------------------------------------------------------

    def get(self, kind: DataKind, item_id: str) -> Item | None:
        return self._items.get(kind, {}).get(item_id)

    def items(self, kind: DataKind) -> list[Item]:
        """Items of ``kind`` in stable order (a fresh list the caller may keep)."""
        cached = self._sorted.get(kind)
        if cached is None:
            cached = sorted(self._items.get(kind, {}).values(), key=sort_key)
            self._sorted[kind] = cached
        return list(cached)

    def photos(self) -> list[Photo]:
        return [item for item in self.items(DataKind.PHOTO) if isinstance(item, Photo)]

    def telemetry_logs(self) -> list[TelemetryLog]:
        return [i for i in self.items(DataKind.TELEMETRY) if isinstance(i, TelemetryLog)]

    def count(self, kind: DataKind) -> int:
        return len(self._items.get(kind, {}))

    @property
    def errors(self) -> tuple[SourceError, ...]:
        return tuple(self._errors)

    # --- changing ------------------------------------------------------------------------

    def apply(self, event: Event) -> None:
        normalized: Event | None
        if isinstance(event, (ItemAdded, ItemUpdated)):
            bucket = self._items.setdefault(event.item.kind, {})
            existed = event.item.id in bucket
            bucket[event.item.id] = event.item
            self._sorted.pop(event.item.kind, None)
            normalized = ItemUpdated(event.item) if existed else ItemAdded(event.item)
        elif isinstance(event, ItemRemoved):
            bucket = self._items.get(event.kind, {})
            if bucket.pop(event.item_id, None) is None:
                return
            self._sorted.pop(event.kind, None)
            normalized = event
        else:
            self._errors.append(event)
            normalized = event
        self._notify(normalized)

    def clear(self) -> None:
        """Drop everything; listeners get an ``ItemRemoved`` for every item."""
        removed = [(kind, item_id) for kind, bucket in self._items.items() for item_id in bucket]
        self._items.clear()
        self._sorted.clear()
        self._errors.clear()
        for kind, item_id in removed:
            self._notify(ItemRemoved(kind, item_id))

    # --- observing -----------------------------------------------------------------------

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Register ``listener``; the returned callable unsubscribes it (idempotent)."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _notify(self, event: Event) -> None:
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                # One broken view must not stop the others or corrupt the store.
                log.exception("Store listener %r failed on %r", listener, event)
