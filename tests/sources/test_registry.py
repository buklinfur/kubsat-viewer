from __future__ import annotations

from pathlib import Path

import pytest

from kubsat_viewer.core.events import Emit
from kubsat_viewer.sources import registry
from kubsat_viewer.sources.base import Source, SourceOpenError
from kubsat_viewer.sources.folder import FolderSource


class DummySource:
    name = "dummy"

    def __init__(self, uri: str, *, watch: bool = False) -> None:
        self.uri = uri
        self.watch = watch

    def start(self, emit: Emit) -> None:
        pass

    def stop(self) -> None:
        pass


@pytest.fixture
def clean_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_factories", dict(registry._factories))


def test_folder_is_builtin(tmp_path: Path) -> None:
    assert "folder" in registry.available()
    source = registry.create("folder", str(tmp_path))
    assert isinstance(source, FolderSource)
    assert source.name == "folder"


def test_folder_satisfies_protocol(tmp_path: Path) -> None:
    source: Source = FolderSource(str(tmp_path))  # checked by mypy as well
    assert source.name == "folder"


def test_unknown_source() -> None:
    with pytest.raises(KeyError, match="available: .*folder"):
        registry.create("nope", "x")


def test_open_error_propagates(tmp_path: Path) -> None:
    with pytest.raises(SourceOpenError):
        registry.create("folder", str(tmp_path / "missing"))


@pytest.mark.usefixtures("clean_registry")
def test_register_new_source() -> None:
    registry.register("dummy", DummySource)
    assert registry.available() == ["dummy", "folder"]
    source = registry.create("dummy", "uri")
    assert isinstance(source, DummySource) and source.uri == "uri" and not source.watch
    watching = registry.create("dummy", "uri", watch=True)
    assert isinstance(watching, DummySource) and watching.watch


def test_folder_gets_the_watch_option(tmp_path: Path) -> None:
    source = registry.create("folder", str(tmp_path), watch=True)
    assert isinstance(source, FolderSource) and source.watch


@pytest.mark.usefixtures("clean_registry")
def test_duplicate_name_rejected() -> None:
    with pytest.raises(ValueError):
        registry.register("folder", DummySource)
