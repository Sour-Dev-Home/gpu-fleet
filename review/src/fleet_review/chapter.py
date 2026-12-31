"""The chapter view's data (ADR 0051): every scene in its queue state, a segmenter run's lines and acceptance deltas,
and one line's script and heard text on request.

The chapter payload carries each line's script text (ADR 0093 amends 0051, the maintainer's yes: the scene panel lists
it), never heard text. Heard text (heard.json, derived text) and the line view's script line are served one line per
request, only on the maintainer's machine. The run files are optional;
heard.json and report.json count only when their source_sha256 is borders.json's (lines.json has no hash: the same
run writes it with borders.json).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .leftovers import Leftover, Stretch
from .pages import status_of
from .sources import SceneBorders, SourceError, apply_moved, moved_events
from .state import QueueItem, SceneView

BAND = 2  # frames either way: the acceptance check's tolerance (ADR 0051)


def chapter_dirs(data: Path, scenes: list[SceneBorders]) -> dict[str, Path]:
    """Chapter id -> folder, for folders holding a borders.json whose scenes load_scenes found. A request's chapter
    is looked up here, never joined onto a path, so no request reaches a file outside these folders."""
    found = {s.chapter for s in scenes}
    return {
        p.parent.name: p.parent
        for p in sorted(data.glob("*/borders.json"))
        if p.parent.name in found
    }


def _read(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise SourceError(f"{path}: cannot read: {e}") from e
    if not isinstance(doc, dict):
        raise SourceError(f"{path}: not a JSON object")
    return doc


def _lines(path: Path, doc: dict) -> list[dict]:
    raw = doc.get("lines")
    if not isinstance(raw, list):
        raise SourceError(f"{path}: no list of lines")
    out = []
    for x in raw:
        try:
            out.append(
                {
                    "scene": str(x["scene"]),
                    "event": str(x.get("event", "")),
                    "order": int(x["order"]),
                    "t": float(x["t"]),
                    "end": float(x["end"]),
                    "score": float(x["score"]),
                }
            )
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise SourceError(f"{path}: bad line entry: {e}") from e
    return out


@dataclass(frozen=True)
class Run:
    """One chapter's segmenter output, as far as fleet-review may use it."""

    folder: Path
    lines: list[dict] | None  # None: no lines.json
    heard: dict[str, str] | None  # None: no heard.json, or one from a run on another video
    report: dict | None  # None: no report.json, or one from a run on another video
    notes: list[str]


def load_run(folder: Path, source_sha256: str) -> Run:
    notes: list[str] = []
    doc = _read(folder / "lines.json")
    lines = _lines(folder / "lines.json", doc) if doc is not None else None
    if lines is None:
        notes.append("no segmenter run yet")
    moved: dict = {}
    if lines is not None:
        try:  # ADR 0153: a placed scene's line times are those heard at its new place
            lines, moved = apply_moved(folder, lines), moved_events(folder)
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise SourceError(f"{folder}: the moved lines cannot be read: {e}") from e

    def same_video(name: str) -> dict | None:
        found = _read(folder / name)
        if found is None:
            return None
        if found.get("source_sha256") != source_sha256:
            notes.append(f"{name} is from a run on another video; ignored")
            return None
        return found

    heard_doc = same_video("heard.json")
    report = same_video("report.json")
    heard = None
    if heard_doc is not None:
        heard = heard_doc.get("heard")
        if not isinstance(heard, dict) or not all(isinstance(v, str) for v in heard.values()):
            raise SourceError(f"{folder / 'heard.json'}: heard is not an object of texts")
        # what was heard at a moved scene's old place is not what its lines sound like now
        heard = {k: v for k, v in heard.items() if k.rpartition(":")[0] not in moved}
    return Run(folder, lines, heard, report, notes)


def scene_state(view: SceneView, borders_items: dict[str, QueueItem]) -> tuple[str, str]:
    """(state, reason) as the queue shows it: a queued scene takes its queue item's kind and sentence, any other its
    review status (confirmed). So the strip and the queue never disagree."""
    item = borders_items.get(view.borders.scene)
    if item is not None:
        return item.kind, item.reason
    return status_of(view)


