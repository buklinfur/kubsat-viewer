"""``vc0706-decode``: assemble a JPEG from a raw VC0706 recording, without the viewer.

Invariants: exit codes come only from ``vc0706.exit_codes``; the output file is written for
complete and partial frames alike and never over the input; ``--json`` prints exactly one
JSON object to stdout, diagnostics go to stderr through ``logging``.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from vc0706 import exit_codes
from vc0706.api import decode
from vc0706.assembler import DecodeResult

log = logging.getLogger("vc0706")


def _int(text: str) -> int:
    return int(text, 0)  # accepts 12, 0x0C, 0o14


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vc0706-decode",
        description="Assemble a JPEG from raw VC0706 UART bytes (READ_FBUF responses).",
    )
    parser.add_argument("input", type=Path, help="recorded stream, e.g. 0007.vc0706")
    parser.add_argument("-o", "--output", type=Path, help="JPEG to write (default: IN.jpg)")
    parser.add_argument("--json", action="store_true", help="print a JSON report to stdout")
    parser.add_argument("--serial", type=_int, help="accept only this camera serial number")
    parser.add_argument(
        "--expected-length", type=_int, help="frame length from GET_FBUF_LEN, for completeness"
    )
    return parser


def report(input_path: Path, output_path: Path, result: DecodeResult) -> dict[str, object]:
    return {
        "input": str(input_path),
        "output": str(output_path),
        "bytes": len(result.jpeg),
        "responses": result.responses,
        "completeness": result.completeness,
        "is_complete": result.is_complete,
        "has_eoi": result.has_eoi,
        "chunk_map": [list(r) for r in result.chunk_map],
        "gaps": list(result.gaps),
        "warnings": list(result.warnings),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exit_codes.COMPLETE if exc.code in (0, None) else exit_codes.ERR_INPUT
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    source: Path = args.input
    target: Path = args.output or source.with_suffix(".jpg")
    try:
        data = source.read_bytes()
    except OSError as exc:
        log.error("cannot read %s: %s", source, exc.strerror or exc)
        return exit_codes.ERR_INPUT
    if target.resolve() == source.resolve():
        log.error("output would overwrite the input %s; choose another name with -o", source)
        return exit_codes.ERR_INPUT

    result = decode(data, serial=args.serial, expected_length=args.expected_length)
    if result.responses == 0:
        log.error("no READ_FBUF responses found in %s", source)
        return exit_codes.ERR_INPUT
    try:
        target.write_bytes(result.jpeg)
    except OSError as exc:
        log.error("cannot write %s: %s", target, exc.strerror or exc)
        return exit_codes.ERR_INPUT

    for warning in result.warnings:
        log.warning("%s", warning)
    state = "complete" if result.is_complete else "PARTIAL"
    log.info(
        "%s: %d bytes from %d responses, %s", target, len(result.jpeg), result.responses, state
    )
    if args.json:
        sys.stdout.write(json.dumps(report(source, target, result), indent=2) + "\n")
    return exit_codes.COMPLETE if result.is_complete else exit_codes.PARTIAL
