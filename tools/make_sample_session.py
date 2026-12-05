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
- 1:  the same frame also as ``img_0001.bin`` (one photo in two formats, D-024);
- photos with index >= count // 2 go into the ``photos/`` subfolder;
- ``telemetry.jsonl`` with TMI_8 every 3 s and TMI_11 every 10 s around the photos (shaped
  like the stand's records) and a ``PHOTO`` record for every even photo; odd photos get
  their time from their JSON, photos 3 and 5 (no usable JSON) only from the file time,
  which is set to a minute after the shot, as the end of the reception would be.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import math
import os
import random
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from kubsat_viewer import exit_codes
from vc0706.testing import make_stream

log = logging.getLogger("make_sample_session")

START = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone(timedelta(hours=7)))
SIZE = (640, 480)

NO_JSON, BROKEN_JSON, TRUNCATED, UNKNOWN_FIELDS, BAD_TYPES, UPPER_EXT = 3, 5, 7, 9, 10, 11
VC0706_FULL, VC0706_CUT = 12, 13
TWIN = 1  # also written as .bin
RECEPTION = timedelta(seconds=60)  # from the shot to the end of the frame's transfer
TELEMETRY_FILE = "telemetry.jsonl"
EPOCH_1900 = datetime(1900, 1, 1, tzinfo=timezone.utc)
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


def render_jpeg(index: int, taken_at: datetime, rng: random.Random) -> bytes:
    """A recognisable frame: grid, a fuzzy 'object', caption with index and time."""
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
    draw.text((16, SIZE[1] - 58), f"#{index:02d}", fill=(255, 255, 255), font=_font(26))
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


def tmi_line(time: datetime, kind: str, data: dict[str, object]) -> str:
    """A telemetry log line as the ground station writes it (seconds since 1900, UTC)."""
    stamp = round((time - EPOCH_1900).total_seconds())
    return json.dumps({"timestamp": stamp, "type": kind, "data": data}, separators=(",", ":"))


def tmi_8(t: float) -> dict[str, object]:
    """Sun sensors and gyros (ДСГ) at ``t`` seconds of a slow tumble; raw integers like the
    stand: only one sensor sees the Sun (-0.002 means "no Sun"), ``mag`` is always zero."""
    angle = t / 600
    sun = [round(math.cos(angle) * 0.3, 3), round(math.sin(angle) * 0.3, 3), 0.954]
    rate = [round(15 * math.sin(t / 97)), round(-12 + 3 * math.cos(t / 61)), 14]
    dark = [-0.002, -0.002, -0.002]
    return {
        "sun_vector": sun,
        "dsg_sun_vector": [dark, dark, dark, dark, dark, sun],
        "gyro": rate,
        "dsg_gyro": [[0, 0, 0], [r + 10 for r in rate], [0, 0, 0], rate, [0, 0, 0], rate],
        "mag": [0, 0, 0],
        "dsg_mag": [[0, 0, 0], [977, 556, 4265], [0, 0, 0], [840, 1647, 2310], [0, 0, 0], sun],
        "crc16": round(t * 7919) % 65536,
    }


def tmi_11(t: float) -> dict[str, object]:
    """Reaction wheels (БДМ): wheel 1 spins up and down, the others are off."""
    speed = round(300 * math.sin(t / 300), 1)
    power = [{"supply_voltage": 0, "current": 0, "motor_voltage": 0} for _ in range(4)]
    power[0] = {"supply_voltage": 12000, "current": 80 + abs(round(speed / 5)), "motor_voltage": 0}
    return {
        "bdm_stream_status": 1,
        "bdm_id": [1, 0, 0, 0],
        "bdm_rs485_status": [0, 0, 0, 0],
        "bdm_comm_error_count": [0, 0, 0, 0],
        "poll_period": 10,
        "bdm_ang_rate": [speed, 0.0, 0.0, 0.0],
        "bdm_power": power,
        "bdm_accel": [[0, 0, 0]] * 4,
        "bdm_board_temp": [24 + round(t / 300) % 5, 0, 0, 0],
        "crc16": round(t * 104729) % 65536,
    }


def telemetry_lines(start: datetime, end: datetime) -> list[str]:
    """TMI_8 every 3 s and TMI_11 every 10 s from ``start`` to ``end``; deterministic."""
    lines = []
    for second in range(0, int((end - start).total_seconds()) + 1):
        time = start + timedelta(seconds=second)
        if second % 3 == 0:
            lines.append(tmi_line(time, "TMI_8", tmi_8(second)))
        if second % 10 == 0:
            lines.append(tmi_line(time, "TMI_11", tmi_11(second)))
    return lines


def _received(path: Path, taken_at: datetime) -> None:
    """File time as at the stand: the end of the reception, a minute after the shot."""
    stamp = (taken_at + RECEPTION).timestamp()
    os.utime(path, (stamp, stamp))


def make_session(root: Path, count: int = MIN_COUNT) -> list[Path]:
    """Create the session under ``root`` and return the JPEG paths in index order."""
    rng = random.Random(20261204)
    photos_dir = root / "photos"
    root.mkdir(parents=True, exist_ok=True)
    photos_dir.mkdir(exist_ok=True)
    jpegs: list[Path] = []
    for i in range(count):
        taken_at = START + timedelta(seconds=90 * i)
        directory = photos_dir if i >= count // 2 else root
        ext = {UPPER_EXT: ".JPEG", VC0706_FULL: ".vc0706", VC0706_CUT: ".vc0706"}.get(i, ".jpg")
        jpeg_path = directory / f"img_{i:04d}{ext}"
        data = render_jpeg(i, taken_at, rng)

        meta: dict[str, object] = {
            "contract": 1,
            "taken_at": taken_at.isoformat(),
            "transfer": {"bytes_expected": len(data), "bytes_received": len(data)},
        }
        if i == TRUNCATED:
            data = data[: len(data) // 2]
            meta["transfer"] = {"bytes_expected": len(data) * 2, "bytes_received": len(data)}
        if i == UNKNOWN_FIELDS:
            meta["radio"] = {"rssi": -97, "snr": 7.5}
        if i == BAD_TYPES:
            meta["contract"] = "one"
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
        if i == TWIN:
            jpeg_path.with_suffix(".bin").write_bytes(data)
            _received(jpeg_path.with_suffix(".bin"), taken_at)
        _received(jpeg_path, taken_at)
        json_path = jpeg_path.with_suffix(".json")
        if i == BROKEN_JSON:
            json_path.write_text('{"contract": 1, "taken_at": "2026-', encoding="utf-8")
        elif i != NO_JSON:
            json_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        jpegs.append(jpeg_path)
    end = START + timedelta(seconds=90 * (count - 1))
    lines = telemetry_lines(START - timedelta(minutes=5), end + timedelta(minutes=5))
    lines += [
        tmi_line(START + timedelta(seconds=90 * i), "PHOTO", {"name": p.name})
        for i, p in enumerate(jpegs)
        if i % 2 == 0
    ]
    (root / TELEMETRY_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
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
