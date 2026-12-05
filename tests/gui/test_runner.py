from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from kubsat_viewer.app.bridge import StoreBridge
from kubsat_viewer.app.runner import SourceRunner
from kubsat_viewer.core.events import Emit
from kubsat_viewer.core.models import DataKind
from kubsat_viewer.core.store import SessionStore
from kubsat_viewer.sources import registry
from kubsat_viewer.sources.base import SourceOpenError


def make_runner() -> tuple[SessionStore, SourceRunner]:
    store = SessionStore()
    bridge = StoreBridge(store)
    runner = SourceRunner(bridge, bridge)
    return store, runner


def test_open_folder_loads_all_photos(qtbot: QtBot, sample_session: Path) -> None:
    store, runner = make_runner()
    with qtbot.waitSignal(runner.finished, timeout=5000):
        runner.open("folder", str(sample_session))
    qtbot.waitUntil(lambda: store.count(DataKind.PHOTO) == 15)
    assert not runner.is_running
    assert (runner.source_name, runner.uri) == ("folder", str(sample_session))


def test_open_another_folder_replaces_session(
    qtbot: QtBot, sample_session: Path, tmp_path: Path
) -> None:
    store, runner = make_runner()
    with qtbot.waitSignal(runner.finished, timeout=5000):
        runner.open("folder", str(sample_session))
    (tmp_path / "x.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    with qtbot.waitSignal(runner.finished, timeout=5000):
        runner.open("folder", str(tmp_path))
    qtbot.waitUntil(lambda: store.count(DataKind.PHOTO) == 1)
    assert [p.id for p in store.items(DataKind.PHOTO)] == ["x.jpg"]


def test_failed_open_keeps_current_session(
    qtbot: QtBot, sample_session: Path, tmp_path: Path
) -> None:
    store, runner = make_runner()
    with qtbot.waitSignal(runner.finished, timeout=5000):
        runner.open("folder", str(sample_session))
    qtbot.waitUntil(lambda: store.count(DataKind.PHOTO) == 15)
    with pytest.raises(SourceOpenError):
        runner.open("folder", str(tmp_path / "missing"))
    with pytest.raises(KeyError):
        runner.open("nope", str(sample_session))
    assert store.count(DataKind.PHOTO) == 15
    assert runner.uri == str(sample_session)


class _Crashing:
    name = "crashing"

    def __init__(self, uri: str, *, watch: bool = False) -> None:
        pass

    def start(self, emit: Emit) -> None:
        raise RuntimeError("driver bug")

    def stop(self) -> None:
        pass


def test_crashing_source_becomes_fatal_error(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_factories", {**registry._factories, "crashing": _Crashing})
    store, runner = make_runner()
    with qtbot.waitSignal(runner.finished, timeout=5000):
        runner.open("crashing", "x")
    qtbot.waitUntil(lambda: len(store.errors) == 1)
    assert store.errors[0].fatal and "driver bug" in store.errors[0].message


def test_stop_without_source_is_noop() -> None:
    _, runner = make_runner()
    runner.stop()
    assert not runner.is_running
