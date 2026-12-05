from __future__ import annotations

import threading

from pytestqt.qtbot import QtBot

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.core.events import ItemAdded, ItemRemoved, SourceError
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from tests.factories import photo


def test_events_from_worker_thread_are_applied_in_gui_thread(qtbot: QtBot) -> None:
    store = SessionStore()
    bridge = StoreBridge(store)
    applied_in: list[threading.Thread] = []
    store.subscribe(lambda _e: applied_in.append(threading.current_thread()))
    emit = bridge.emitter()
    worker = threading.Thread(target=lambda: [emit(ItemAdded(photo(f"{i}.jpg"))) for i in range(5)])
    with qtbot.waitSignals([bridge.item_added] * 5, timeout=2000):
        worker.start()
        worker.join()
    assert store.count(DataKind.PHOTO) == 5
    assert set(applied_in) == {threading.main_thread()}


def test_signals_mirror_store_changes(qtbot: QtBot) -> None:
    store = SessionStore()
    bridge = StoreBridge(store)
    emit = bridge.emitter()
    with qtbot.waitSignal(bridge.item_added) as added:
        emit(ItemAdded(photo("a.jpg")))
    assert added.args is not None and added.args[0].id == "a.jpg"
    with qtbot.waitSignal(bridge.item_updated):
        emit(ItemAdded(photo("a.jpg", warnings=("x",))))  # normalized to an update
    with qtbot.waitSignal(bridge.item_removed) as removed:
        emit(ItemRemoved(DataKind.PHOTO, "a.jpg"))
    assert removed.args == [DataKind.PHOTO, "a.jpg"]
    with qtbot.waitSignal(bridge.source_error):
        emit(SourceError("boom"))


def test_clear_drops_events_of_previous_session(qtbot: QtBot) -> None:
    store = SessionStore()
    bridge = StoreBridge(store)
    old_emit = bridge.emitter()
    old_emit(ItemAdded(photo("old.jpg")))  # queued, not yet delivered
    with qtbot.waitSignal(bridge.cleared):
        bridge.clear()
    with qtbot.assertNotEmitted(bridge.item_removed):
        bridge.emitter()(ItemAdded(photo("new.jpg")))
        qtbot.waitUntil(lambda: store.count(DataKind.PHOTO) == 1)
    assert [p.id for p in store.items(DataKind.PHOTO)] == ["new.jpg"]
