from __future__ import annotations

from datetime import timedelta

from kubsat_viewer.core.events import Event, ItemAdded, ItemRemoved, ItemUpdated, SourceError
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from kubsat_viewer.core.telemetry import EPOCH
from tests.factories import T0, photo


def recording(store: SessionStore) -> list[Event]:
    events: list[Event] = []
    store.subscribe(events.append)
    return events


def test_add_get_and_notify() -> None:
    store = SessionStore()
    events = recording(store)
    p = photo("a.jpg")
    store.apply(ItemAdded(p))
    assert store.get(DataKind.PHOTO, "a.jpg") is p
    assert store.count(DataKind.PHOTO) == 1
    assert events == [ItemAdded(p)]


def test_get_unknown_returns_none() -> None:
    store = SessionStore()
    assert store.get(DataKind.PHOTO, "x") is None
    assert store.items(DataKind.LOG) == []


def test_add_of_existing_id_is_normalized_to_update() -> None:
    store = SessionStore()
    events = recording(store)
    store.apply(ItemAdded(photo("a.jpg", warnings=("old",))))
    new = photo("a.jpg", warnings=("new",))
    store.apply(ItemAdded(new))
    assert events[-1] == ItemUpdated(new)
    assert store.get(DataKind.PHOTO, "a.jpg") is new
    assert store.count(DataKind.PHOTO) == 1


def test_update_of_unknown_id_is_normalized_to_add() -> None:
    store = SessionStore()
    events = recording(store)
    p = photo("a.jpg")
    store.apply(ItemUpdated(p))
    assert events == [ItemAdded(p)]


def test_remove() -> None:
    store = SessionStore()
    store.apply(ItemAdded(photo("a.jpg")))
    events = recording(store)
    store.apply(ItemRemoved(DataKind.PHOTO, "a.jpg"))
    assert store.get(DataKind.PHOTO, "a.jpg") is None
    assert events == [ItemRemoved(DataKind.PHOTO, "a.jpg")]


def test_remove_unknown_is_silent() -> None:
    store = SessionStore()
    events = recording(store)
    store.apply(ItemRemoved(DataKind.PHOTO, "nope"))
    assert events == []


def test_errors_are_kept_and_forwarded() -> None:
    store = SessionStore()
    events = recording(store)
    err = SourceError("boom", "x")
    store.apply(err)
    assert store.errors == (err,)
    assert events == [err]


def test_items_order_by_time_then_id_missing_time_last() -> None:
    store = SessionStore()
    for p in [
        photo("z.jpg"),
        photo("b.jpg", taken_at=T0 + timedelta(minutes=1)),
        photo("a.jpg"),
        photo("c.jpg", taken_at=T0 + timedelta(minutes=1)),
        photo("d.jpg", taken_at=T0),
    ]:
        store.apply(ItemAdded(p))
    assert [p.id for p in store.items(DataKind.PHOTO)] == [
        "d.jpg",
        "b.jpg",
        "c.jpg",
        "a.jpg",
        "z.jpg",
    ]


def test_items_order_mixes_time_zones_correctly() -> None:
    from datetime import timezone

    store = SessionStore()
    later_in_utc = T0.astimezone(timezone(timedelta(hours=7))) + timedelta(seconds=1)
    store.apply(ItemAdded(photo("b.jpg", taken_at=later_in_utc)))
    store.apply(ItemAdded(photo("a.jpg", taken_at=T0)))
    assert [p.id for p in store.items(DataKind.PHOTO)] == ["a.jpg", "b.jpg"]


def test_items_order_is_refreshed_after_update() -> None:
    store = SessionStore()
    store.apply(ItemAdded(photo("a.jpg", taken_at=T0)))
    store.apply(ItemAdded(photo("b.jpg", taken_at=T0 + timedelta(minutes=1))))
    assert [p.id for p in store.items(DataKind.PHOTO)] == ["a.jpg", "b.jpg"]
    store.apply(ItemUpdated(photo("a.jpg", taken_at=T0 + timedelta(minutes=2))))
    assert [p.id for p in store.items(DataKind.PHOTO)] == ["b.jpg", "a.jpg"]


def test_items_returns_a_copy() -> None:
    store = SessionStore()
    store.apply(ItemAdded(photo("a.jpg")))
    store.items(DataKind.PHOTO).clear()
    assert store.count(DataKind.PHOTO) == 1
    assert len(store.items(DataKind.PHOTO)) == 1


def test_clear_removes_everything_and_notifies() -> None:
    store = SessionStore()
    store.apply(ItemAdded(photo("a.jpg")))
    store.apply(ItemAdded(photo("b.jpg")))
    store.apply(SourceError("x"))
    events = recording(store)
    store.clear()
    assert store.items(DataKind.PHOTO) == []
    assert store.errors == ()
    assert sorted(e.item_id for e in events if isinstance(e, ItemRemoved)) == ["a.jpg", "b.jpg"]


def test_unsubscribe_is_idempotent() -> None:
    store = SessionStore()
    events: list[Event] = []
    unsubscribe = store.subscribe(events.append)
    unsubscribe()
    unsubscribe()
    store.apply(ItemAdded(photo()))
    assert events == []


def test_failing_listener_does_not_break_others() -> None:
    store = SessionStore()

    def broken(event: Event) -> None:
        raise RuntimeError("listener bug")

    store.subscribe(broken)
    events = recording(store)
    store.apply(ItemAdded(photo()))
    assert len(events) == 1
    assert store.count(DataKind.PHOTO) == 1


def test_numbers_in_names_sort_as_numbers() -> None:
    store = SessionStore()
    for item_id in ["photo_10.jpg", "photo_2.bin", "photo_1.jpg", "photos/photo_3.jpg"]:
        store.apply(ItemAdded(photo(item_id)))
    assert [p.id for p in store.items(DataKind.PHOTO)] == [
        "photo_1.jpg",
        "photo_2.bin",
        "photo_10.jpg",
        "photos/photo_3.jpg",
    ]


def test_time_in_the_name_orders_photos_without_json() -> None:
    store = SessionStore()
    for p in [
        photo("photo_4005518723.jpg"),
        photo("photo_4005518530.jpg"),
        photo("x.jpg", taken_at=EPOCH + timedelta(seconds=4005518600)),
        photo("a.jpg"),
    ]:
        store.apply(ItemAdded(p))
    assert [p.id for p in store.photos()] == [
        "photo_4005518530.jpg",
        "x.jpg",
        "photo_4005518723.jpg",
        "a.jpg",
    ]
