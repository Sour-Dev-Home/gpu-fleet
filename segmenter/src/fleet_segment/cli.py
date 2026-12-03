"""fleet-segment calibrate | run | shots. Prints counts and
seconds only, never words from the game."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from .cutting import ShotTools, cut_chapter, cut_clip
from .edges import detect, duration, fps
from .pipeline import Job, Tools, calibrate, run, sha256_file
from .table import SegmentError, chapter_prefix, write_atomic
from .transcribe import whisper


def _producer() -> str:
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=True,
        )
        return f"segmenter@{p.stdout.strip()}"
    except (OSError, subprocess.CalledProcessError):
        return "segmenter@unknown"


def _shots(a: argparse.Namespace) -> int:
    t0 = time.monotonic()
    try:
        chapter_prefix(a.chapter)
        report = cut_chapter(
            a.data, a.chapter, a.scene, ShotTools(detect, fps, cut_clip, sha256_file)
        )
    except SegmentError as e:
        print(f"fleet-segment: {e}", file=sys.stderr)
        return 2
    report["runtime_s"] = round(time.monotonic() - t0, 1)
    sys.stdout.write(json.dumps(report, indent=1) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fleet-segment")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("calibrate", "run"):
        p = sub.add_parser(name)
        p.add_argument("--data", type=Path, required=True)
        p.add_argument("--chapter", required=True)
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--table", type=Path, required=True)
        p.add_argument("--from", dest="start_at", type=float, default=0.0)
        p.add_argument("--max-hours", type=float, default=6.0)
        p.add_argument("--model", default="small")
        if name == "run":
            p.add_argument("--plot", action="store_true")
    p = sub.add_parser("shots", help="cut confirmed scenes into shot clips and write manifest.tsv")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--chapter", required=True)
    p.add_argument("--scene", action="append", default=[], help="only this scene (repeatable)")
    a = ap.parse_args(argv)
    if a.cmd == "shots":
        return _shots(a)
    try:
        chapter_prefix(a.chapter)
        if not a.max_hours > 0:
            raise SegmentError("--max-hours must be above 0")
        if not a.start_at >= 0:
            raise SegmentError("--from must be 0 or more")
    except SegmentError as e:
        print(f"fleet-segment: {e}", file=sys.stderr)
        return 2
    job = Job(a.data, a.chapter, a.source, a.table, a.start_at, a.max_hours, a.model)
    tools = Tools(whisper(a.model), detect, duration, sha256_file, _producer())
    t0 = time.monotonic()
    try:
        report = calibrate(job, tools) if a.cmd == "calibrate" else run(job, tools, plot=a.plot)
    except SegmentError as e:
        print(f"fleet-segment: {e}", file=sys.stderr)
        return 2
    report["runtime_s"] = round(time.monotonic() - t0, 1)
    text = json.dumps(report, indent=1) + "\n"
    if a.cmd == "run":
        # fleet-review's chapter view reads the same dict (ADR 0051): counts, ids and frames, no game text
        write_atomic(a.data / a.chapter / "report.json", text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
