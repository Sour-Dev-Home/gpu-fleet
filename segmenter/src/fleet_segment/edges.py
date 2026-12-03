"""Fades, black frames and hard cuts from ffmpeg, only in windows around predicted borders (spec: edges)."""

from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .table import SegmentError

_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_CUT = re.compile(r"lavfi\.scd\.time[=:]\s*([\d.]+)")
FILTERS = "blackdetect=d=0.03:pix_th=0.10,scdet=threshold=10,metadata=mode=print:key=lavfi.scd.time"


@dataclass(frozen=True)
class Edges:
    blacks: tuple[tuple[float, float], ...]  # (black_start, black_end)
    cuts: tuple[float, ...]


def parse(stderr: str, offset: float) -> Edges:
    blacks = tuple(
        (round(offset + float(a), 3), round(offset + float(b), 3))
        for a, b in _BLACK.findall(stderr)
    )
    cuts = tuple(sorted({round(offset + float(t), 3) for t in _CUT.findall(stderr)}))
    return Edges(blacks, cuts)


def detect(video: Path, lo: float, hi: float, run=subprocess.run) -> Edges:
    lo = max(0.0, lo)
    if hi <= lo:
        return Edges((), ())
    argv = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-ss",
        f"{lo:.3f}",
        "-t",
        f"{hi - lo:.3f}",
        "-i",
        str(video),
        "-an",
        "-vf",
        FILTERS,
        "-f",
        "null",
        "-",
    ]
    try:
        p = run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise SegmentError("ffmpeg is not on PATH") from e
    if p.returncode != 0:
        raise SegmentError(f"ffmpeg could not read {Path(video).name} at {lo:.1f}-{hi:.1f} s")
    return parse(p.stderr, lo)


def duration(video: Path, run=subprocess.run) -> float:
    argv = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=nw=1:nk=1",
        str(video),
    ]
    try:
        p = run(argv, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise SegmentError("ffprobe is not on PATH") from e
    try:
        return float(p.stdout.strip())
    except ValueError as e:
        raise SegmentError(f"ffprobe could not read the length of {Path(video).name}") from e


def fps(video: Path, run=subprocess.run) -> float:
    """The first video stream's average frame rate (frames per second)."""
    argv = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=avg_frame_rate",
        "-of",
        "default=nw=1:nk=1",
        str(video),
    ]
    try:
        p = run(argv, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise SegmentError("ffprobe is not on PATH") from e
    num, _, den = p.stdout.strip().partition("/")
    try:
        value = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        value = 0.0
    if not (math.isfinite(value) and value > 0):
        raise SegmentError("ffprobe could not read the frame rate of the video")
    return value
