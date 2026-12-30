"""Approach A's border rule (spec: The border rule): voice anchors, EVT offsets, snapped to the picture."""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .align import GOOD, Match
from .edges import Edges
from .table import Scene

START_SNAP = 1.0
END_EXTRA = 4.0
MOVIE_WINDOW = 3.0
FALLBACK_WINDOW = 10.0
ALIGNED_SHARE = 0.6

EdgesFn = Callable[[float, float], Edges]


@dataclass(frozen=True)
class Calibration:
    fps: float
    delay: float
    fallback: bool  # True: starts come from the picture only (approach B), every EVT scene is low


def _r(x: float) -> float:
    return round(x, 3)


def _entry(
    scene: Scene, start: float, end: float, high: bool, reasons: list[str], cuts, explain: dict
) -> dict:
    return {
        "event": scene.event,
        "kind": scene.kind,
        "start": _r(start),
        "end": _r(end),
        "confidence": "high" if high else "low",
        "reasons": reasons,
        "cuts": [_r(c) for c in cuts if start < c < end],
        "events": [],
        "explain": explain,
    }


def _start_cuts(e: Edges) -> list[float]:
    # A cut at a black's START is picture -> black: where a scene ends, so never a scene start.
    return [c for c in e.cuts if all(abs(c - b0) > 1 / 30 for b0, _ in e.blacks)]


def _last_edge_before(t: float, window: float, edges: EdgesFn) -> tuple[float, str] | None:
    e = edges(t - window, t)
    cands = [(b, "fade") for _, b in e.blacks if b <= t] + [
        (c, "cut") for c in _start_cuts(e) if c <= t
    ]
    return max(cands) if cands else None


def around(first: float, last_end: float, edges: EdgesFn) -> tuple[float, float]:
    """The last fade or cut before the first heard line and the first after the last one, each within
    FALLBACK_WINDOW; the line's own time where there is none (ADR 0153: a place found by its speech alone)."""
    hit = _last_edge_before(first, FALLBACK_WINDOW, edges)
    e = edges(last_end, last_end + FALLBACK_WINDOW)
    fades = sorted(b for b, _ in e.blacks if b >= last_end)
    cuts = sorted(c for c in e.cuts if c >= last_end)
    return hit[0] if hit else first, (fades or cuts or [last_end])[0]


