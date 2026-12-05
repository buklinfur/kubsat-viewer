"""Simulate the radio downlink: write photos into a session folder at LoRa speed.

Usage:
    python tools/simulate_downlink.py SRC OUT_DIR [--rate 60] [--chunk 64] [--loss 0.05]
        [--format offsets|raw] [--count N] [--interval 5] [--seed 0] [--speedup 1]
        [--retry-after 8]

SRC is a JPEG file or a folder of them (taken in name order, round and round). For every
photo the simulator acts like the receiving program of RADIO_CONTRACT.md: it writes
``NNNN.json`` (contract 2: ``bytes_expected``, ``started_at``) and appends a TMI_8, a
TMI_11 and a ``PHOTO`` record to ``telemetry.jsonl`` (shaped as in the demo generator),
then appends the chunks to ``NNNN.vc0706`` at ``--rate`` bytes per second.
Each request is lost with probability ``--loss``; OFFSETS re-requests a lost chunk after
``--retry-after`` further requests (0: after the whole frame), RAW leaves the hole. Finally
the JSON gets ``finished_at`` and the request counters.

Re-requesting soon rather than at the end matters for the demo: the viewer can only show a
frame up to its first hole, so with all retries at the end the picture would stop growing
at the first lost chunk.
Rehearse the demo with the viewer on the same folder (README, "Репетиция без стенда").

Invariants:
- The JSON is always replaced atomically (``.tmp`` + ``os.replace``, retried while Windows
  reports the file busy); the chunk file is only appended to and flushed after each chunk.
- Formats are written by ``vc0706.testing``; nothing here encodes them again.
- Times in the JSON are simulated: real time multiplied by ``--speedup``, so the speed the
  viewer computes matches ``--rate`` at any speedup. A lost request costs air time too.
- Names continue after the largest ``NNNN`` already in OUT_DIR; nothing is overwritten.
- Ctrl+C finishes the current photo's JSON (``finished_at`` = now, counters so far) and
  exits with ``exit_codes.INTERRUPTED``.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

if __package__ in (None, ""):
    # Run as "python tools/simulate_downlink.py": only tools/ is on sys.path, but the shared
    # telemetry generator lives in the "tools" package next to the installed kubsat_viewer.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kubsat_viewer import exit_codes  # noqa: E402
from tools.make_sample_session import TELEMETRY_FILE, tmi_8, tmi_11, tmi_line  # noqa: E402
from vc0706 import MAGIC  # noqa: E402
from vc0706.testing import Exchange, offsets_record, plan_exchanges, raw_exchange  # noqa: E402

log = logging.getLogger("simulate_downlink")

JPEG_SIGNATURE = b"\xff\xd8\xff"
JPEG_EOI = b"\xff\xd9"
REPLACE_ATTEMPTS = 20
REPLACE_PAUSE = 0.05  # seconds; real time, the viewer may hold the old JSON open

Sleep = Callable[[float], None]


@dataclass(frozen=True)
class Options:
    rate: float = 60.0
    chunk: int = 64
    loss: float = 0.05
    fmt: str = "offsets"
    count: int | None = None  # None: every source once; 0: until Ctrl+C
    interval: float = 5.0
    seed: int = 0
    speedup: float = 1.0
    retry_after: int = 8  # re-request a lost chunk after this many requests; 0: at the end
    max_attempts: int = 20  # per chunk; at 30 % loss a chunk is lost 20 times in 1e-10 cases


class Clock:
    """Simulated time: advances only by what the simulator sleeps, ``speedup`` times faster."""

    def __init__(self, speedup: float, sleep: Sleep, start: datetime | None = None) -> None:
        self.speedup = speedup
        self._sleep = sleep
        self._start = start or datetime.now().astimezone()
        self._elapsed = 0.0

    def now(self) -> datetime:
        return self._start + timedelta(seconds=self._elapsed)

    def wait(self, seconds: float) -> None:
        self._sleep(seconds / self.speedup)
        self._elapsed += seconds


def find_sources(src: Path) -> list[Path]:
    """Whole JPEG files of SRC (a file or a folder), judged by content, in name order.

    A truncated JPEG (no FFD9 at the end; the demo session has one on purpose) is skipped:
    the rehearsal must end with complete frames when nothing is lost on the link.
    """
    files = [src] if src.is_file() else sorted(p for p in src.iterdir() if p.is_file())
    out = []
    for path in files:
        data = path.read_bytes()
        if not data.startswith(JPEG_SIGNATURE):
            continue
        if data.rstrip(b"\x00").endswith(JPEG_EOI):
            out.append(path)
        else:
            log.warning("%s is a truncated JPEG, skipped", path.name)
    return out


def next_index(out_dir: Path) -> int:
    numbers = [int(p.stem) for p in out_dir.iterdir() if p.stem.isdigit()]
    return max(numbers, default=0) + 1


def write_json(path: Path, data: dict[str, object], sleep: Sleep = time.sleep) -> None:
    """Replace ``path`` atomically, as RADIO_CONTRACT.md asks the receiving program to."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for _ in range(REPLACE_ATTEMPTS - 1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: the viewer is reading the old file right now
            sleep(REPLACE_PAUSE)
    os.replace(tmp, path)


