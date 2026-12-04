"""Split a raw VC0706 UART recording into READ_FBUF responses.

Wire format: a successful response is ``H data H`` with ``H = 76 <serial> 32 00 00``; an error
response is ``76 <serial> 32 <code != 0> 00`` without data. Data length is a non-zero multiple
of 4. Anything else between responses is skipped: echoes of commands (``56 <serial> <cmd>
<n> <n bytes>``) are expected, other bytes are noise.

How a header that occurs by chance inside JPEG data is told apart from a real closing header:
the stream is parsed as the split with the least noise (a shortest path over header
positions). A real closing header is followed by the next response, an echo or the end; a
false one inside data leaves the rest of the data to be skipped as noise, so it loses. A
closing candidate must also sit at a multiple of 4 after the data start and repeat the
opening serial. A response may be left open (stream cut) only if no closing header exists.

Invariants: ``parse`` never raises; items cover the stream in order without overlap.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass

SYNC = 0x76
CMD_READ_FBUF = 0x32
COMMAND_SYNC = 0x56
HEADER_LEN = 5
MAX_CLOSE_CANDIDATES = 8  # a real close is nearly always the first aligned header


@dataclass(frozen=True)
class Response:
    """A READ_FBUF response. ``status != 0`` is an error response without data."""

    offset: int  # stream offset of the opening header
    serial: int
    status: int
    data: bytes
    closed: bool  # False: the stream ends before the closing header


@dataclass(frozen=True)
class Skipped:
    offset: int
    length: int
    is_echo: bool  # only whole command echoes, i.e. expected traffic


@dataclass(frozen=True)
class CutHeader:
    """The stream ends inside a response header (fewer than 5 bytes of it arrived)."""

    offset: int


Item = Response | Skipped | CutHeader


def is_command_echo(segment: bytes, at_end: bool = False) -> bool:
    """True if ``segment`` is a sequence of VC0706 commands ``56 s cmd n <n bytes>``.

    With ``at_end`` the last command may be cut short (the recording stopped inside it).
    """
    i = 0
    while i < len(segment):
        if segment[i] != COMMAND_SYNC:
            return False
        if i + 4 > len(segment):
            return at_end
        i += 4 + segment[i + 3]
    return len(segment) > 0 and (i == len(segment) or at_end)


def _headers(buf: bytes, serial: int | None) -> list[int]:
    found: list[int] = []
    i = buf.find(SYNC)
    while i != -1 and i + HEADER_LEN <= len(buf):
        if (
            buf[i + 2] == CMD_READ_FBUF
            and buf[i + 4] == 0
            and (serial is None or buf[i + 1] == serial)
        ):
            found.append(i)
        i = buf.find(SYNC, i + 1)
    return found


def _cut_header(buf: bytes, serial: int | None) -> int | None:
    """Start of a header prefix that the stream ends in, if any."""
    for i in range(max(0, len(buf) - HEADER_LEN + 1), len(buf)):
        tail = buf[i:]
        if tail[0] != SYNC:
            continue
        if len(tail) > 1 and serial is not None and tail[1] != serial:
            continue
        if len(tail) > 2 and tail[2] != CMD_READ_FBUF:
            continue
        return i
    return None


# Lexicographic: noise bytes, open responses, -responses. Preferring more responses stops a
# parse from swallowing several responses (headers included) as one big data block.
_Cost = tuple[int, int, int]


@dataclass(frozen=True)
class _Edge:
    kind: str  # "skip", "data", "open", "error", "cut"
    to: int  # next node
    start: int = 0  # data slice for "data"/"open"
    end: int = 0


def _add(a: _Cost, b: _Cost) -> _Cost:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def parse(buf: bytes, serial: int | None = None) -> list[Item]:
    """Split ``buf`` into responses, skipped runs and a possible cut header, in stream order."""
    n = len(buf)
    heads = _headers(buf, serial)
    head_set = set(heads)
    cut = _cut_header(buf, serial)
    stops = sorted(heads + ([cut] if cut is not None else []))
    nodes = sorted({0, n, *heads, *(h + HEADER_LEN for h in heads), *stops})

    # best[i]: the cheapest parse of buf[i:] as (cost, first edge). Edges only go forward,
    # so walking the nodes backwards sees every target already solved.
    best: dict[int, tuple[_Cost, _Edge]] = {n: ((0, 0, 0), _Edge("end", n))}
    for i in reversed(nodes):
        if i >= n:
            continue
        options: list[tuple[_Cost, _Edge]] = []
        k = bisect.bisect_right(stops, i) if i in head_set else bisect.bisect_left(stops, i)
        j = stops[k] if k < len(stops) else n
        if j > i:
            noise = 0 if is_command_echo(buf[i:j], at_end=j == n) else j - i
            options.append((_add((noise, 0, 0), best[j][0]), _Edge("skip", j)))
        if i == cut:
            options.append(((0, 0, 0), _Edge("cut", n)))
        if i in head_set and buf[i + 3] != 0:
            options.append((best[i + HEADER_LEN][0], _Edge("error", i + HEADER_LEN)))
        elif i in head_set:
            start = i + HEADER_LEN
            candidates = 0
            for c in heads[bisect.bisect_left(heads, start + 4) :]:
                if (c - start) % 4 or buf[c + 1] != buf[i + 1] or buf[c + 3] != 0:
                    continue
                after = c + HEADER_LEN
                cost = _add((0, 0, -1), best[after][0])
                options.append((cost, _Edge("data", after, start, c)))
                candidates += 1
                if after == n or after in head_set or candidates >= MAX_CLOSE_CANDIDATES:
                    break
            if candidates == 0:
                aligned_cut = cut is not None and cut > start and (cut - start) % 4 == 0
                end = cut if aligned_cut and cut is not None else n
                options.append(((0, 1, -1), _Edge("open", n, start, end)))
        best[i] = min(options, key=lambda o: o[0])

    items: list[Item] = []
    i = 0
    while i < n:
        edge = best[i][1]
        if edge.kind == "skip":
            echo = is_command_echo(buf[i : edge.to], at_end=edge.to == n)
            items.append(Skipped(i, edge.to - i, echo))
        elif edge.kind == "cut":
            items.append(CutHeader(i))
        elif edge.kind == "error":
            items.append(Response(i, buf[i + 1], buf[i + 3], b"", True))
        else:
            data = buf[edge.start : edge.end]
            items.append(Response(i, buf[i + 1], 0, data, edge.kind == "data"))
        i = edge.to
    return items