def place(scene: Scene, matches: list[Match], cal: Calibration, edges: EdgesFn) -> dict | None:
    if not matches:
        return None
    reasons: list[str] = []
    explain: dict = {}
    first, last = matches[0], matches[-1]
    evt = scene.kind == "evt"
    # Only the scene's first text box fixes the EVT offset: after it the timeline waits for the player.
    anchor = next(
        (
            m
            for m in matches
            if evt
            and m.line.order == scene.first_order
            and m.line.frame is not None
            and m.score >= GOOD
        ),
        None,
    )

    if evt and anchor is not None and not cal.fallback:
        offset = anchor.line.frame / cal.fps
        predicted = anchor.start - offset - cal.delay
        e = edges(predicted - START_SNAP, predicted + START_SNAP)
        cands = [(b, "fade") for _, b in e.blacks] + [(c, "cut") for c in _start_cuts(e)]
        if cands:
            start, kind = min(cands, key=lambda c: (abs(c[0] - predicted), c[0]))
            reasons.append(
                f"start = first line − {offset + cal.delay:.2f} s (EVT), snapped {start - predicted:+.2f} s to a {kind}"
            )
            start_ok = True
        else:
            start, kind, start_ok = predicted, "none", False
            reasons.append("start: no fade or cut within 1 s of the EVT prediction")
        explain["start"] = {
            "anchor": _r(anchor.start),
            "anchor_order": anchor.line.order,
            "offset": _r(-offset),
            "delay": _r(cal.delay),
            "predicted": _r(predicted),
            "snapped": _r(start),
            "edge": kind,
        }
    else:
        if evt and cal.fallback:
            reasons.append("calibration failed: start from the picture only")
        elif evt and scene.last_frame is None:
            reasons.append("no event timing: start from the picture")
        elif evt:
            reasons.append("first line not heard clearly; start from the picture")
        window = MOVIE_WINDOW if not evt else FALLBACK_WINDOW
        hit = _last_edge_before(first.start, window, edges)
        if hit:
            start, kind = hit
            start_ok = not evt
            reasons.append(
                f"start: the last {kind} before the first line ({start - first.start:+.2f} s)"
            )
        else:
            start, kind, start_ok = first.start, "none", False
            reasons.append(f"start: no fade or cut within {window:.0f} s before the first line")
        explain["start"] = {"anchor": _r(first.start), "snapped": _r(start), "edge": kind}

    tail = 0.0
    if evt and scene.last_frame is not None and last.line.frame is not None:
        tail = max(0.0, (scene.last_frame - last.line.frame) / cal.fps)
    lo, tail_end = last.end, last.end + tail
    hi = tail_end + (END_EXTRA if evt else MOVIE_WINDOW)
    e = edges(lo, hi)
    fades = sorted(b for b, _ in e.blacks if lo <= b <= hi)
    if fades:
        end, end_kind = fades[0], "fade"
    else:
        cuts = sorted(c for c in e.cuts if tail_end <= c <= hi)
        if cuts:
            end, end_kind = cuts[0], "cut"
            reasons.append(
                f"end: no fade within {hi - lo:.0f} s; took the cut at {end - tail_end:+.2f} s"
            )
        else:
            end, end_kind = tail_end, "none"
            reasons.append("end: no fade or cut after the last line")
    explain["end"] = {"from": _r(lo), "to": _r(hi), "edge": end_kind, "at": _r(end)}

    if end <= start:
        end = start + 1.0
        start_ok = False
        reasons.append("end was before start; set to start + 1 s")

    good = sum(1 for m in matches if m.score >= GOOD)
    share_ok = good / len(scene.lines) >= ALIGNED_SHARE if scene.lines else False
    if not share_ok:
        reasons.append(f"only {good} of {len(scene.lines)} lines aligned well")
    high = share_ok and start_ok and end_kind == "fade"
    cuts = edges(start, end).cuts
    return _entry(scene, start, end, high, reasons, cuts, explain)


def place_missing(scene: Scene, prev_end: float | None, next_start: float | None) -> dict:
    start = prev_end if prev_end is not None else 0.0
    end = next_start if next_start is not None and next_start > start else start + 1.0
    return _entry(
        scene, start, end, False, ["not found by voice: placed between its neighbours"], [], {}
    )


def mark_overlaps(entries: list[dict]) -> None:
    for prev, cur in itertools.pairwise(entries):
        gap = prev["end"] - cur["start"]
        if gap > 0:
            cur["confidence"] = "low"
            cur["reasons"].append(f"overlaps the previous scene by {gap:.2f} s")


def assign_ids(
    chapter: str, events: list[str], known: dict[str, str], taken: Iterable[str] = ()
) -> dict[str, str]:
    """`taken` are ids with no event (blank confirmed scenes): never handed out again."""
    ids = dict(known)
    pattern = re.compile(rf"{re.escape(chapter)}-s(\d{{3}})")
    n = max(
        (int(m.group(1)) for v in [*ids.values(), *taken] if (m := pattern.fullmatch(v))),
        default=0,
    )
    for ev in events:
        if ev not in ids:
            n += 1
            ids[ev] = f"{chapter}-s{n:03d}"
    return ids


def map_blank(
    blank: list[dict],
    first_times: dict[str, float],
    known: dict[str, str],
    evt: frozenset[str] = frozenset(),
) -> list[str]:
    """Map blank confirmed scenes to the earliest event inside; an EVT event beats a movie."""
    notes = []
    for b in blank:
        if b.get("leftover"):
            continue  # a leftover scene has no event: never mapped, its id stays reserved
        if b["scene"] in known.values():
            continue
        inside = sorted(
            (
                (ev not in evt, t, ev)
                for ev, t in first_times.items()
                if b["start"] <= t <= b["end"] and ev not in known
            )
        )
        if not inside:
            notes.append(f"{b['scene']}: no aligned scene inside its borders; not carried over")
            continue
        known[inside[0][2]] = b["scene"]
        if len(inside) > 1:
            notes.append(
                f"{b['scene']}: also contains {', '.join(ev for _, _, ev in inside[1:])}; mapped to {inside[0][2]}"
            )
    return notes