def append_telemetry(out_dir: Path, time: datetime, photo_name: str) -> None:
    """The ground station's log at the moment of the shot: telemetry and the photo link."""
    t = time.timestamp()
    lines = [
        tmi_line(time, "TMI_8", tmi_8(t)),
        tmi_line(time, "TMI_11", tmi_11(t)),
        tmi_line(time, "PHOTO", {"name": photo_name}),
    ]
    with (out_dir / TELEMETRY_FILE).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _encode(fmt: str, exchange: Exchange) -> bytes:
    if fmt == "offsets":
        return offsets_record(exchange.offset, exchange.data)
    return raw_exchange(exchange.offset, exchange.data)


def send_photo(
    jpeg: bytes, index: int, out_dir: Path, options: Options, clock: Clock, sleep: Sleep
) -> None:
    """Write one photo the way the receiving program would, pacing it with ``clock``."""
    name = f"{index:04d}"
    meta: dict[str, object] = {
        "contract": 2,
        "taken_at": clock.now().isoformat(),
        "transfer": {"bytes_expected": len(jpeg), "started_at": clock.now().isoformat()},
    }
    json_path = out_dir / f"{name}.json"
    write_json(json_path, meta, sleep)
    append_telemetry(out_dir, clock.now(), f"{name}.vc0706")
    plan = plan_exchanges(
        jpeg,
        chunk=options.chunk,
        loss=options.loss,
        seed=options.seed * 100_003 + index,
        retry=options.fmt == "offsets",
        max_attempts=options.max_attempts,
        retry_after=options.retry_after or None,
    )
    sent = retried = 0
    try:
        with (out_dir / f"{name}.vc0706").open("ab") as fh:
            if options.fmt == "offsets":
                fh.write(MAGIC)
                fh.flush()
            for exchange in plan:
                clock.wait(len(exchange.data) / options.rate)  # air time, or the timeout
                sent += 1
                retried += exchange.retry
                if not exchange.lost:
                    fh.write(_encode(options.fmt, exchange))
                    fh.flush()
    finally:
        # Also on Ctrl+C: without finished_at the viewer would show "receiving" forever.
        transfer = meta["transfer"]
        assert isinstance(transfer, dict)
        transfer.update(
            finished_at=clock.now().isoformat(), chunks_sent=sent, chunks_retried=retried
        )
        write_json(json_path, meta, sleep)
    holes = {e.offset for e in plan if e.lost} - {e.offset for e in plan if not e.lost}
    log.info(
        "%s: %d bytes, %d requests (%d repeats), %d chunks missing, %.0f s of air time",
        name,
        len(jpeg),
        sent,
        retried,
        len(holes),
        sum(len(e.data) for e in plan) / options.rate,
    )


