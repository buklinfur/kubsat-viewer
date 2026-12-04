from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from vc0706 import MAGIC
from vc0706.testing import make_offsets, make_stream


def run(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "vc0706", *map(str, args)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_complete_frame(tmp_path: Path, jpeg: bytes) -> None:
    src = tmp_path / "0001.vc0706"
    src.write_bytes(make_stream(jpeg))
    proc = run(src, "--json")
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "0001.jpg").read_bytes() == jpeg
    rep = json.loads(proc.stdout)
    assert rep["is_complete"] is True and rep["has_eoi"] is True
    assert rep["bytes"] == len(jpeg) and rep["completeness"] == 1.0
    assert rep["chunk_map"] == [[0, len(jpeg)]]
    assert rep["output"] == str(tmp_path / "0001.jpg")
    assert set(rep) >= {"input", "responses", "warnings", "gaps"}
    assert rep["format"] == "raw_uart"


def test_partial_frame_is_written_with_code_1(tmp_path: Path, jpeg: bytes) -> None:
    stream = make_stream(jpeg)
    src = tmp_path / "cut.vc0706"
    src.write_bytes(stream[: len(stream) * 6 // 10])
    out = tmp_path / "out.jpg"
    proc = run(src, "-o", out, "--json", "--expected-length", str(len(jpeg)), "--serial", "0x00")
    assert proc.returncode == 1, proc.stderr
    rep = json.loads(proc.stdout)
    assert rep["is_complete"] is False and 0.4 < rep["completeness"] < 0.7
    assert out.read_bytes() == jpeg[: rep["bytes"]]


def test_input_errors_give_code_2(tmp_path: Path) -> None:
    assert run(tmp_path / "missing.vc0706").returncode == 2
    junk = tmp_path / "junk.vc0706"
    junk.write_bytes(b"no camera responses here")
    proc = run(junk, "--json")
    assert proc.returncode == 2 and proc.stdout == ""
    assert not (tmp_path / "junk.jpg").exists()
    assert run("--no-such-flag").returncode == 2


def test_never_overwrites_input(tmp_path: Path, jpeg: bytes) -> None:
    src = tmp_path / "frame.jpg"
    src.write_bytes(make_stream(jpeg))
    assert run(src).returncode == 2
    assert src.read_bytes() == make_stream(jpeg)


def test_unwritable_output(tmp_path: Path, jpeg: bytes) -> None:
    src = tmp_path / "a.vc0706"
    src.write_bytes(make_stream(jpeg))
    assert run(src, "-o", tmp_path / "no" / "such" / "dir.jpg").returncode == 2


def test_offsets_complete_and_with_holes(tmp_path: Path, jpeg: bytes) -> None:
    src = tmp_path / "0002.vc0706"
    src.write_bytes(make_offsets(jpeg, loss=0.2, seed=1, max_attempts=20))
    proc = run(src, "--json", "--expected-length", str(len(jpeg)))
    assert proc.returncode == 0, proc.stderr
    rep = json.loads(proc.stdout)
    assert rep["format"] == "offsets" and rep["is_complete"] is True
    assert (tmp_path / "0002.jpg").read_bytes() == jpeg

    holes = tmp_path / "0003.vc0706"
    holes.write_bytes(make_offsets(jpeg, loss=0.3, seed=2, retry=False))
    proc = run(holes, "--json", "--expected-length", str(len(jpeg)))
    assert proc.returncode == 1, proc.stderr
    rep = json.loads(proc.stdout)
    assert len(rep["chunk_map"]) > 1 and rep["gaps"][0] == rep["bytes"]
    assert (tmp_path / "0003.jpg").read_bytes() == jpeg[: rep["bytes"]]


def test_explicit_format_overrides_detection(tmp_path: Path, jpeg: bytes) -> None:
    src = tmp_path / "raw.vc0706"
    src.write_bytes(make_stream(jpeg))
    proc = run(src, "--format", "offsets")
    assert proc.returncode == 2 and "no VC0706O1 header" in proc.stderr
    empty = tmp_path / "empty.vc0706"
    empty.write_bytes(MAGIC)
    proc = run(empty)
    assert proc.returncode == 2 and "no chunk records" in proc.stderr
