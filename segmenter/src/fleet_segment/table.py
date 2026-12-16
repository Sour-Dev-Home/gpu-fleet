"""The chapter's scenes and lines from the mod's script-table export (spec: Inputs and outputs)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


class SegmentError(Exception):
    """A problem the user can fix, in one sentence; the CLI exits 2."""


@dataclass(frozen=True)
class Line:
    event: str
    order: int  # the table's order: the mod's line anchor
    text: str
    frame: int | None  # EVT start frame; None for movie lines


@dataclass(frozen=True)
class Scene:
    event: str
    kind: str  # "evt" or "movie"
    lines: tuple[Line, ...]  # only lines that can be heard
    last_frame: int | None  # end of the last EVT command; None for movies and scenes with no timing
    # Lowest table order of ALL the scene's EVT lines, voiced or not; None for movies. The EVT
    # start offset is fixed only up to this first text box (the timeline waits for the player there).
    first_order: int | None = None


def chapter_prefix(chapter: str) -> str:
    m = re.fullmatch(r"ch(\d+)", chapter)
    if not m:
        raise SegmentError(f"the chapter must look like ch1, not {chapter!r}")
    return f"e{int(m.group(1)):02d}_"


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))  # LF on every platform
    os.replace(tmp, path)


def _jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        raise SegmentError(f"{path.name} is missing from the table folder")
    rows = []
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                rows.append(json.loads(raw))
            except json.JSONDecodeError as e:
                raise SegmentError(f"{path.name} line {n} is not JSON") from e
    return rows


def load_chapter(table: Path, chapter: str) -> list[Scene]:
    prefix = chapter_prefix(chapter)
    rows = _jsonl(table / "script-table.jsonl")
    timeline = _jsonl(table / "evt-timeline.jsonl")
    last: dict[str, int] = {}
    for r in timeline:
        try:
            scene, end = r["scene"], int(r["startFrame"]) + int(r["duration"])
        except (KeyError, TypeError, ValueError) as e:
            raise SegmentError(f"evt-timeline.jsonl has a bad row: {e}") from e
        if scene.startswith(prefix):
            last[scene] = max(last.get(scene, 0), end)
    order: list[str] = []
    kinds: dict[str, str] = {}
    lines: dict[str, list[Line]] = {}
    firsts: dict[str, int] = {}
    for r in rows:
        try:
            scene, source, text, n = r["scene"], r["source"], r["text"], int(r["order"])
        except (KeyError, TypeError, ValueError) as e:
            raise SegmentError(f"script-table.jsonl has a bad row: {e}") from e
        if not scene.startswith(prefix):
            continue
        if source not in ("evt", "movie", "msg-only"):
            raise SegmentError(
                f"script-table.jsonl: {scene} has source {source!r}, not evt, movie or msg-only"
            )
        if source == "msg-only":  # text boxes with no event file: in-engine, without timing
            source = "evt"
        if scene not in kinds:
            order.append(scene)
            kinds[scene] = source
            lines[scene] = []
        if source == "evt":
            firsts[scene] = min(n, firsts.get(scene, n))
        if source == "evt" and not r.get("voice"):
            continue
        frame = r.get("startFrame")
        lines[scene].append(Line(scene, n, str(text), int(frame) if frame is not None else None))
    if not order:
        raise SegmentError(f"the script table has no scenes for {chapter}")
    return [
        Scene(
            s,
            kinds[s],
            tuple(sorted(lines[s], key=lambda x: x.order)),
            last.get(s) if kinds[s] == "evt" else None,
            firsts.get(s),
        )
        for s in order
    ]
