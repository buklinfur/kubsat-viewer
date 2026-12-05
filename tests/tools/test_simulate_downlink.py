"""The downlink simulator writes what the folder source reads, as the radio program would."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from kubsat_viewer import exit_codes
from kubsat_viewer.core.events import Event, ItemAdded
from kubsat_viewer.core.models import Photo, TelemetryLog
from kubsat_viewer.core.telemetry import Timeline
from kubsat_viewer.sources.folder import FolderSource
from tests.vc0706.conftest import make_jpeg
from tools import simulate_downlink as sim

ROOT = Path(__file__).resolve().parent.parent.parent


def no_sleep(_seconds: float) -> None:
    pass


@pytest.fixture
def src(tmp_path: Path) -> Path:
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(make_jpeg(1))
    (folder / "b.jpg").write_bytes(make_jpeg(2))
    (folder / "b.json").write_text("{}", encoding="utf-8")  # not a JPEG: skipped
    (folder / "c.vc0706").write_bytes(b"VC0706O1")
    (folder / "d.jpg").write_bytes(make_jpeg(3)[:500])  # truncated: skipped
    return folder


def scan(root: Path) -> dict[str, Photo]:
    events: list[Event] = []
    FolderSource(str(root)).start(events.append)
    return {
        e.item.id: e.item for e in events if isinstance(e, ItemAdded) and isinstance(e.item, Photo)
    }


def test_offsets_with_losses_are_re_requested_to_complete_frames(src: Path, tmp_path: Path) -> None:
    out = tmp_path / "live"
    args = [str(src), str(out), "--loss", "0.3", "--count", "3", "--seed", "4"]
    assert sim.main(args, sleep=no_sleep) == exit_codes.SUCCESS
    photos = scan(out)
    assert sorted(photos) == ["0001.vc0706", "0002.vc0706", "0003.vc0706"]
    a = (src / "a.jpg").read_bytes()
    assert photos["0003.vc0706"].jpeg == a  # sources are taken round and round
    for photo in photos.values():
        assert photo.is_complete and photo.meta.warnings == ()
        transfer = photo.meta.transfer
        assert transfer is not None and not transfer.in_progress and photo.meta.contract == 2
        assert transfer.chunks_sent is not None and transfer.chunks_retried
        assert transfer.duration_s
        rate = photo.received_bytes / transfer.duration_s
        # Useful bytes over all air time, lost requests included: below the link rate.
        assert 0.5 * 60 < rate < 60
    assert not list(out.glob("*.tmp"))
    events: list[Event] = []
    FolderSource(str(out)).start(events.append)
    logs = [e.item for e in events if isinstance(e, ItemAdded) and isinstance(e.item, TelemetryLog)]
    timeline = Timeline(logs)
    assert timeline.types == ("TMI_11", "TMI_8")
    for photo in photos.values():
        when = timeline.photo_time(photo)
        assert when is not None and when.source == "tmi"
        assert [n.offset_s for n in timeline.nearest(when.time)] == [0.0, 0.0]


def test_retries_at_the_end_also_complete(src: Path, tmp_path: Path) -> None:
    out = tmp_path / "end"
    args = [str(src / "b.jpg"), str(out), "--loss", "0.2", "--retry-after", "0"]
    assert sim.main(args, sleep=no_sleep) == exit_codes.SUCCESS
    (photo,) = scan(out).values()
    assert photo.is_complete


def test_raw_format_keeps_the_holes(src: Path, tmp_path: Path) -> None:
    out = tmp_path / "raw"
    args = [str(src / "a.jpg"), str(out), "--format", "raw", "--loss", "0.3", "--seed", "1"]
    assert sim.main(args, sleep=no_sleep) == exit_codes.SUCCESS
    (photo,) = scan(out).values()
    assert not photo.is_complete
    assert photo.completeness is not None and photo.completeness < 1
    transfer = photo.meta.transfer
    assert transfer is not None and transfer.chunks_retried == 0


def test_names_continue_and_time_follows_the_rate(src: Path, tmp_path: Path) -> None:
    out = tmp_path / "s"
    out.mkdir()
    (out / "0041.vc0706").write_bytes(b"")
    slept: list[float] = []
    args = [str(src / "a.jpg"), str(out), "--loss", "0", "--rate", "100", "--speedup", "50"]
    assert sim.main(args, sleep=slept.append) == exit_codes.SUCCESS
    meta = json.loads((out / "0042.json").read_text(encoding="utf-8"))
    transfer = meta["transfer"]
    size = (src / "a.jpg").stat().st_size
    padded = size + -size % 4
    assert transfer["bytes_expected"] == size and transfer["chunks_retried"] == 0
    assert sum(slept) == pytest.approx(padded / 100 / 50)  # real time is 50 times shorter
    seconds = (
        sim.datetime.fromisoformat(transfer["finished_at"])
        - sim.datetime.fromisoformat(transfer["started_at"])
    ).total_seconds()
    assert seconds == pytest.approx(padded / 100, abs=1e-3)  # simulated time is not


def test_interrupt_marks_the_photo_finished(src: Path, tmp_path: Path) -> None:
    calls = 0

    def interrupting(_seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 10:
            raise KeyboardInterrupt

    out = tmp_path / "cut"
    args = [str(src / "a.jpg"), str(out), "--loss", "0"]
    assert sim.main(args, sleep=interrupting) == exit_codes.INTERRUPTED
    transfer = json.loads((out / "0001.json").read_text(encoding="utf-8"))["transfer"]
    assert "finished_at" in transfer and transfer["chunks_sent"] == 9
    (photo,) = scan(out).values()
    assert not photo.is_complete and photo.chunk_map == ((0, 9 * 64),)


@pytest.mark.parametrize(
    "extra",
    [
        ["--rate", "0"],
        ["--chunk", "30"],
        ["--loss", "1"],
        ["--count", "-1"],
        ["--retry-after", "-2"],
        ["--nope"],
    ],
)
def test_bad_arguments(src: Path, tmp_path: Path, extra: list[str]) -> None:
    args = [str(src), str(tmp_path / "x"), *extra]
    assert sim.main(args, sleep=no_sleep) == exit_codes.ERR_INVALID_INPUT


def test_only_whole_jpegs_are_sources(src: Path) -> None:
    assert [p.name for p in sim.find_sources(src)] == ["a.jpg", "b.jpg"]


def test_source_without_jpegs(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    assert sim.main([str(tmp_path), str(tmp_path / "x")]) == exit_codes.ERR_INVALID_INPUT


def test_json_replace_retries_while_the_file_is_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = sim.os.replace
    failures = [PermissionError(13, "busy"), PermissionError(13, "busy")]

    def flaky(a: Path, b: Path) -> None:
        if failures:
            raise failures.pop()
        real(a, b)

    monkeypatch.setattr(sim.os, "replace", flaky)
    sim.write_json(tmp_path / "m.json", {"a": 1}, sleep=no_sleep)
    assert json.loads((tmp_path / "m.json").read_text(encoding="utf-8")) == {"a": 1}


def test_runs_as_a_script(src: Path, tmp_path: Path) -> None:
    script = ROOT / "tools" / "simulate_downlink.py"
    out = tmp_path / "script"
    proc = subprocess.run(
        [sys.executable, str(script), str(src / "a.jpg"), str(out), "--speedup", "1e9"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert (out / "0001.vc0706").exists() and (out / "0001.json").exists()
