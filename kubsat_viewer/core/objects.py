"""Object analysis: which printed pictures of the stand the photos show, and how many differ.

The stand has boards with printed pictures in white frames. A wide-angle frame shows several
of them, so one photo is not one object. The analysis finds the framed pictures in every
photo (``find_regions``), compares the pictures of different photos (``similarity``) and
groups the alike ones (``analyse``): one group is one object however often it was shot.
Nothing about the stand is hard-coded: no list of pictures, no board positions.

Invariants: pure functions of the pixels, numpy and Pillow only, CPU, no Qt. Every image is
first scaled to ``WORK_WIDTH`` so thresholds mean the same for any camera resolution. A
region always lies inside the decoded part of the frame (the grey tail Pillow paints after a
truncated JPEG is never analysed). The result does not depend on the input order except for
the numbering of objects: counted ones first, then by the first sighting. The CSV export has one row
per sighting with the nearest telemetry record of every type, ``data`` as received (D-023).
"""

from __future__ import annotations

import csv
import json
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from kubsat_viewer.core.models import Photo
from kubsat_viewer.core.telemetry import Timeline

WORK_WIDTH = 160  # the stand camera's 160x120; larger frames are scaled down to it

Box = tuple[int, int, int, int]  # x, y, w, h in pixels of the work image
Array = np.ndarray

# Tuned on the real photos of 2026-12-05 (dark room, LED lit boards, 160x120 JPEG).
SAME_OBJECT = 0.52  # mean similarity at which two groups are one object
CONTRAST_MIN = 30.0  # p95-p5 of a crop; below it the picture is too dark to name a new object
DESC_SIZE = 32
FRAMED_MIN = 0.7  # lamp and glare blobs are dark too, but not in a white frame


@dataclass(frozen=True)
class Sighting:
    """One picture found in one photo. ``crop`` is RGB bytes of size ``crop_size``."""

    photo_id: str
    box: Box
    frame_size: tuple[int, int]
    contrast: float
    crop: bytes
    crop_size: tuple[int, int]

    @property
    def bright(self) -> bool:
        return self.contrast >= CONTRAST_MIN

    @property
    def center(self) -> tuple[float, float]:
        """Centre of the picture in the frame, 0..1 from the left and from the top."""
        x, y, w, h = self.box
        fw, fh = self.frame_size
        return ((x + w / 2) / fw, (y + h / 2) / fh)


@dataclass(frozen=True)
class SceneObject:
    """A picture seen in one or more photos. Not ``confident`` = only dark sightings."""

    number: int
    sightings: tuple[Sighting, ...]

    @property
    def confident(self) -> bool:
        return any(s.bright for s in self.sightings)

    @property
    def photo_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(s.photo_id for s in self.sightings))


@dataclass(frozen=True)
class FrameReport:
    photo_id: str
    regions: int
    decoded: float  # share of rows that were really decoded, 0..1
    brightness: float  # mean of the decoded part, 0..255
    error: str = ""


@dataclass(frozen=True)
class Analysis:
    objects: tuple[SceneObject, ...]
    frames: tuple[FrameReport, ...]

    @property
    def confident(self) -> tuple[SceneObject, ...]:
        return tuple(o for o in self.objects if o.confident)

    @property
    def repeats(self) -> int:
        """Sightings of confident objects beyond the first one."""
        return sum(len(o.sightings) - 1 for o in self.confident)


# --- image helpers -----------------------------------------------------------------------


def to_work(image: Image.Image) -> Array:
    """RGB uint8 array ``WORK_WIDTH`` wide."""
    rgb = image.convert("RGB")
    if rgb.width != WORK_WIDTH:
        height = max(1, round(rgb.height * WORK_WIDTH / rgb.width))
        rgb = rgb.resize((WORK_WIDTH, height), Image.Resampling.BOX)
    return np.asarray(rgb, dtype=np.uint8)


def decoded_mask(rgb: Array) -> Array:
    """False from the first row that is Pillow's grey filler of a truncated JPEG."""
    grey = np.all(np.abs(rgb.astype(np.int16) - 128) <= 2, axis=2).mean(axis=1) > 0.9
    mask = np.ones(rgb.shape[:2], dtype=bool)
    if grey.any():
        mask[int(np.argmax(grey)) :] = False
    return mask


