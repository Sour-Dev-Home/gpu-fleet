"""fleet-describe: write a prose description for every piece of one scene (ADR 0104).

Resumable: a piece with a finished file of the same version and input hash is skipped. Printed lines hold
codes and counts only, never model text."""

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

from . import describe
from .progress import progress

# The same pattern review/src/fleet_review/runner.py uses (check_scene); the worker must not import it.
SCENE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
DEVICE = re.compile(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", re.IGNORECASE)


def _k(n) -> str:
    n = int(n or 0)
    return f"{n / 1000:.1f}k" if n < 10000 else f"{round(n / 1000)}k"


def _usage_line(usage: dict) -> str:
    fresh = (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
    return f"{_k(fresh)}+{_k(usage.get('cache_read_input_tokens'))} in, {_k(usage.get('output_tokens'))} out"


def _finished(path: Path, sha: str) -> bool:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        isinstance(doc, dict)
        and doc.get("version") == describe.VERSION
        and doc.get("input_sha256") == sha
    )


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="fleet-describe")
    ap.add_argument("--data", required=True)
    ap.add_argument("--scene", required=True)
    ap.add_argument("--limit", type=int, default=None, help="stop after N new pieces")
    args = ap.parse_args(argv)
    if not SCENE.fullmatch(args.scene) or DEVICE.fullmatch(args.scene):
        print("scene is not a scene id such as ch1-s007")
        return 2
    scene = Path(args.data) / args.scene
    with open(scene / "manifest.tsv", encoding="utf-8", newline="") as fh:
        rows = sorted(
            csv.DictReader(fh, delimiter="\t"), key=lambda r: (int(r["shot"]), int(r["piece"]))
        )
    out = scene / "describe"
    out.mkdir(exist_ok=True)
    done = new = failed = 0
    for row in rows:
        shot, piece, sha = int(row["shot"]), int(row["piece"]), row["sha256"]
        target = out / f"{shot:03d}-{piece}.json"
        if _finished(target, sha):
            done += 1
            progress("describe", done, len(rows), f"{shot:03d}-{piece}")
            continue
        if args.limit is not None and new >= args.limit:
            break
        try:
            doc = describe.describe_piece(scene / row["file"], sha)
        except describe.Limit:
            print(
                f"stopped: Claude usage limit; {done} of {len(rows)} pieces done; run again later to resume"
            )
            return 3
        except describe.DescribeError as e:
            print(f"shot {shot:03d} piece {piece}: failed ({type(e).__name__}: {e})")
            failed += 1
            continue
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, target)
        done += 1
        new += 1
        progress("describe", done, len(rows), f"{shot:03d}-{piece}")
        print(
            f"shot {shot:03d} piece {piece}: {len(doc.get('frame_times', []))} frames, "
            f"{_usage_line(doc.get('usage') or {})}"
        )
    # The runner shows the last line as the step's message.
    print(
        f"{failed} of {len(rows)} pieces failed" if failed else f"{done} of {len(rows)} pieces done"
    )
    return 1 if failed else 0


def entry() -> None:
    sys.exit(main(sys.argv[1:]))
