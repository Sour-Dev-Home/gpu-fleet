"""Scenes heard by their speech wherever it falls (ADR 0153). align.py places events in story order; this searches
each event's lines on their own over every cached transcript chunk, so a scene played out of order is found. The
result, `<data>/<chapter>/missed.json`, holds event ids, line orders, times and scores only, never words: the review
app offers the places no scene covers."""

from __future__ import annotations

import difflib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .align import MAX_SPAN, Match, _words, align, norm
from .borders import around
from .edges import Edges
from .table import Scene, write_atomic
from .transcribe import Segment, collapsed

FILE = "missed.json"
STRONG = 0.8  # a line heard this well counts (fleet_review.lostlines.STRONG)
MIN_LINES = 3  # fewer different lines point at unrelated events
MAX_GAP = 60.0  # seconds between neighbouring lines of one place
EDGE = 10.0  # weaker lines this close outside the outer strong ones are kept as the place's too
MARGIN = 600.0  # seconds searched beyond the chapter's scenes: a border there can still move

EdgesFn = Callable[[float, float], Edges]


@dataclass(frozen=True)
class Sighting:
    event: str
    kind: str
    of: int  # the lines of the event that can be heard
    matches: tuple[Match, ...]  # weak ones included, in the event's order

    @property
    def strong(self) -> list[Match]:
        return [m for m in self.matches if m.score >= STRONG]


def cached(folder: Path, key: str) -> list[Segment]:
    """Every transcript chunk of this video and model that is in the cache; a damaged one is left out."""
    out: list[Segment] = []
    for path in sorted(folder.glob(f"{key}-*.json")):
        try:
            out += [Segment(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(out, key=lambda s: s.start)


def _hits(scenes: list[Scene], segments: list[Segment]) -> dict[str, list[tuple[int, int, int]]]:
    """Per event, (first segment, one past the last, line order) of every window that sounds like one of its lines."""
    heard = [norm(s.text) for s in segments]
    lines = [(s.event, line.order, norm(line.text)) for s in scenes for line in s.lines]
    by_word: dict[str, list[int]] = {}
    for i, (_, _, text) in enumerate(lines):
        for word in _words(text):
            by_word.setdefault(word, []).append(i)
    matcher = difflib.SequenceMatcher(None, autojunk=False)
    out: dict[str, list[tuple[int, int, int]]] = {}
    for j in range(1, len(heard) + 1):
        for w in range(1, min(MAX_SPAN, j) + 1):
            text = " ".join(heard[j - w : j])
            candidates = {i for word in _words(text) for i in by_word.get(word, ())}
            matcher.set_seq2(text)
            for i in candidates:
                event, order, want = lines[i]
                # the most ratio() can reach for these two lengths
                if 2 * min(len(want), len(text)) < STRONG * (len(want) + len(text)):
                    continue
                matcher.set_seq1(want)
                if matcher.quick_ratio() >= STRONG and matcher.ratio() >= STRONG:
                    out.setdefault(event, []).append((j - w, j, order))
    return out


def _clusters(items: list, start, end) -> list[list]:
    """Split where the next item starts more than MAX_GAP after everything before it has ended."""
    out: list[list] = []
    reach = 0.0
    for x in sorted(items, key=start):
        if not out or start(x) - reach > MAX_GAP:
            out.append([])
            reach = end(x)
        out[-1].append(x)
        reach = max(reach, end(x))
    return out


def _different(matches: list[Match]) -> int:
    """Different lines: a line said twice in an event is one, however many pieces it is heard as."""
    return len({norm(m.line.text) for m in matches})


def _places(
    scene: Scene, hits: list[tuple[int, int, int]], segments: list[Segment]
) -> list[Sighting]:
    out = []
    for cluster in _clusters(
        hits, lambda h: segments[h[0]].start, lambda h: segments[h[1] - 1].end
    ):
        if len({order for _, _, order in cluster}) < MIN_LINES:
            continue
        lo = segments[min(h[0] for h in cluster)].start - MAX_GAP
        hi = segments[max(h[1] for h in cluster) - 1].end + MAX_GAP
        near = [s for s in segments if s.start >= lo and s.end <= hi]
        matches = align(list(scene.lines), near)  # keeps the event's order: a stray is left out
        for group in _clusters(
            [m for m in matches if m.score >= STRONG], lambda m: m.start, lambda m: m.end
        ):
            if _different(group) < MIN_LINES:
                continue
            a, b = group[0].start - EDGE, max(m.end for m in group) + EDGE
            kept = tuple(m for m in matches if m.start >= a and m.end <= b)
            out.append(Sighting(scene.event, scene.kind, len(scene.lines), kept))
    return out


def find(scenes: list[Scene], segments: list[Segment]) -> list[Sighting]:
    """Every place where at least MIN_LINES different lines of one event are heard well, mostly in its order. Two
    events heard at the same place share lines: the one with more of them is kept."""
    hits = _hits(scenes, segments)
    found = [x for s in scenes if s.event in hits for x in _places(s, hits[s.event], segments)]
    kept: list[Sighting] = []
    for x in sorted(found, key=lambda x: (-len(x.strong), -sum(m.score for m in x.strong))):
        a, b = x.strong[0].start, x.strong[-1].end
        if not any(a < y.strong[-1].end and y.strong[0].start < b for y in kept):
            kept.append(x)
    return sorted(kept, key=lambda x: x.strong[0].start)


def _worth_searching(segments: list[Segment], placed: list[dict]) -> list[Segment]:
    """The speech from MARGIN before the chapter's first scene to MARGIN after its last: the app offers nothing outside
    them, and the whole 22-hour video took 4 minutes. A collapsed segment (ADR 0152) is left out: its start can be
    minutes before its words, and a scene found with it would start there."""
    if not placed:
        return []
    lo = min(s["start"] for s in placed) - MARGIN
    hi = max(s["end"] for s in placed) + MARGIN
    return [s for s in segments if s.start >= lo and s.end <= hi and not collapsed(s)]


def document(
    chapter: str,
    source_sha256: str,
    scenes: list[Scene],
    segments: list[Segment],
    edges: EdgesFn,
    placed: list[dict],
) -> dict:
    """missed.json: each place with the fades or cuts just outside its first and last strong line. `placed`: the
    chapter's scenes in borders.json, which say what part of the video to search."""
    out = []
    for x in find(scenes, _worth_searching(segments, placed)):
        strong = x.strong
        start, end = around(strong[0].start, max(m.end for m in strong), edges)
        lines = [
            {
                "order": m.line.order,
                "t": round(float(m.start), 3),
                "end": round(float(m.end), 3),
                "score": float(m.score),
            }
            for m in x.matches
            if m.score >= STRONG or (m.start >= start and m.end <= end)
        ]
        out.append(
            {
                "event": x.event,
                "kind": x.kind,
                "of": x.of,
                "start": round(float(start), 3),
                "end": round(float(end), 3),
                "lines": lines,
            }
        )
    return {"chapter": chapter, "source_sha256": source_sha256, "sightings": out}


def save(chapter_dir: Path, doc: dict) -> None:
    write_atomic(chapter_dir / FILE, json.dumps(doc, indent=1) + "\n")
