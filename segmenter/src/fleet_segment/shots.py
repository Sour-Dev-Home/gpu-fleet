"""The shot contract (ADR 0052): spans between cuts, 30 s pieces, and the scene's manifest.tsv.

Shot numbers start at 1 within a scene, in time order; the manifest, the broker's `shot` field and the
result files all use them. A shot over 30 s is cut in pieces of at most 30 s that overlap by 1 s (as
scripts/cut-clip.ps1 does, ADR 0039); every piece keeps its shot's number and adds `piece` from 1.
The rows tile the window they were cut from, so the manifest records that window without a column.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

from .table import SegmentError

MAX_PIECE = 30.0  # seconds
OVERLAP = 1.0  # seconds shared by neighbouring pieces of one shot
COLUMNS = ("shot", "piece", "start", "length", "file", "sha256")
ROUNDING = 0.001  # times are kept to the millisecond
_FLOAT = 1e-9  # binary float error in sums of millisecond times
_HEX = re.compile(r"[0-9a-f]{64}")
_NUMBER = re.compile(r"[0-9]{1,4}")  # the broker takes shots up to 9999


@dataclass(frozen=True)
class Row:
    shot: int  # from 1, per scene
    piece: int  # from 1, per shot
    start: float  # seconds in the source video
    length: float  # seconds
    file: str = ""  # relative to the scene folder: shots/<sha256>.mp4
    sha256: str = ""


def spans(start: float, end: float, cuts: Iterable[float], fps: float) -> list[tuple[float, float]]:
    """(start, end) of each shot: the window split at every cut strictly inside it. A span shorter than
    one frame joins the shot before it; the first span, having none before it, joins the next."""
    if not fps > 0:
        raise SegmentError("the video's frame rate must be above 0")
    # a span of exactly one frame, its ends rounded to the ms, is still a shot
    short = 1.0 / fps - ROUNDING
    if end - start < short:
        raise SegmentError(f"the window {start:.3f}-{end:.3f} s is shorter than one frame")
    bounds = [start]
    for c in sorted(set(cuts)):
        if not start < c < end:
            continue
        if c - bounds[-1] >= short:
            bounds.append(c)
        elif len(bounds) > 1:
            bounds[-1] = c  # the short span joins the shot before
    if len(bounds) > 1 and end - bounds[-1] < short:
        bounds.pop()  # the last span joins the shot before
    bounds.append(end)
    return [(round(a, 3), round(b, 3)) for a, b in pairwise(bounds)]


def pieces(start: float, end: float) -> list[tuple[float, float]]:
    """(start, length) of each piece of the shot: at most MAX_PIECE seconds, neighbours sharing OVERLAP."""
    total = end - start
    out: list[tuple[float, float]] = []
    offset = 0.0
    while True:
        length = min(MAX_PIECE, total - offset)
        out.append((round(start + offset, 3), round(length, 3)))
        if offset + length >= total - ROUNDING / 2:
            return out
        offset += MAX_PIECE - OVERLAP


def plan_rows(shot_spans: list[tuple[float, float]]) -> list[Row]:
    """The rows to cut, before their clips exist (file and sha256 empty)."""
    return [
        Row(shot, piece, s, length)
        for shot, (a, b) in enumerate(shot_spans, 1)
        for piece, (s, length) in enumerate(pieces(a, b), 1)
    ]


def format_manifest(rows: list[Row]) -> str:
    lines = ["\t".join(COLUMNS)]
    lines += [
        f"{r.shot:03d}\t{r.piece}\t{r.start:.3f}\t{r.length:.3f}\t{r.file}\t{r.sha256}"
        for r in rows
    ]
    return "\n".join(lines) + "\n"


def parse_manifest(text: str, name: str = "manifest.tsv") -> list[Row]:
    """The rows of a manifest this tool wrote; SegmentError for anything else (such as a hand-cut one)."""
    reader = csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = next(reader, None)
    if header is None or tuple(header) != COLUMNS:
        raise SegmentError(f"{name} does not start with the header {' '.join(COLUMNS)}")
    rows: list[Row] = []
    lines: list[int] = []
    for n, fields in enumerate(reader, 2):
        if not fields:
            continue
        if len(fields) != len(COLUMNS):
            raise SegmentError(f"{name} line {n} has {len(fields)} fields, not {len(COLUMNS)}")
        shot, piece, start, length, file, sha = fields
        try:
            row = Row(int(shot), int(piece), float(start), float(length), file, sha)
        except ValueError:
            raise SegmentError(f"{name} line {n} has a field that is not a number") from None
        if not (
            _NUMBER.fullmatch(shot)
            and _NUMBER.fullmatch(piece)
            and row.shot >= 1
            and row.piece >= 1
            and math.isfinite(row.start)
            and row.length > 0
            and math.isfinite(row.length)
            and _HEX.fullmatch(sha)
            and file == f"shots/{sha}.mp4"
        ):
            raise SegmentError(
                f"{name} line {n} is not a shot row (numbers from 1, a length above 0, shots/<sha256>.mp4)"
            )
        rows.append(row)
        lines.append(n)
    if not rows:
        raise SegmentError(f"{name} has no rows")
    _check_tiling(rows, lines, name)
    return rows


def _check_tiling(rows: list[Row], lines: list[int], name: str) -> None:
    """The rows are what plan_rows wrote: shots and pieces counting up from 1 in order, starting at 0 s
    or later, each shot starting where the one before ends, and the pieces of a shot overlapping by
    OVERLAP; all within ROUNDING (times are written to the millisecond)."""
    seen: set[tuple[int, int]] = set()
    prev: Row | None = None
    for row, n in zip(rows, lines, strict=True):
        if (row.shot, row.piece) in seen:
            raise SegmentError(f"{name} line {n} repeats shot {row.shot} piece {row.piece}")
        seen.add((row.shot, row.piece))
        expected = [(1, 1)] if prev is None else [(prev.shot, prev.piece + 1), (prev.shot + 1, 1)]
        if (row.shot, row.piece) not in expected:
            raise SegmentError(
                f"{name} line {n} is out of order (shots and pieces count up from 1)"
            )
        if row.start < 0:
            raise SegmentError(f"{name} line {n} starts before 0 s")
        if prev is not None:
            end = prev.start + prev.length
            should = end - OVERLAP if row.shot == prev.shot else end
            if abs(row.start - should) > ROUNDING + _FLOAT:
                raise SegmentError(
                    f"{name} line {n} leaves a gap or an overlap with the row before "
                    f"(shots meet; pieces of a shot share {OVERLAP:g} s)"
                )
        prev = row


def window(rows: list[Row]) -> tuple[float, float]:
    """The window the rows were cut from: they tile it, first start to last end."""
    return min(r.start for r in rows), max(r.start + r.length for r in rows)


def same_window(rows: list[Row], start: float, end: float) -> bool:
    a, b = window(rows)
    # start is written as is; the end is a sum of two rounded numbers, so it may be 1 ms further off
    return abs(a - start) <= ROUNDING and abs(b - end) <= 2 * ROUNDING
