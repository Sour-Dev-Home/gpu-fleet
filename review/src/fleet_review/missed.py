"""Which of the places fleet-segment heard (missed.json, ADR 0153) to offer: in time no scene covers, never for a
scene that is where it is listed. Event ids, orders, times and scores only."""

import json
from dataclasses import dataclass, replace
from pathlib import Path

from .leftovers import Leftover
from .lostlines import STRONG
from .state import EPS

FILE = "missed.json"
MIN_LINES = 3  # fleet_segment.missed's two bars, checked again on the lines no scene covers
MAX_GAP = 60.0


@dataclass(frozen=True)
class Suggestion:
    event: str
    kind: str  # evt | movie
    action: str  # move | back | add
    scene: str | None  # the listed or dropped scene; None: it has none
    start: float
    end: float
    heard: int  # different lines heard well here
    of: int  # the event's lines that can be heard
    listed: float | None  # where a listed scene starts now
    lines: tuple[dict, ...]  # {order, t, end, score} of the whole place

    @property
    def name(self) -> str:
        return self.scene or self.event


def read(folder: Path, source_sha256: str) -> list[dict]:
    """missed.json's places; [] without one, for a damaged one, or for one made from another video."""
    try:
        doc = json.loads((folder / FILE).read_text(encoding="utf-8"))
        if doc["source_sha256"] != source_sha256:
            return []
        return [
            {
                "event": str(x["event"]),
                "kind": "movie" if x["kind"] == "movie" else "evt",
                "of": int(x["of"]),
                "start": float(x["start"]),
                "end": float(x["end"]),
                "lines": [
                    {
                        "order": int(y["order"]),
                        "t": float(y["t"]),
                        "end": float(y["end"]),
                        "score": float(y["score"]),
                    }
                    for y in x["lines"]
                ],
            }
            for x in doc["sightings"]
        ]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return []


def _inside(y: dict, a: float, b: float) -> bool:
    return y["t"] >= a - EPS and y["end"] <= b + EPS


def _nearby(lines: list[dict]) -> list[dict]:
    """The largest run of lines with no more than MAX_GAP between neighbours."""
    best: list[dict] = []
    run: list[dict] = []
    reach = 0.0
    for y in sorted(lines, key=lambda y: y["t"]):
        if run and y["t"] - reach > MAX_GAP:
            run = []
        reach = max(reach, y["end"]) if run else y["end"]
        run.append(y)
        if len({z["order"] for z in run}) > len({z["order"] for z in best}):
            best = list(run)
    return best


def suggestions(
    sightings: list[dict],
    listed: dict[str, object],
    dropped: dict[str, str],
    leftovers: list[Leftover],
    lines: list[dict],
) -> dict[str, list[Suggestion]]:
    """{leftover address: its suggestions, in time order}. `listed`: event -> the SceneView holding it; `dropped`:
    event -> its dropped scene's id; `lines`: the chapter's line times as they stand."""
    out: dict[str, list[Suggestion]] = {}
    for event in dict.fromkeys(x["event"] for x in sightings):
        mine = [x for x in sightings if x["event"] == event]
        view = listed.get(event)
        home: set[int] = set()
        if view is not None:
            every = [y for x in mine for y in x["lines"]]
            every += [y for y in lines if y.get("event") == event]
            home = {
                y["order"]
                for y in every
                if y["score"] >= STRONG and _inside(y, view.start.value, view.end.value)
            }
            if len(home) >= MIN_LINES:
                continue  # it is where it is listed
        best = None
        for x in mine:
            for lo in leftovers:
                open_ = [
                    y for y in x["lines"] if y["score"] >= STRONG and _inside(y, lo.start, lo.end)
                ]
                near = _nearby(open_)
                n = len({y["order"] for y in near})
                if n < MIN_LINES:
                    continue
                rank = (n, sum(y["score"] for y in near))
                if best is None or rank > best[0]:
                    best = (rank, x, lo, near)
        if best is None:
            continue
        (n, _), x, lo, near = best
        # lines next to a scene that already holds some of them are that scene cut short, not somewhere else
        if home and view.borders.scene in (lo.before, lo.after):
            gap = min(max(y["t"] - view.end.value, view.start.value - y["end"], 0.0) for y in near)
            if gap <= MAX_GAP:
                continue
        start = max(lo.start, min(x["start"], near[0]["t"]))
        end = min(lo.end, max(x["end"], max(y["end"] for y in near)))
        action = "back" if event in dropped else "move" if view is not None else "add"
        scene = dropped.get(event) or (view.borders.scene if view is not None else None)
        listed_at = view.start.value if action == "move" else None
        found = Suggestion(
            event, x["kind"], action, scene, start, end, n, x["of"], listed_at, tuple(x["lines"])
        )
        out.setdefault(lo.address, []).append(found)
    return {address: _apart(found) for address, found in out.items()}


def _strong(s: Suggestion) -> list[dict]:
    return [y for y in s.lines if y["score"] >= STRONG and _inside(y, s.start, s.end)]


def _apart(found: list[Suggestion]) -> list[Suggestion]:
    """In time order, two that overlap split between the first's last strong line and the second's first."""
    found = sorted(found, key=lambda s: s.start)
    for i in range(1, len(found)):
        a, b = found[i - 1], found[i]
        if a.end > b.start:
            last = max((y["end"] for y in _strong(a)), default=a.end)
            first = min((y["t"] for y in _strong(b)), default=b.start)
            mid = round(min(max((last + first) / 2, b.start), a.end), 3)
            found[i - 1], found[i] = replace(a, end=mid), replace(b, start=mid)
    return found
