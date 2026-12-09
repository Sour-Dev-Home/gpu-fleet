"""A pass 2 scene too big for one call, run as windows (ADR 0099): cut between shot-tied entries, window 1 holds the
start entries (card, orientation), recap gets its own call that reads every window's entries."""

from __future__ import annotations

from dataclasses import dataclass

from . import config
from .bundle import SceneInput, Skip, estimate

START_TYPES = {"card", "orientation"}
END_TYPES = {"recap"}


@dataclass(frozen=True)
class Window:
    index: int
    entries: list[dict]
    first_shot: int | None
    last_shot: int | None


def context_of(entries: list[dict]) -> list[dict]:
    return [
        {"id": e["id"], "brief": e.get("brief", ""), "full": e.get("full", "")} for e in entries
    ]


def _placeholder(entries: list[dict], cfg: dict) -> list[dict]:
    """The previous window's entries at their caps: what the next window's earlier_entries may cost at most."""
    out = []
    for e in entries:
        b, f = config.caps_of(e["type"], cfg)
        out.append({"id": e["id"], "brief": "x" * b, "full": "x" * f})
    return out


def _bundle(
    inp: SceneInput, entries: list[dict], first: int | None, last: int | None, earlier: list[dict]
) -> dict:
    ids = {e["id"] for e in entries}
    shots = [] if first is None else [s for s in inp.bundle["shots"] if first <= s["shot"] <= last]
    doc = {
        **inp.bundle,
        "shots": shots,
        "entries": [x for x in inp.bundle["entries"] if x["id"] in ids],
    }
    if earlier:
        doc["earlier_entries"] = earlier
    return doc


def _spans(
    groups: list[list[dict]], lo: int | None, hi: int | None
) -> list[tuple[int | None, int | None]]:
    """Each group's inclusive shot range: from the shot after the previous range to its own last shot; the last
    group runs to the scene's last shot. (None, None) for a group that holds no shots."""
    out, after = [], None
    for i, g in enumerate(groups):
        own = [s for e in g for s in e["shots"]]
        first = lo if after is None else after + 1
        last = (
            hi
            if i == len(groups) - 1
            else max(own, default=first - 1 if first is not None else None)
        )
        if lo is None or last is None or last < first:
            out.append((None, None))
            continue
        out.append((first, last))
        after = last
    return out


def _cost(inp: SceneInput, groups: list[list[dict]], lo, hi, cfg: dict) -> int:
    """The estimate of the last group as a window (not yet the scene's last), the group before it as context."""
    # a trailing empty group keeps the last real one non-final
    first, last = _spans(groups + [[]], lo, hi)[-2]
    prev = _placeholder(groups[-2], cfg) if len(groups) > 1 else []
    return estimate(config.WINDOW_PROMPT, _bundle(inp, groups[-1], first, last, prev))[1]


def plan(inp: SceneInput, cfg: dict, budget: int = config.WINDOW_BUDGET) -> list[Window] | Skip:
    nums = [s["shot"] for s in inp.bundle["shots"]]
    lo, hi = (min(nums), max(nums)) if nums else (None, None)
    start = [e for e in inp.skeleton if e["type"] in START_TYPES]
    groups: list[list[dict]] = [list(start)]
    for e in (e for e in inp.skeleton if e["type"] not in START_TYPES | END_TYPES):
        # never close a start-only window 1
        closable = any(x["type"] not in START_TYPES for x in groups[-1])
        if closable and _cost(inp, groups[:-1] + [groups[-1] + [e]], lo, hi, cfg) > budget:
            groups.append([e])
        else:
            groups[-1].append(e)
    groups = [g for g in groups if g]
    room = config.MAX_NUM_CTX - config.OPTIONS[config.WINDOW_PROMPT]["num_predict"]
    out = []
    for i, (g, (first, last)) in enumerate(zip(groups, _spans(groups, lo, hi), strict=True), 1):
        prev = _placeholder(groups[i - 2], cfg) if i > 1 else []
        size = estimate(config.WINDOW_PROMPT, _bundle(inp, g, first, last, prev))[1]
        if size > room:
            return Skip(
                inp.scene,
                f"window {i} ({g[0]['id']}) too large even for num_ctx {config.MAX_NUM_CTX}: "
                f"~{size} tokens",
            )
        out.append(Window(i, g, first, last))
    return out


def bundle_for(inp: SceneInput, w: Window, earlier: list[dict]) -> dict:
    return _bundle(inp, w.entries, w.first_shot, w.last_shot, earlier)


def recap_bundle(inp: SceneInput, written: list[dict]) -> dict:
    ends = {e["id"] for e in inp.skeleton if e["type"] in END_TYPES}
    return {
        **inp.bundle,
        "shots": [],
        "entries": [x for x in inp.bundle["entries"] if x["id"] in ends],
        "earlier_entries": context_of(written),
    }
