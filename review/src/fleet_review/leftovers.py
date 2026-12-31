"""Leftover clips (ADR 0090): stretches of a chapter in no scene, computed from the shown borders, never stored."""

import math
import re
from dataclasses import dataclass

from .sources import drops, places
from .state import EPS
from .store import Correction, Store

MIN_LEFTOVER = 2.0
TARGET = "leftover"
JOINED = "leftover joined: "
# Bounded digits (7 = 115 days of seconds) keep the match linear on long user input (CodeQL py/polynomial-redos).
_ADDRESS = re.compile(r"(\d{1,7}\.\d{3})-(\d{1,7}\.\d{3})")


@dataclass(frozen=True)
class Leftover:
    chapter: str
    start: float
    end: float
    before: str | None
    after: str | None

    @property
    def seconds(self) -> float:
        return self.end - self.start

    @property
    def address(self) -> str:
        return f"{self.start:.3f}-{self.end:.3f}"

    @property
    def url(self) -> str:
        return f"/leftover/{self.chapter}/{self.address}"


@dataclass(frozen=True)
class Stretch:
    id: str
    chapter: str
    start: float
    end: float
    as_: str
    correction: Correction


def secs(x: float) -> str:
    return f"{x:.1f}".removesuffix(".0")


def clock(t: float) -> str:
    n = math.floor(t)
    return f"{n // 60}:{n % 60:02d}"


def _live(store: Store, target: str) -> list[Correction]:
    rows = [c for c in store.history() if c.target == target]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    return [c for c in rows if c.kind != "revert" and c.id not in undone]


def stretches(store: Store) -> list[Stretch]:
    out = []
    for c in _live(store, TARGET):
        v = c.value if isinstance(c.value, dict) else {}
        try:
            out.append(
                Stretch(
                    c.scene, str(v["chapter"]), float(v["start"]), float(v["end"]), str(v["as"]), c
                )
            )
        except (KeyError, TypeError, ValueError):
            continue  # a malformed row covers nothing; History still lists it
    return out


def _chapter_scenes(chapter, scenes, views):
    return [views[s.scene] for s in scenes if s.chapter == chapter and s.scene in views]


def _dropped(chapter, views, store) -> list[tuple[float, float]]:
    """The time of the chapter's dropped scenes (ADR 0150): skipped, not a leftover. From the drop row, so it holds
    after a re-run removes the scene; a row whose id is a live scene again no longer applies."""
    return [
        (d.start, d.end)
        for d in drops(store).values()
        if d.chapter == chapter and d.scene not in views
    ]


def extent(chapter, scenes, views, store=None):
    vs = _chapter_scenes(chapter, scenes, views)
    if not vs:
        return None
    spans = [(min(v.borders.start, v.start.value), max(v.borders.end, v.end.value)) for v in vs]
    if store is not None:
        spans += _dropped(chapter, views, store)
        # where a moved scene was is part of the chapter still (ADR 0153): a leftover, not gone
        spans += [p.was for p in places(store) if p.chapter == chapter and p.was]
    return min(a for a, _ in spans), max(b for _, b in spans)


def _merged(intervals):
    out: list[list[float]] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + EPS:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def find(chapter, scenes, views, store) -> list[Leftover]:
    ext = extent(chapter, scenes, views, store)
    if ext is None:
        return []
    vs = _chapter_scenes(chapter, scenes, views)
    covered = [(v.start.value, v.end.value) for v in vs] + _dropped(chapter, views, store)
    covered += [
        (s.start, s.end) for s in stretches(store) if s.chapter == chapter and s.as_ == "skip"
    ]
    holes, at = [], ext[0]
    for a, b in _merged(covered):
        if a > at:
            holes.append((at, min(a, ext[1])))
        at = max(at, b)
    if at < ext[1]:
        holes.append((at, ext[1]))
    out = []
    for a, b in holes:
        if b - a < MIN_LEFTOVER - EPS:
            continue
        before = next((v.borders.scene for v in vs if abs(v.end.value - a) < EPS), None)
        after = next((v.borders.scene for v in vs if abs(v.start.value - b) < EPS), None)
        out.append(Leftover(chapter, a, b, before, after))
    return out


def all_leftovers(scenes, views, store):
    return {ch: find(ch, scenes, views, store) for ch in sorted({s.chapter for s in scenes})}


def coverage(chapter, scenes, views, store) -> int:
    ext = extent(chapter, scenes, views, store)
    if ext is None or ext[1] <= ext[0]:
        return 100
    left = sum(x.seconds for x in find(chapter, scenes, views, store))
    return math.floor(100 * (1 - left / (ext[1] - ext[0])) + 1e-9)


def match(leftovers, start, end):
    return next(
        (x for x in leftovers if abs(x.start - start) <= EPS and abs(x.end - end) <= EPS), None
    )


def parse_address(span: str) -> tuple[float, float]:
    m = _ADDRESS.fullmatch(span)
    if not m:
        raise ValueError(f"not a leftover address: {span!r}")
    a, b = float(m.group(1)), float(m.group(2))
    if not a < b:
        raise ValueError("a leftover's start must be before its end")
    return a, b


def next_id(store: Store, chapter: str) -> str:
    pat = re.compile(rf"{re.escape(chapter)}-x(\d{{3,}})")  # x1000 and on keep counting
    n = max(
        (
            int(m.group(1))
            for c in store.history()
            if c.target == TARGET and (m := pat.fullmatch(c.scene))
        ),
        default=0,
    )
    return f"{chapter}-x{n + 1:03d}"


def joined(store: Store, scene: str) -> list[Correction]:
    """Live join rows on this scene: the effective border row whose reason starts with JOINED."""
    out = []
    for target in ("border.start", "border.end"):
        c = store.effective(scene, target)
        if c is not None and (c.reason or "").startswith(JOINED):
            out.append(c)
    return out
