"""Fit the EVT frame rate and the voice delay on the borders the maintainer confirmed (spec: Calibration)."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from .align import GOOD, Match
from .borders import Calibration
from .table import SegmentError

FPS_CHOICES = (30.0, 60.0)
MAX_RESIDUAL = 0.5
MAX_DELAY = 1.0
ANCHOR_SLACK = 5.0  # a first line may be heard this long before its scene's confirmed start


@dataclass(frozen=True)
class Sample:
    scene: str
    anchor: float  # voice onset of the first well-aligned line with an EVT frame
    frame: int  # that line's EVT start frame
    start: float  # the confirmed start


def fit(samples: list[Sample]) -> tuple[Calibration, dict[str, float], list[str]]:
    if not samples:
        raise SegmentError(
            "no confirmed EVT scene has a well-aligned voiced line: confirm one in fleet-review first"
        )
    options = []
    for fps in FPS_CHOICES:
        raw = [s.anchor - s.frame / fps - s.start for s in samples]
        # the median survives one bad scene once there are three samples
        delay = statistics.median(raw) if len(raw) >= 3 else sum(raw) / len(raw)
        res = {s.scene: s.anchor - s.frame / fps - delay - s.start for s in samples}
        worst = max(abs(v) for v in res.values())
        options.append((round(worst, 2), abs(delay), fps, delay, res))
    worst, _, fps, delay, res = min(options)
    notes = []
    if len(samples) < 2:
        notes.append(
            "one sample cannot test the frame rate; chose the one with the smaller voice delay"
        )
    # plain Python types: the transcriber's times are numpy floats, which json can't write as bools
    fallback = bool(worst > MAX_RESIDUAL or abs(delay) > MAX_DELAY)
    if fallback:
        scene, value = max(res.items(), key=lambda kv: abs(kv[1]))
        notes.append(f"calibration falls back: worst residual {abs(value):.2f} s at {scene}")
    return (
        Calibration(float(fps), round(float(delay), 3), fallback),
        {k: round(float(v), 3) for k, v in res.items()},
        notes,
    )


def samples_from(
    confirmed: list[dict],
    events_by_scene: dict[str, str],
    matches_by_event: dict[str, list[Match]],
    first_orders: dict[str, int | None],
) -> list[Sample]:
    """Only the scene's first text box anchors the EVT offset (see borders.place)."""
    out = []
    for c in confirmed:
        if c.get("kind") == "movie":
            continue  # a movie's first line is not an EVT text box: it never anchors the EVT offset
        if c.get("kind") == "leftover":
            continue  # a leftover has no event: it never anchors the EVT offset
        event = c.get("event") or events_by_scene.get(c["scene"], "")
        first = first_orders.get(event)
        anchor = next(
            (
                m
                for m in matches_by_event.get(event, [])
                if first is not None
                and m.line.order == first
                and m.score >= GOOD
                and m.line.frame is not None
            ),
            None,
        )
        # A scene moved to where its speech is (ADR 0153) plays out of story order, so the story-order alignment
        # has its line elsewhere: that is no sample of the EVT offset.
        if anchor is not None and (
            c["start"] - ANCHOR_SLACK <= anchor.start <= c.get("end", float("inf"))
        ):
            out.append(Sample(c["scene"], anchor.start, anchor.line.frame, float(c["start"])))
    return out
