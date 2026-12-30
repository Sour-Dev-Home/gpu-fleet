"""Lines a border loses (ADR 0151): the strong lines of lines.json, and which scenes hold one of their own outside
their borders. Ids, times and counts only: lines.json holds no text."""

import json
from pathlib import Path

from .sources import apply_moved
from .state import EPS, SceneView

STRONG = 0.8  # a line matched this well is real; fleet_worker.pass2.bundle.STRONG


def strong_lines(folder: Path) -> list[dict] | None:
    """The chapter's strong lines that have a time, as {scene, t, end, key}. [] without a lines.json; None when it
    cannot be read."""
    try:
        doc = json.loads((folder / "lines.json").read_text(encoding="utf-8"))
        out = []
        for x in apply_moved(folder, doc["lines"]):  # ADR 0153
            if x["t"] is None or x["end"] is None or float(x.get("score", 1.0)) < STRONG:
                continue
            out.append(
                {
                    "scene": str(x["scene"]),
                    "t": float(x["t"]),
                    "end": float(x["end"]),
                    "key": f"{x.get('event', '')}:{x.get('order', '')}",
                }
            )
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    return out


def inside(line: dict, start: float, end: float) -> bool:
    """Wholly inside; a line on a border is."""
    return line["t"] >= start - EPS and line["end"] <= end + EPS


def shut(folder: Path, views: list[SceneView]) -> dict | None:
    """Why Pass 2 may not start over these scenes (the ones it would write): {"scene", "why"} for the first with a
    strong line of its own outside its borders, or None."""
    lines = strong_lines(folder)
    if lines is None:
        return {"scene": None, "why": "lines.json cannot be read: run Find scenes again."}
    found = []
    for v in views:
        name = v.borders.scene
        n = len(
            {
                x["key"]
                for x in lines
                if x["scene"] == name and not inside(x, v.start.value, v.end.value)
            }
        )
        if n:
            found.append((name, n))
    if not found:
        return None
    name, n = found[0]
    said = f"has {n} line{'' if n == 1 else 's'} outside its borders"
    if more := len(found) - 1:
        said += f", and {more} more {'scene has' if more == 1 else 'scenes have'}"
    return {"scene": name, "why": f"{said}."}
