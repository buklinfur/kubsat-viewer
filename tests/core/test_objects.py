"""Object analysis on synthetic stand photos: framed pictures on a white board."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import numpy as np
from PIL import Image

from kubsat_viewer.core.objects import (
    CONTRAST_MIN,
    analyse,
    csv_columns,
    csv_rows,
    decoded_mask,
    export_csv,
    find_regions,
    group,
    to_work,
)
from kubsat_viewer.core.telemetry import Timeline
from tests.factories import T0, photo, telemetry_log, tmi_line

CELL, GAP, TOP = 30, 8, 30


def picture(seed: int, level: float = 1.0) -> np.ndarray:
    """A distinct printed picture: blobs on a dark field."""
    rng = np.random.default_rng(seed)
    small = rng.random((6, 6)) ** 3 * 200 * level
    big = np.asarray(Image.fromarray(small.astype(np.uint8)).resize((CELL, CELL)))
    return np.stack([big, big * 0.8, big * 0.6], axis=2).astype(np.uint8)


def board(seeds: list[int], *, x0: int = 6, level: float = 1.0) -> Image.Image:
    """A dark room with a white board holding the given pictures left to right."""
    img = np.full((120, 160, 3), 15, dtype=np.uint8)
    width = len(seeds) * (CELL + GAP) + GAP
    img[TOP - GAP : TOP + CELL + GAP, x0 : x0 + width] = int(210 * level) + 20
    for i, seed in enumerate(seeds):
        x = x0 + GAP + i * (CELL + GAP)
        img[TOP : TOP + CELL, x : x + CELL] = picture(seed, level)
    return Image.fromarray(img)


def test_finds_every_framed_picture() -> None:
    boxes = find_regions(to_work(board([1, 2, 3])))
    assert len(boxes) == 3
    xs = [b[0] for b in boxes]
    assert xs == sorted(xs)
    for x, y, w, h in boxes:
        assert abs(w - CELL) <= 3 and abs(h - CELL) <= 3 and abs(y - TOP) <= 2


def test_repeated_pictures_are_one_object() -> None:
    result = analyse([("a.jpg", board([1, 2, 3])), ("b.jpg", board([2, 3, 4], x0=40))])
    assert len(result.confident) == 4
    assert result.repeats == 2
    shared = [o for o in result.objects if len(o.photo_ids) == 2]
    assert len(shared) == 2 and all(o.photo_ids == ("a.jpg", "b.jpg") for o in shared)
    assert [f.regions for f in result.frames] == [3, 3]


def test_dark_pictures_do_not_count() -> None:
    result = analyse([("dark.jpg", board([5], level=0.08))])
    assert all(s.contrast < CONTRAST_MIN for o in result.objects for s in o.sightings)
    assert result.confident == ()


def test_grey_tail_of_a_truncated_frame_is_ignored() -> None:
    img = np.asarray(board([1, 2, 3])).copy()
    img[40:] = 128  # Pillow's filler after the cut
    rgb = to_work(Image.fromarray(img))
    assert decoded_mask(rgb)[:, 0].sum() == 40
    assert find_regions(rgb) == []  # the pictures are cut: no half-pictures


def test_errors_and_empty_frames_are_reported() -> None:
    blank = Image.new("RGB", (320, 240), (10, 10, 10))
    result = analyse([("bad.jpg", "не декодируется"), ("blank.jpg", blank)])
    assert result.objects == ()
    assert [(f.photo_id, f.regions, f.error) for f in result.frames] == [
        ("bad.jpg", 0, "не декодируется"),
        ("blank.jpg", 0, ""),
    ]


def test_progress_is_reported_per_photo() -> None:
    calls: list[tuple[int, int]] = []
    analyse([("a", board([1])), ("b", board([2]))], lambda d, t: calls.append((d, t)))
    assert calls == [(1, 2), (2, 2)]


def test_group_merges_only_alike() -> None:
    m = np.array([[1.0, 0.9, 0.1], [0.9, 1.0, 0.2], [0.1, 0.2, 1.0]])
    assert group(m) == [[0, 1], [2]]


def test_counted_objects_are_numbered_first() -> None:
    result = analyse([("dark.jpg", board([5], level=0.08)), ("a.jpg", board([1]))])
    assert [o.confident for o in result.objects] == [True, False]
    assert [o.number for o in result.objects] == [1, 2]


def test_csv_has_a_row_per_sighting_with_nearest_telemetry(tmp_path: Path) -> None:
    result = analyse([("a.jpg", board([1, 2])), ("b.jpg", board([2, 3], x0=40))])
    photos = {
        "a.jpg": photo("a.jpg", taken_at=T0),
        "b.jpg": photo("b.jpg", taken_at=T0 + timedelta(seconds=60)),
    }
    timeline = Timeline([telemetry_log(tmi_line(T0 + timedelta(seconds=3), gyro=[1, 2, 3]))])
    rows = csv_rows(result, timeline, photos)
    assert len(rows) == 4
    assert csv_columns(timeline)[-3:] == ["TMI_8_time", "TMI_8_dt_s", "TMI_8_data"]
    first = rows[0]
    assert first[:5] == ["1", "1", "a.jpg", T0.isoformat(), "meta"]
    assert 0 < float(first[5]) < 1 and 0 < float(first[6]) < 1
    assert first[-2:] == ["3", '{"gyro": [1, 2, 3]}']
    shared = [r for r in rows if r[0] == rows[1][0]]
    assert {r[2] for r in shared} == {"a.jpg", "b.jpg"}

    out = tmp_path / "objects.csv"
    export_csv(result, Timeline([]), {}, out)
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 5 and lines[1].split(",")[3:5] == ["", ""]  # no time without a photo
