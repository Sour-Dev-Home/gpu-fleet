"""A pass 2 scene too big for one call, run as windows (ADR 0099): cut between shot-tied entries, window 1 holds the
start entries (card, orientation), recap gets its own call that reads every window's entries."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from pathlib import Path

from . import config
from . import run as runner
from .bundle import SceneInput, Skip, cache_key, estimate
from .rules import PROPOSES, check_skeleton, validate_answer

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
        last = hi if i == len(groups) - 1 else max(own, default=None)
        if lo is None or last is None or last < first:
            out.append((None, None))
            continue
        out.append((first, last))
        after = last
    return out


def _cost(inp: SceneInput, groups: list[list[dict]], lo, hi, cfg: dict) -> int:
    """The estimate of the last group as a window (not yet the scene's last), the group before it as context."""
    # a trailing empty group keeps the last real one non-final. The real last window also takes the trailing shots
    # up to the scene's last shot, so it may exceed `budget` by them; plan() checks it only against MAX_NUM_CTX.
    first, last = _spans(groups + [[]], lo, hi)[-2]
    prev = _placeholder(groups[-2], cfg) if len(groups) > 1 else []
    return estimate(config.WINDOW_PROMPT, _bundle(inp, groups[-1], first, last, prev))[1]


def _culprit(
    inp: SceneInput, g: list[dict], first: int | None, last: int | None, prev: list[dict], room: int
) -> str:
    """The id of the entry whose addition takes window `g` past `room` (its first entry if its shots alone do)."""
    for k in range(1, len(g) + 1):
        if estimate(config.WINDOW_PROMPT, _bundle(inp, g[:k], first, last, prev))[1] > room:
            return g[k - 1]["id"]
    return g[-1]["id"]


def plan(inp: SceneInput, cfg: dict, budget: int = config.WINDOW_BUDGET) -> list[Window] | Skip:
    nums = [s["shot"] for s in inp.bundle["shots"]]
    lo, hi = (min(nums), max(nums)) if nums else (None, None)
    start = [e for e in inp.skeleton if e["type"] in START_TYPES]
    groups: list[list[dict]] = [list(start)]
    # the last shot any entry so far is tied to
    seen = max((s for e in start for s in e["shots"]), default=None)
    for e in (e for e in inp.skeleton if e["type"] not in START_TYPES | END_TYPES):
        # a window closes only once it holds a shot-tied entry with shots: window 1 (card, orientation) never closes
        # before the opening shots, and a shotless entry never makes a window of its own
        closable = any(x["type"] not in START_TYPES and x["shots"] for x in groups[-1])
        # only an entry that brings shots past every earlier entry's may open a window; the rest join the current one
        extends = bool(e["shots"]) and (seen is None or max(e["shots"]) > seen)
        if (
            closable
            and extends
            and _cost(inp, groups[:-1] + [groups[-1] + [e]], lo, hi, cfg) > budget
        ):
            groups.append([e])
        else:
            groups[-1].append(e)
        if extends:
            seen = max(e["shots"])
    groups = [g for g in groups if g]
    room = config.MAX_NUM_CTX - config.OPTIONS[config.WINDOW_PROMPT]["num_predict"]
    out = []
    for i, (g, (first, last)) in enumerate(zip(groups, _spans(groups, lo, hi), strict=True), 1):
        prev = _placeholder(groups[i - 2], cfg) if i > 1 else []
        size = estimate(config.WINDOW_PROMPT, _bundle(inp, g, first, last, prev))[1]
        if size > room:
            return Skip(
                inp.scene,
                f"window {i} ({_culprit(inp, g, first, last, prev, room)}) too large even for num_ctx "
                f"{config.MAX_NUM_CTX}: ~{size} tokens",
            )
        out.append(Window(i, g, first, last))
    # the recap call reads every other entry; checked now, at their caps, so a too-big recap skips before any call
    if any(e["type"] in END_TYPES for e in inp.skeleton):
        rest = [e for e in inp.skeleton if e["type"] not in END_TYPES]
        size = estimate(config.WINDOW_PROMPT, recap_bundle(inp, _placeholder(rest, cfg)))[1]
        if size > room:
            return Skip(
                inp.scene,
                f"recap call too large even for num_ctx {config.MAX_NUM_CTX}: ~{size} tokens",
            )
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


def _answered(e: dict) -> dict:
    a = {"id": e["id"], "brief": e["brief"], "full": e["full"]}
    if e["type"] in PROPOSES and "importance" in e:
        a["importance"] = e["importance"]
    return a


def _call(inp, skeleton, b, name, ask_fn, model, digest, cfg, cps, parts: Path):
    """One window (or the recap) as its own cached run_scene call into parts/<name>.json: (outcome, its entries or
    None when it failed or was skipped)."""
    sub = dataclasses.replace(inp, scene=f"{inp.scene}#{name}", bundle=b, skeleton=skeleton)
    path = parts / f"{name}.json"
    out = runner.run_scene(
        sub, ask_fn, model, digest, cfg, cps, path, version=config.WINDOW_PROMPT, partial=True
    )
    if out.status not in ("written", "cached"):
        return out, None
    return out, json.loads(path.read_text(encoding="utf-8"))["entries"]


def run_split(
    inp, ask_fn, model, digest, cfg, cps, out_path: Path, budget: int = config.WINDOW_BUDGET
) -> runner.Outcome:
    """A scene too big for one call: each window, then the recap, as its own cached call (a rerun resumes at the
    first call without a cache); the joined answer is validated as the whole scene and written as one pass2.json.
    Nothing is written to out_path unless every call and the joined check pass."""
    # a structurally bad skeleton raises SkeletonError, as run_scene's validate_answer does, but here before any
    # call or cache write (windows run with partial=True, which skips these whole-scene checks)
    check_skeleton(inp.kind, inp.skeleton)
    key = cache_key(inp, digest, config.WINDOW_PROMPT)
    if out_path.is_file():
        try:
            if json.loads(out_path.read_text(encoding="utf-8")).get("key") == key:
                return runner.Outcome(inp.scene, "cached", "", [])
        except ValueError:
            pass  # an unreadable old file is replaced by a good answer, never trusted
    windows = plan(inp, cfg, budget)
    if isinstance(windows, Skip):
        return runner.Outcome(inp.scene, "skipped", windows.reason, [])
    parts, n = out_path.parent / "pass2.windows", len(windows)
    parts.mkdir(parents=True, exist_ok=True)
    written: list[dict] = []
    earlier: list[dict] = []
    first: set[str] = set()
    calls = [(f"w{w.index}", w.entries, w) for w in windows]
    ends = [e for e in inp.skeleton if e["type"] in END_TYPES]
    if ends:
        calls.append(("recap", ends, None))
    for name, skeleton, w in calls:
        b = bundle_for(inp, w, earlier) if w is not None else recap_bundle(inp, written)
        out, got = _call(inp, skeleton, b, name, ask_fn, model, digest, cfg, cps, parts)
        first |= set(out.first_codes)
        if got is None:
            return runner.Outcome(
                inp.scene, "failed", f"{name}: {out.detail}", sorted(first), n, name
            )
        written += got
        earlier = context_of(got)
    # each part holds merged entries (skeleton fields included); the joined answer carries only what the model
    # answers, importance only where it is asked (a fixed importance comes back from the skeleton in merge_entries)
    by = {e["id"]: e for e in written}
    answer = {"entries": [_answered(by[e["id"]]) for e in inp.skeleton]}
    # the whole-scene guard: every per-entry rule already ran inside each window, so this is a safety net
    problems = validate_answer(answer, inp.kind, inp.skeleton, inp.checks, cfg)
    hard = sorted({p["code"] for p in problems if p["code"] not in runner.SOFT})
    if hard:
        return runner.Outcome(inp.scene, "failed", f"joined: {hard}", sorted(first), n, "joined")
    entries = runner.merge_entries(inp.skeleton, answer)
    doc = runner.scene_doc(
        inp, key, model, digest, config.WINDOW_PROMPT, entries, problems, cps, cfg
    )
    doc["windows"] = n
    runner._write_atomic(out_path, doc)
    return runner.Outcome(
        inp.scene, "written", f"{len(entries)} entries in {n} windows", sorted(first), n
    )
