"""Generate a demo session folder that exercises every rule of docs/DATA_CONTRACT.md.

Usage: python tools/make_sample_session.py samples/demo [--count 14]

Output is deterministic for a given count. The session contains (indices of photos):
- 3:  no JSON file;
- 5:  broken JSON;
- 7:  JPEG cut in half, ``transfer`` says half was received;
- 9:  unknown fields (``sensors.gyro``, ``radio.*``);
- 10: a field of the wrong type and a ``taken_at`` without a time zone;
- 11: upper-case ``.JPEG`` extension;
- 12: raw VC0706 camera stream (``.vc0706``), complete, with command echoes between
      responses and a little noise before the first one;
- 13: raw VC0706 stream cut at about 60 %, transfer still in progress (no ``finished_at``);
- 0, 1, 2, 4, 12, 13: contract version 2 with transfer timing and retry counters at
  different link speeds and loss rates (``V2_LINKS``); the rest stay version 1;
- photos with index >= count // 2 go into the ``photos/`` subfolder.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import math
import random
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from kubsat_viewer import exit_codes
from vc0706.testing import make_stream

log = logging.getLogger("make_sample_session")

TARGETS = ("nebula_1", "nebula_2", "nebula_3", "earth_limb")
START = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone(timedelta(hours=7)))
SIZE = (640, 480)

NO_JSON, BROKEN_JSON, TRUNCATED, UNKNOWN_FIELDS, BAD_TYPES, UPPER_EXT = 3, 5, 7, 9, 10, 11
VC0706_FULL, VC0706_CUT = 12, 13
MIN_COUNT = VC0706_CUT + 1
CHUNK = 64  # bytes per READ_FBUF request, as the radio team reads the frame
# index -> (link speed in bytes/s, share of chunks that had to be re-requested)
V2_LINKS = {0: (60, 0.05), 1: (45, 0.12), 2: (75, 0.0), 4: (30, 0.2), 12: (55, 0.08), 13: (60, 0.1)}
BOOT_NOISE = b"VC0703 1.00\r\nCtrl infr exist\r\n"  # what the camera prints on power-up


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1 has no sized default font
        return ImageFont.load_default()


def render_jpeg(index: int, target: str, taken_at: datetime, rng: random.Random) -> bytes:
    """A recognisable frame: grid, a fuzzy 'object', caption with index, target and time."""
    image = Image.new("RGB", SIZE, (8, 10, 24))
    draw = ImageDraw.Draw(image)
    for x in range(0, SIZE[0], 64):
        draw.line([(x, 0), (x, SIZE[1])], fill=(30, 40, 70))
    for y in range(0, SIZE[1], 64):
        draw.line([(0, y), (SIZE[0], y)], fill=(30, 40, 70))
    for _ in range(120):
        x, y = rng.randrange(SIZE[0]), rng.randrange(SIZE[1])
        draw.point((x, y), fill=(200, 200, 220))
    cx, cy = rng.randrange(160, 480), rng.randrange(120, 300)
    colour = (rng.randrange(120, 255), rng.randrange(60, 200), rng.randrange(120, 255))
    for r in range(70, 0, -7):
        k = 1 - r / 70
        fill = tuple(int(c * (0.25 + 0.75 * k)) for c in colour)
        draw.ellipse([cx - r, cy - r * 0.7, cx + r, cy + r * 0.7], fill=fill)
    draw.rectangle([0, SIZE[1] - 64, SIZE[0], SIZE[1]], fill=(0, 0, 0))
    draw.text((16, SIZE[1] - 58), f"#{index:02d}  {target}", fill=(255, 255, 255), font=_font(26))
    draw.text((16, SIZE[1] - 26), taken_at.isoformat(), fill=(180, 180, 180), font=_font(18))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def transfer_timing(
    taken_at: datetime, size: int, rate: float, loss: float, *, done: bool = True
) -> dict[str, object]:
    """Contract v2 ``transfer`` timing of a frame of ``size`` bytes sent at ``rate`` B/s."""
    chunks = -(-size // CHUNK)
    retried = round(chunks * loss)
    started = taken_at + timedelta(seconds=2)
    timing: dict[str, object] = {"started_at": started.isoformat()}
    if done:
        seconds = (size + retried * CHUNK) / rate  # re-requested chunks cost air time too
        timing["finished_at"] = (started + timedelta(seconds=round(seconds))).isoformat()
        timing["chunks_sent"] = chunks + retried
        timing["chunks_retried"] = retried
    return timing


def telemetry(index: int, count: int) -> dict[str, object]:
    """Plausible target, GLONASS position and sensors of photo ``index`` out of ``count``.

    Positions follow an orbit-like arc over Siberia; also used by tools/simulate_downlink.py.
    """
    t = index / max(count - 1, 1)
    return {
        "target": TARGETS[index % len(TARGETS)],
        "position": {
            "lat": round(48.0 + 12.0 * math.sin(math.pi * t), 4),
            "lon": round(70.0 + 30.0 * t, 4),
            "alt_m": 520000,
        },
        "sensors": {
            "sun_vector": [round(math.cos(t), 3), round(math.sin(t), 3), 0.4],
            "wheel_rpm": 1200 + 25 * index,
            "orientation_no": index % 4 + 1,
        },
    }


def make_session(root: Path, count: int = MIN_COUNT) -> list[Path]:
    """Create the session under ``root`` and return the JPEG paths in index order."""
    rng = random.Random(20261204)
    photos_dir = root / "photos"
    root.mkdir(parents=True, exist_ok=True)
    photos_dir.mkdir(exist_ok=True)
    jpegs: list[Path] = []
    for i in range(count):
        target = TARGETS[i % len(TARGETS)]
        taken_at = START + timedelta(seconds=90 * i)
        directory = photos_dir if i >= count // 2 else root
        ext = {UPPER_EXT: ".JPEG", VC0706_FULL: ".vc0706", VC0706_CUT: ".vc0706"}.get(i, ".jpg")
        jpeg_path = directory / f"img_{i:04d}{ext}"
        data = render_jpeg(i, target, taken_at, rng)

        meta: dict[str, object] = {
            "contract": 1,
            "taken_at": taken_at.isoformat(),
            **telemetry(i, count),
            "transfer": {"bytes_expected": len(data), "bytes_received": len(data)},
        }
        if i == TRUNCATED:
            data = data[: len(data) // 2]
            meta["transfer"] = {"bytes_expected": len(data) * 2, "bytes_received": len(data)}
        if i == UNKNOWN_FIELDS:
            sensors = meta["sensors"]
            assert isinstance(sensors, dict)
            sensors["gyro"] = [0.01, -0.02, 0.0]
            meta["radio"] = {"rssi": -97, "snr": 7.5}
        if i == BAD_TYPES:
            sensors = meta["sensors"]
            assert isinstance(sensors, dict)
            sensors["wheel_rpm"] = "fast"
            meta["taken_at"] = taken_at.replace(tzinfo=None).isoformat()

        if i in (VC0706_FULL, VC0706_CUT):
            # The radio team records raw UART bytes; transfer knows only the frame length.
            meta["transfer"] = {"bytes_expected": len(data)}
        if i in V2_LINKS:
            meta["contract"] = 2
            transfer = meta["transfer"]
            assert isinstance(transfer, dict)
            transfer.update(
                transfer_timing(taken_at, len(data), *V2_LINKS[i], done=i != VC0706_CUT)
            )
        if i in (VC0706_FULL, VC0706_CUT):
            data = BOOT_NOISE + make_stream(data, seed=i)
            if i == VC0706_CUT:
                data = data[: len(data) * 6 // 10]

        jpeg_path.write_bytes(data)
        json_path = jpeg_path.with_suffix(".json")
        if i == BROKEN_JSON:
            json_path.write_text('{"contract": 1, "target": "nebula_', encoding="utf-8")
        elif i != NO_JSON:
            json_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        jpegs.append(jpeg_path)
    return jpegs


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("folder", type=Path, help="where to create the session")
    parser.add_argument("--count", type=int, default=MIN_COUNT, help=f"photos (min {MIN_COUNT})")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    count = max(args.count, MIN_COUNT)
    jpegs = make_session(args.folder, count)
    log.info("Created %d photos in %s", len(jpegs), args.folder.resolve())
    return exit_codes.SUCCESS


if __name__ == "__main__":
    sys.exit(main())
