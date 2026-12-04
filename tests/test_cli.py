from __future__ import annotations

import logging
from pathlib import Path

import pytest

from kubsat_viewer import __version__, cli, exit_codes
from kubsat_viewer.logging_setup import LOG_FILE_NAME, setup_logging


@pytest.fixture(autouse=True)
def _log_to_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests from writing into the real per-user log directory."""
    real = setup_logging
    monkeypatch.setattr(
        cli, "setup_logging", lambda verbose=False: real(verbose, directory=tmp_path / "logs")
    )


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--version"]) == exit_codes.SUCCESS
    assert __version__ in capsys.readouterr().out


def test_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--help"]) == exit_codes.SUCCESS
    assert "--source" in capsys.readouterr().out


def test_unknown_option_is_invalid_input() -> None:
    assert cli.main(["--no-such-option"]) == exit_codes.ERR_INVALID_INPUT


def test_missing_folder_is_invalid_input(tmp_path: Path) -> None:
    assert cli.main([str(tmp_path / "missing")]) == exit_codes.ERR_INVALID_INPUT


def test_setup_logging_writes_file_and_is_idempotent(tmp_path: Path) -> None:
    path = setup_logging(verbose=True, directory=tmp_path)
    path = setup_logging(verbose=True, directory=tmp_path)
    assert path == tmp_path / LOG_FILE_NAME
    logging.getLogger("kubsat_viewer.test").info("hello")
    root = logging.getLogger()
    ours = [h for h in root.handlers if getattr(h, "_kubsat_viewer_handler", False)]
    assert len(ours) == 2  # one file + one console, not duplicated
    for handler in ours:
        handler.flush()
    assert "hello" in path.read_text(encoding="utf-8")


def test_watch_is_on_by_default_and_can_be_switched_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(cli, "run_gui", lambda *args: calls.append(args) or exit_codes.SUCCESS)
    assert cli.main([str(tmp_path)]) == exit_codes.SUCCESS
    assert cli.main([str(tmp_path), "--no-watch"]) == exit_codes.SUCCESS
    assert calls == [(tmp_path, "folder", True), (tmp_path, "folder", False)]