def acceptance(run: Run) -> list[dict] | None:
    """The run's vs_confirmed rows (placed minus confirmed, in frames); *_out is True outside ±BAND."""
    if run.report is None:
        return None
    rows = run.report.get("vs_confirmed")
    if not isinstance(rows, list):
        raise SourceError(f"{run.folder / 'report.json'}: no vs_confirmed list")
    out = []
    for r in rows:
        try:
            scene, start, end = str(r["scene"]), int(r["start_frames"]), int(r["end_frames"])
        except (KeyError, TypeError, ValueError) as e:
            raise SourceError(f"{run.folder / 'report.json'}: bad vs_confirmed row: {e}") from e
        out.append(
            {
                "scene": scene,
                "start_frames": start,
                "end_frames": end,
                "start_out": abs(start) > BAND,
                "end_out": abs(end) > BAND,
            }
        )
    return out


def chapter_payload(
    chapter: str,
    views: list[SceneView],
    borders_items: dict[str, QueueItem],
    run: Run,
    choices: dict[str, dict] | None = None,
    leftovers: Sequence[Leftover] = (),
    skipped: Sequence[Stretch] = (),
    extent_end: float = 0.0,
    texts: dict[tuple[str, int], str] | None = None,
    heard: dict[str, list[str]] | None = None,
) -> dict:
    """GET /api/chapter/{chapter}: ids, numbers, states and each line's script text (`texts`, keyed by event and
    order; ADR 0093), never heard text. `leftovers` and `skipped` are this chapter's (ADR 0090); `extent_end` is
    where its scenes end, so a leftover there is inside."""
    scenes = []
    for v in views:
        s = v.borders
        state, reason = scene_state(v, borders_items)
        scenes.append(
            {
                "scene": s.scene,
                "kind": s.kind,
                "start": v.start.value,  # the effective borders (after corrections), as the queue uses
                "end": v.end.value,
                "state": state,
                "reason": reason,
                "confidence": s.confidence,
                "cuts": list(s.cuts),
                "events": [
                    {"t": float(e["t"]), "code": str(e.get("code", "evt"))}
                    for e in s.events
                    if isinstance(e, dict) and "t" in e
                ],
            }
        )
    keys = ("scene", "event", "order", "t", "end", "score")
    lines = [
        {**{k: x[k] for k in keys}, "text": (texts or {}).get((x["event"], x["order"]))}
        for x in run.lines or []
    ]
    return {
        "chapter": chapter,
        "duration": max(
            [s["end"] for s in scenes] + [x["end"] for x in lines] + [extent_end], default=0.0
        ),
        "scenes": scenes,
        "lines": lines,
        "choices": {  # every scene, its current mark (unmarked: no keys, not none)
            s["scene"]: (choices or {}).get(s["scene"], {"keys": [], "none": False}) for s in scenes
        },
        "acceptance": acceptance(run),
        "notes": run.notes,
        "leftovers": [
            {
                "start": x.start,
                "end": x.end,
                "url": x.url,
                "before": x.before,
                "after": x.after,
                # ADR 0153: the scenes heard there, only where one is
                **({"heard": heard[x.address]} if heard and x.address in heard else {}),
            }
            for x in leftovers
        ],
        "skipped": [{"id": x.id, "start": x.start, "end": x.end} for x in skipped],
    }


def script_line(table: Path, event: str, order: int) -> str | None:
    """The script table's text for one line, matched on its scene (the event id) and order; None if absent."""
    path = table / "script-table.jsonl"
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError as e:
                raise SourceError(f"{path} line {n} is not JSON") from e
            if isinstance(row, dict) and row.get("scene") == event and row.get("order") == order:
                text = row.get("text")
                return text if isinstance(text, str) else None
    return None


def line_detail(run: Run, event: str, order: int, table: Path | None) -> dict | None:
    """GET /api/chapter/{chapter}/line/{event}/{order}; None when no lines.json entry has that event and order.
    The event is only compared against the entries, never joined onto a path."""
    line = next((x for x in run.lines or [] if x["event"] == event and x["order"] == order), None)
    if line is None:
        return None
    return {
        "event": event,
        "order": order,
        "scene": line["scene"],
        "t": line["t"],
        "score": line["score"],
        "script": script_line(table, event, order) if table is not None else None,
        "heard": (run.heard or {}).get(f"{event}:{order}"),
    }