def _box_mean(a: Array, k: int) -> Array:
    """Mean over a k x k window, edges replicated."""
    r = k // 2
    p = np.pad(a.astype(np.float64), r, mode="edge")
    c = np.pad(p.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    h, w = a.shape
    s = c[k : k + h, k : k + w] - c[0:h, k : k + w] - c[k : k + h, 0:w] + c[0:h, 0:w]
    return np.asarray(s / (k * k), dtype=np.float32)


def _gauss(a: Array, sigma: float) -> Array:
    r = int(3 * sigma)
    x = np.arange(-r, r + 1)
    k = np.exp(-(x**2) / (2 * sigma**2))
    k /= k.sum()
    p = np.pad(a, r, mode="edge")
    p = np.apply_along_axis(lambda m: np.convolve(m, k, mode="valid"), 0, p)
    p = np.apply_along_axis(lambda m: np.convolve(m, k, mode="valid"), 1, p)
    return np.asarray(p, dtype=np.float32)


def _extreme(mask: Array, ky: int, kx: int, op: Callable[..., Array], pad: bool) -> Array:
    p = np.pad(mask, ((ky // 2,) * 2, (kx // 2,) * 2), constant_values=pad)
    win = np.lib.stride_tricks.sliding_window_view(p, (ky, kx))
    return np.asarray(op(win, axis=(2, 3)))


def _open(mask: Array, ky: int, kx: int) -> Array:
    return _extreme(_extreme(mask, ky, kx, np.all, True), ky, kx, np.any, False)


def _close(mask: Array, k: int) -> Array:
    return _extreme(_extreme(mask, k, k, np.any, False), k, k, np.all, True)


def _hsv(rgb: Array) -> tuple[Array, Array]:
    f = rgb.astype(np.float32)
    v = f.max(axis=2)
    s = np.where(v > 0, (v - f.min(axis=2)) / np.maximum(v, 1) * 255, 0)
    return v, s


def white_mask(rgb: Array, decoded: Array) -> Array:
    """The white frames and board: brighter than the surroundings and not coloured.

    Brightness is stretched per image first, so dim and bright shots use one threshold.
    """
    v, s = _hsv(rgb)
    valid = v[decoded]
    if valid.size == 0:
        return np.zeros_like(decoded)
    lo, hi = np.percentile(valid, 2), np.percentile(valid, 99)
    v = np.clip((v - lo) / max(hi - lo, 1.0) * 255, 0, 255)
    local = _box_mean(v, 25)
    white = (v > local * 1.15 + 4) & (s < 110) & decoded & (v > 30)
    return np.asarray(_close(white, 3))


def _components(mask: Array) -> list[Array]:
    """4-connected components of ``mask`` as arrays of (row, col)."""
    seen = np.zeros_like(mask, dtype=bool)
    h, w = mask.shape
    out: list[Array] = []
    for y0, x0 in zip(*np.nonzero(mask)):
        if seen[y0, x0]:
            continue
        seen[y0, x0] = True
        queue, pixels = deque([(int(y0), int(x0))]), []
        while queue:
            y, x = queue.popleft()
            pixels.append((y, x))
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((ny, nx))
        out.append(np.array(pixels))
    return out


def _runs(flags: Array) -> list[tuple[int, int]]:
    """[start, end) of the True runs."""
    d = np.diff(np.concatenate(([0], flags.astype(np.int8), [0])))
    return list(zip(np.nonzero(d == 1)[0].tolist(), np.nonzero(d == -1)[0].tolist()))


def _iou(a: Box, b: Box) -> float:
    ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / float(a[2] * a[3] + b[2] * b[3] - inter)


def _plausible(w: int, h: int, height: int) -> bool:
    return h >= 0.2 * height and 0.45 < w / h < 2.2


# --- finding the pictures -----------------------------------------------------------------


def _holes(white: Array, decoded: Array) -> list[Box]:
    """Dark areas closed on all sides by white: a picture in its frame."""
    h, w = white.shape
    boxes: list[Box] = []
    for pix in _components(~white):
        ys, xs = pix[:, 0], pix[:, 1]
        y0, y1, x0, x1 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
        bw, bh = x1 - x0, y1 - y0
        if x0 == 0 or y0 == 0 or x1 >= w or y1 >= h:
            continue
        if not (0.012 * h * w <= len(pix) <= 0.25 * h * w) or not _plausible(bw, bh, h):
            continue
        # A picture is a quadrilateral: filled (inner bright spots included) it covers its box.
        inside = np.zeros((bh, bw), dtype=bool)
        inside[ys - y0, xs - x0] = True
        outside = _components(~inside)
        border = [
            c
            for c in outside
            if (c[:, 0].min() == 0 or c[:, 0].max() == bh - 1)
            or (c[:, 1].min() == 0 or c[:, 1].max() == bw - 1)
        ]
        filled = bh * bw - sum(len(c) for c in border)
        if filled < 0.8 * bh * bw or not decoded[y0:y1, x0:x1].all():
            continue
        boxes.append((x0, y0, bw, bh))
    return boxes


def _cells(white: Array, decoded: Array) -> list[Box]:
    """Cells between two vertical frame bars with a horizontal rail above and below.

    Catches pictures whose frame has a gap, which ``_holes`` misses.
    """
    h, w = white.shape
    vert = _open(white, 11, 1)
    hor = _open(white, 1, 11)
    longest = np.array([max((b - a for a, b in _runs(vert[:, x])), default=0) for x in range(w)])
    bars = _runs(longest >= 0.15 * h)
    boxes: list[Box] = []
    for (_, left), (right, _) in zip(bars, bars[1:]):
        cw = right - left
        if not 0.08 * w <= cw <= 0.5 * w:
            continue
        rows = np.nonzero(vert[:, left - 1] | vert[:, right])[0]
        if rows.size == 0:
            continue
        top, bottom = int(rows.min()), int(rows.max())
        cover = hor[:, left:right].mean(axis=1)
        mid = (top + bottom) // 2
        upper = [y for y in range(top, mid) if cover[y] > 0.4]
        lower = [y for y in range(mid, bottom + 1) if cover[y] > 0.4]
        if not upper or not lower:
            continue
        y0, y1 = max(upper) + 1, min(lower)
        ch = y1 - y0
        if ch <= 0 or not _plausible(cw, ch, h):
            continue
        if not decoded[y0:y1, left:right].all() or white[y0:y1, left:right].mean() > 0.35:
            continue
        boxes.append((left, y0, cw, ch))
    return boxes


def framed(white: Array, box: Box, margin: int = 3) -> float:
    """Share of white in a ring just outside ``box``: a printed picture has a white frame."""
    x, y, w, h = box
    y0, x0 = max(0, y - margin), max(0, x - margin)
    ring = white[y0 : y + h + margin, x0 : x + w + margin]
    inner = np.zeros_like(ring)
    inner[y - y0 : y - y0 + h, x - x0 : x - x0 + w] = True
    return float(ring[~inner].mean()) if (~inner).any() else 0.0


def find_regions(rgb: Array) -> list[Box]:
    """Boxes of the framed pictures in a work image, left to right."""
    decoded = decoded_mask(rgb)
    white = white_mask(rgb, decoded)
    boxes = _cells(white, decoded)
    for box in _holes(white, decoded):
        if all(_iou(box, b) < 0.3 for b in boxes):
            boxes.append(box)
    return sorted(b for b in boxes if framed(white, b) >= FRAMED_MIN)


# --- comparing pictures -------------------------------------------------------------------


def descriptor(crop: Array) -> Array:
    """Normalised fine detail of a picture: lighting and vignetting removed, frame cut off."""
    grey = np.asarray(
        Image.fromarray(crop).convert("L").resize((DESC_SIZE, DESC_SIZE), Image.Resampling.BOX),
        dtype=np.float32,
    )[2:-2, 2:-2]
    detail = grey - _gauss(grey, 5.0)
    return np.asarray((detail - detail.mean()) / (detail.std() + 1e-3), dtype=np.float32)


def similarity(a: Array, b: Array, shift: int = 2) -> float:
    """Best normalised cross-correlation of two descriptors over small shifts, -1..1."""
    n = a.shape[0]
    best = -1.0
    for dy in range(-shift, shift + 1):
        for dx in range(-shift, shift + 1):
            pa = a[max(0, dy) : n + min(0, dy), max(0, dx) : n + min(0, dx)]
            pb = b[max(0, -dy) : n + min(0, -dy), max(0, -dx) : n + min(0, -dx)]
            pa = (pa - pa.mean()) / (pa.std() + 1e-3)
            pb = (pb - pb.mean()) / (pb.std() + 1e-3)
            best = max(best, float((pa * pb).mean()))
    return best


def group(matrix: Array, threshold: float = SAME_OBJECT) -> list[list[int]]:
    """Average-linkage clustering: merge the most alike groups while they are alike enough."""
    groups = [[i] for i in range(matrix.shape[0])]
    while len(groups) > 1:
        best, pair = threshold, None
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                score = float(matrix[np.ix_(groups[i], groups[j])].mean())
                if score >= best:
                    best, pair = score, (i, j)
        if pair is None:
            break
        i, j = pair
        groups[i] = sorted(groups[i] + groups.pop(j))
    return sorted(groups)


# --- the analysis -------------------------------------------------------------------------


def _contrast(crop: Array) -> float:
    grey = crop.astype(np.float32).mean(axis=2)
    return float(np.percentile(grey, 95) - np.percentile(grey, 5))


def analyse(
    images: Sequence[tuple[str, Image.Image | str]],
    progress: Callable[[int, int], None] | None = None,
) -> Analysis:
    """Find and group the pictures of the given photos (id, image or error text).

    ``progress(done, total)`` is called after every photo; it may come from any thread.
    """
    sightings: list[Sighting] = []
    frames: list[FrameReport] = []
    for done, (photo_id, image) in enumerate(images, start=1):
        if isinstance(image, str):
            frames.append(FrameReport(photo_id, 0, 0.0, 0.0, image))
        else:
            rgb = to_work(image)
            decoded = decoded_mask(rgb)
            boxes = find_regions(rgb)
            for x, y, w, h in boxes:
                crop = np.ascontiguousarray(rgb[y : y + h, x : x + w])
                sightings.append(
                    Sighting(
                        photo_id,
                        (x, y, w, h),
                        (rgb.shape[1], rgb.shape[0]),
                        _contrast(crop),
                        crop.tobytes(),
                        (w, h),
                    )
                )
            seen = rgb[decoded]
            frames.append(
                FrameReport(
                    photo_id,
                    len(boxes),
                    float(decoded[:, 0].mean()),
                    float(seen.mean()) if seen.size else 0.0,
                )
            )
        if progress is not None:
            progress(done, len(images))
    descs = [descriptor(crop_array(s)) for s in sightings]
    n = len(descs)
    matrix = np.eye(n, dtype=np.float32)
    for i in range(n):
        for j in range(i + 1, n):
            matrix[i, j] = matrix[j, i] = similarity(descs[i], descs[j])
    # Counted objects first, each kind in the order of its first sighting.
    groups = sorted(group(matrix), key=lambda g: (not any(sightings[i].bright for i in g), g[0]))
    objects = tuple(
        SceneObject(number, tuple(sightings[i] for i in members))
        for number, members in enumerate(groups, start=1)
    )
    return Analysis(objects, tuple(frames))


def crop_array(s: Sighting) -> Array:
    w, h = s.crop_size
    return np.frombuffer(s.crop, dtype=np.uint8).reshape(h, w, 3)


# --- export -------------------------------------------------------------------------------

SIGHTING_COLUMNS = ("object", "counted", "photo", "time", "time_source", "x", "y", "box")


def csv_columns(timeline: Timeline) -> list[str]:
    return [
        *SIGHTING_COLUMNS,
        *(f"{t}_{c}" for t in timeline.types for c in ("time", "dt_s", "data")),
    ]


def csv_rows(
    analysis: Analysis, timeline: Timeline, photos: Mapping[str, Photo]
) -> list[list[str]]:
    """One row per sighting, objects in their numbering, with the nearest record of every type."""
    rows: list[list[str]] = []
    for obj in analysis.objects:
        for s in obj.sightings:
            photo = photos.get(s.photo_id)
            when = timeline.photo_time(photo) if photo is not None else None
            cx, cy = s.center
            row = [
                str(obj.number),
                "1" if obj.confident else "0",
                s.photo_id,
                when.time.isoformat() if when else "",
                when.source if when else "",
                f"{cx:.3f}",
                f"{cy:.3f}",
                " ".join(map(str, s.box)),
            ]
            nearest = {n.record.type: n for n in timeline.nearest(when.time)} if when else {}
            for kind in timeline.types:
                n = nearest.get(kind)
                if n is None:
                    row += ["", "", ""]
                else:
                    data = json.dumps(n.record.data, default=dict, ensure_ascii=False)
                    row += [n.record.time.isoformat(), f"{n.offset_s:.0f}", data]
            rows.append(row)
    return rows


def export_csv(
    analysis: Analysis, timeline: Timeline, photos: Mapping[str, Photo], path: Path
) -> None:
    """Write the sightings. UTF-8 with BOM for Excel. Raises ``OSError``; the caller reports it."""
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(csv_columns(timeline))
        writer.writerows(csv_rows(analysis, timeline, photos))