def simulate(
    sources: list[Path], out_dir: Path, options: Options, sleep: Sleep = time.sleep
) -> int:
    """Send photos until ``options.count`` is reached; returns how many were sent."""
    out_dir.mkdir(parents=True, exist_ok=True)
    clock = Clock(options.speedup, sleep)
    total = len(sources) if options.count is None else options.count
    index = next_index(out_dir)
    done = 0
    while total == 0 or done < total:
        if done:
            clock.wait(options.interval)
        source = sources[done % len(sources)]
        log.info("%04d <- %s", index, source.name)
        send_photo(source.read_bytes(), index, out_dir, options, clock, sleep)
        index += 1
        done += 1
    return done


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write photos into a session folder as if they arrived over LoRa."
    )
    parser.add_argument("src", type=Path, help="a JPEG file or a folder of JPEG files")
    parser.add_argument("out_dir", type=Path, help="session folder to write into")
    parser.add_argument("--rate", type=float, default=60.0, help="link speed, bytes/s (60)")
    parser.add_argument("--chunk", type=int, default=64, help="READ_FBUF chunk, bytes (64)")
    parser.add_argument("--loss", type=float, default=0.05, help="share of lost requests")
    parser.add_argument("--format", dest="fmt", choices=["offsets", "raw"], default="offsets")
    parser.add_argument(
        "--count", type=int, help="photos to send (default: each SRC once; 0: until Ctrl+C)"
    )
    parser.add_argument("--interval", type=float, default=5.0, help="pause between photos, s")
    parser.add_argument(
        "--retry-after",
        type=int,
        default=8,
        help="offsets: re-request a lost chunk after N more requests; 0: after the frame (8)",
    )
    parser.add_argument("--seed", type=int, default=0, help="seed of the losses")
    parser.add_argument("--speedup", type=float, default=1.0, help="run time K times faster")
    return parser


def _check(options: Options) -> str | None:
    if options.rate <= 0 or options.speedup <= 0:
        return "--rate and --speedup must be positive"
    if options.chunk <= 0 or options.chunk % 4 or options.chunk > 0xFFFF:
        return "--chunk must be a positive multiple of 4 up to 65532"
    if not 0.0 <= options.loss < 1.0:
        return "--loss must be within 0..1 (1 excluded)"
    if (options.count is not None and options.count < 0) or options.interval < 0:
        return "--count and --interval must not be negative"
    if options.retry_after < 0:
        return "--retry-after must not be negative"
    return None


def main(argv: Sequence[str] | None = None, sleep: Sleep = time.sleep) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exit_codes.SUCCESS if exc.code in (0, None) else exit_codes.ERR_INVALID_INPUT
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    options = Options(
        rate=args.rate,
        chunk=args.chunk,
        loss=args.loss,
        fmt=args.fmt,
        count=args.count,
        interval=args.interval,
        seed=args.seed,
        speedup=args.speedup,
        retry_after=args.retry_after,
    )
    problem = _check(options)
    if problem:
        log.error("%s", problem)
        return exit_codes.ERR_INVALID_INPUT
    try:
        sources = find_sources(args.src)
    except OSError as exc:
        log.error("cannot read %s: %s", args.src, exc.strerror or exc)
        return exit_codes.ERR_INVALID_INPUT
    if not sources:
        log.error("no JPEG files in %s", args.src)
        return exit_codes.ERR_INVALID_INPUT
    log.info(
        "%d source photo(s) -> %s at %g B/s, loss %g, %s format",
        len(sources),
        args.out_dir,
        options.rate,
        options.loss,
        options.fmt,
    )
    try:
        sent = simulate(sources, args.out_dir, options, sleep)
    except KeyboardInterrupt:
        log.info("Interrupted; the current photo is marked as finished")
        return exit_codes.INTERRUPTED
    except OSError as exc:
        log.error("cannot write into %s: %s", args.out_dir, exc.strerror or exc)
        return exit_codes.ERR_RUNTIME
    log.info("Done: %d photo(s)", sent)
    return exit_codes.SUCCESS


if __name__ == "__main__":
    sys.exit(main())
