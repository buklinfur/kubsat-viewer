"""Command-line entry point.

Invariants: returns codes only from ``exit_codes``; argument errors never raise out of
``main``. No GUI yet: the command validates its arguments and logs what it would open.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from kubsat_viewer import __version__, exit_codes
from kubsat_viewer.logging_setup import setup_logging

log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kubsat-viewer",
        description="Viewer for CubeSat stand data: photos with telemetry.",
    )
    parser.add_argument("path", nargs="?", type=Path, help="session folder to open")
    parser.add_argument("--source", default="folder", help="source type (default: folder)")
    parser.add_argument("-v", "--verbose", action="store_true", help="log to the console too")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse exits with 0 for --help/--version and 2 for usage errors.
        return exit_codes.SUCCESS if exc.code in (0, None) else exit_codes.ERR_INVALID_INPUT

    log_path = setup_logging(verbose=args.verbose)
    log.info("kubsat-viewer %s started, log file: %s", __version__, log_path)

    path: Path | None = args.path
    if path is not None and not path.is_dir():
        log.error("Not a folder: %s", path)
        return exit_codes.ERR_INVALID_INPUT
    log.info("Source %r, path %s", args.source, path)
    return exit_codes.SUCCESS
