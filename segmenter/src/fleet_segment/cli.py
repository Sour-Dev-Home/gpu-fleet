"""fleet-segment calibrate | run | shots. Prints counts and
seconds only, never words from the game."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from . import missed
from .cutting import ShotTools, cut_chapter, cut_clip
from .edges import detect, duration, fps
from .pipeline import Job, Tools, calibrate, run, sha256_file
from .table import SegmentError, chapter_prefix, load_chapter, write_atomic
from .transcribe import cache_key, whisper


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


def _missed(a: argparse.Namespace) -> int:
    """ADR 0153: search the cached transcript only; it never transcribes."""
    try:
        chapter_prefix(a.chapter)
        folder = a.data / a.chapter
        try:
            placed = json.loads((folder / "borders.json").read_text(encoding="utf-8"))
            video, sha = a.data / str(placed["source"]), str(placed["source_sha256"])
        except (OSError, ValueError, KeyError, TypeError):
            raise SegmentError(
                f"cannot read {a.chapter}/borders.json: run fleet-segment run first"
            ) from None
        scenes = load_chapter(a.table, a.chapter)
        segments = missed.cached(a.data / "transcript", cache_key(sha, a.model))
        doc = missed.document(
            a.chapter,
            sha,
            scenes,
            segments,
            lambda lo, hi: detect(video, lo, hi),
            placed.get("scenes", []),
        )
        if not a.dry_run:
            missed.save(folder, doc)
    except SegmentError as e:
        print(f"fleet-segment: {e}", file=sys.stderr)
        return 2
    sys.stdout.write(_said(folder, doc) + "\n")
    return 0


def _said(folder: Path, doc: dict) -> str:
    """The sightings as ids, orders, times and scores, each with where its event is listed now and which scenes
    cover it, by borders.confirmed.json (the borders as last exported), else borders.json."""
    scenes: list[dict] = []
    for name in ("borders.confirmed.json", "borders.json"):
        try:
            got = json.loads((folder / name).read_text(encoding="utf-8"))["scenes"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        have = {s["scene"] for s in scenes}
        scenes += [s for s in got if s["scene"] not in have]
    rows = []
    for x in doc["sightings"]:
        listed = next((s for s in scenes if s.get("event") == x["event"]), None)
        rows.append(
            {
                "event": x["event"],
                "of": x["of"],
                "start": x["start"],
                "end": x["end"],
                "listed": listed and {k: listed[k] for k in ("scene", "start", "end")},
                "covered_by": [
                    s["scene"] for s in scenes if s["start"] < x["end"] and s["end"] > x["start"]
                ],
                "lines": [[y["order"], y["t"], y["score"]] for y in x["lines"]],
            }
        )
    return json.dumps({"chapter": doc["chapter"], "sightings": rows}, indent=1)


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
    p = sub.add_parser(
        "missed", help="scenes heard outside their place, from the cached transcript"
    )
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--chapter", required=True)
    p.add_argument("--table", type=Path, required=True)
    p.add_argument("--model", default="small")
    p.add_argument("--dry-run", action="store_true", help="print only; write no missed.json")
    a = ap.parse_args(argv)
    if a.cmd == "shots":
        return _shots(a)
    if a.cmd == "missed":
        return _missed(a)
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
