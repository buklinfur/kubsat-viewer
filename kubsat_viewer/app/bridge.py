"""StoreBridge: delivers source events from any thread to the store in the GUI thread.

Invariants:
- ``SessionStore.apply`` is only ever called in the thread the bridge lives in (the GUI
  thread); emitters in worker threads go through a queued signal.
- Every store change is re-published as exactly one Qt signal, after the store changed.
- ``clear()`` starts a new session generation: events still queued from an emitter
  obtained before the clear are dropped, so an old source cannot leak into a new session.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, Signal

from kubsat_viewer.core.events import Emit, Event, ItemAdded, ItemRemoved, ItemUpdated
from kubsat_viewer.core.store import SessionStore

log = logging.getLogger(__name__)


class StoreBridge(QObject):
    item_added = Signal(object)  # Item
    item_updated = Signal(object)  # Item
    item_removed = Signal(object, str)  # DataKind, item id
    source_error = Signal(object)  # SourceError
    cleared = Signal()

    _incoming = Signal(int, object)  # generation, Event

    def __init__(self, store: SessionStore, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self._generation = 0
        self._incoming.connect(self._apply, Qt.ConnectionType.QueuedConnection)
        self._unsubscribe = store.subscribe(self._republish)
        self._clearing = False

    def emitter(self) -> Emit:
        """A thread-safe ``emit`` bound to the current session generation."""
        generation = self._generation

        def emit(event: Event) -> None:
            self._incoming.emit(generation, event)

        return emit

    def clear(self) -> None:
        """Start a new session: empty the store, drop stale queued events, emit ``cleared``."""
        self._generation += 1
        self._clearing = True
        try:
            self.store.clear()
        finally:
            self._clearing = False
        self.cleared.emit()

    def _apply(self, generation: int, event: Event) -> None:
        if generation != self._generation:
            log.debug("Dropped stale event from generation %d: %r", generation, event)
            return
        self.store.apply(event)

    def _republish(self, event: Event) -> None:
        if isinstance(event, ItemAdded):
            self.item_added.emit(event.item)
        elif isinstance(event, ItemUpdated):
            self.item_updated.emit(event.item)
        elif isinstance(event, ItemRemoved):
            # A clear is announced once via ``cleared``; per-item removals would only
            # make views do O(n) work for nothing.
            if not self._clearing:
                self.item_removed.emit(event.kind, event.item_id)
        else:
            self.source_error.emit(event)
