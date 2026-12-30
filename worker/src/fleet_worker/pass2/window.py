"""A pass 2 scene too big for one call, run as windows (ADR 0099): the start entries (card, orientation) get an
opening call that sees the opening shots and no dialogue; the shot-tied entries are cut into windows that see the
dialogue up to their end only; recap gets its own call that reads every other call's entries."""

from __future__ import annotations

import dataclasses
import json
import math
from dataclasses import dataclass
from pathlib import Path

from . import config
from . import run as runner
from .bundle import SceneInput, Skip, cache_key, current_keys, estimate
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


def _dialogue_until(inp: SceneInput, last: int | None) -> list[dict]:
    """ADR 0099 amendment (2026-12-09): no future dialogue. The lines up to the window's end (the start of the shot
    after `last`; the scene's end when there is none): every placed line before it, and every unplaced line that
    comes, in dialogue order, before the last line kept. The last window (end +inf) gets every line; an unplaced line
    with no placed line after it belongs to the last window only."""
    lines = inp.bundle["dialogue"]
    after = [s["start"] for s in inp.bundle["shots"] if last is not None and s["shot"] > last]
    end = min(after, default=math.inf)
    if (
        end == math.inf
    ):  # the last window: every line, the unplaced ones after the last placed line too
        return list(lines)
    placed = {i for i, x in enumerate(lines) if "t" in x and x["t"] < end}
    upto = max(placed, default=-1)
    return [x for i, x in enumerate(lines) if i in placed or ("t" not in x and i < upto)]


def _bundle(
    inp: SceneInput, entries: list[dict], first: int | None, last: int | None, earlier: list[dict]
) -> dict:
    ids = {e["id"] for e in entries}
    shots = [] if first is None else [s for s in inp.bundle["shots"] if first <= s["shot"] <= last]
    doc = {
        **inp.bundle,
        "shots": shots,
        "dialogue": _dialogue_until(inp, last),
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


def open_bundle(inp: SceneInput) -> dict | None:
    """ADR 0099 amendment (2026-12-09): the start entries (card, orientation) get their own call, before window 1.
    It sees only the shots that start before the first placed line (always the first shot) and no dialogue, so it
    cannot name a speaker of a later line. None when the skeleton has no start entries."""
    ids = {e["id"] for e in inp.skeleton if e["type"] in START_TYPES}
    if not ids:
        return None
    shots = inp.bundle["shots"]
    first_line = min((x["t"] for x in inp.bundle["dialogue"] if "t" in x), default=None)
    opening = [s for s in shots if first_line is not None and s["start"] < first_line]
    if not opening and shots:
        opening = [min(shots, key=lambda s: s["shot"])]
    return {
        **inp.bundle,
        "shots": opening,
        "dialogue": [],
        "entries": [x for x in inp.bundle["entries"] if x["id"] in ids],
    }


def plan(inp: SceneInput, cfg: dict, budget: int = config.WINDOW_BUDGET) -> list[Window] | Skip:
    """The shot windows (the start entries go to the opening call, the recap to its own call); a Skip when any
    call, the opening and recap calls included, cannot fit even the largest context."""
    nums = [s["shot"] for s in inp.bundle["shots"]]
    lo, hi = (min(nums), max(nums)) if nums else (None, None)
    groups: list[list[dict]] = [[]]
    # the last shot any entry so far is tied to
    seen = None
    for e in (e for e in inp.skeleton if e["type"] not in START_TYPES | END_TYPES):
        # a window closes only once it holds an entry with shots: a shotless entry never makes a window of its own
        closable = any(x["shots"] for x in groups[-1])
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
    opening = open_bundle(inp)
    if opening is not None:
        size = estimate(config.WINDOW_PROMPT, opening)[1]
        if size > room:
            return Skip(
                inp.scene,
                f"opening call (open) too large even for num_ctx {config.MAX_NUM_CTX}: ~{size} tokens",
            )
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
    """A scene too big for one call: the opening call, each window, then the recap, as its own cached call (a rerun
    resumes at the first call without a cache); the joined answer is validated as the whole scene and written as one pass2.json.
    Nothing is written to out_path unless every call and the joined check pass."""
    # a structurally bad skeleton raises SkeletonError, as run_scene's validate_answer does, but here before any
    # call or cache write (windows run with partial=True, which skips these whole-scene checks)
    if runner.hand_made(out_path):
        return runner.hand_outcome(inp.scene, out_path)
    check_skeleton(inp.kind, inp.skeleton)
    key = cache_key(inp, digest, config.WINDOW_PROMPT)
    if out_path.is_file():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8")).get("key")
            if old in current_keys(inp, digest, config.WINDOW_PROMPT):
                runner.drop_failed(
                    out_path
                )  # the scene is written and current: an older failed answer is stale
                return runner.Outcome(inp.scene, "cached", "", [])
        except ValueError:
            pass  # an unreadable old file is replaced by a good answer, never trusted
    windows = plan(inp, cfg, budget)
    if isinstance(windows, Skip):
        runner.drop_stale_failed(out_path, key)
        return runner.Outcome(inp.scene, "skipped", windows.reason, [])
    parts, n = out_path.parent / "pass2.windows", len(windows)
    parts.mkdir(parents=True, exist_ok=True)
    written: list[dict] = []
    earlier: list[dict] = []
    first: set[str] = set()
    swapped = 0  # every call's brief/full swaps, for the run log (ADR 0096 amendment 2)
    calls: list[tuple[str, list[dict], Window | None]] = []
    starts = [e for e in inp.skeleton if e["type"] in START_TYPES]
    if starts:
        calls.append(("open", starts, None))
    calls += [(f"w{w.index}", w.entries, w) for w in windows]
    ends = [e for e in inp.skeleton if e["type"] in END_TYPES]
    if ends:
        calls.append(("recap", ends, None))
    for name, skeleton, w in calls:
        if w is not None:
            b = bundle_for(inp, w, earlier)
        elif name == "open":
            b = open_bundle(inp)
        else:
            b = recap_bundle(inp, written)
        out, got = _call(inp, skeleton, b, name, ask_fn, model, digest, cfg, cps, parts)
        first |= set(out.first_codes)
        swapped += out.swapped
        if got is None:
            if out.status == "skipped":
                runner.drop_stale_failed(out_path, key)
            if out.status == "failed":  # ADR 0100: passed calls plus the failing call's last answer
                done = {e["id"]: e for e in written}
                done |= {e["id"]: e for e in runner.lenient_entries(skeleton, out.answer)}
                rest = runner.lenient_entries(inp.skeleton, None)
                entries = [done.get(e["id"], e) for e in rest]
                runner.keep_failed(out_path, runner.failed_doc(
                    inp, key, model, config.WINDOW_PROMPT, entries, out.problems or []))  # fmt: skip
            return runner.Outcome(
                inp.scene,
                "failed",
                f"{name}: {out.detail}",
                sorted(first),
                n,
                name,
                swapped=swapped,
            )
        written += got
        # the opening call's entries are context for the recap only: the card is not context for silent entries
        earlier = context_of(got) if w is not None else []
    # each part holds merged entries (skeleton fields included); the joined answer carries only what the model
    # answers, importance only where it is asked (a fixed importance comes back from the skeleton in merge_entries)
    by = {e["id"]: e for e in written}
    answer = {"entries": [_answered(by[e["id"]]) for e in inp.skeleton]}
    # the whole-scene guard: every per-entry rule already ran inside each window, so this is a safety net
    problems = validate_answer(answer, inp.kind, inp.skeleton, inp.checks, cfg)
    hard = sorted(
        {p["code"] for p in problems if p["code"] not in runner.SOFT | runner.FLAG_AFTER_REPAIR}
    )
    if hard:
        ids = {e["id"] for e in inp.skeleton}
        bad = [p for p in problems if p["code"] not in runner.SOFT | runner.FLAG_AFTER_REPAIR]
        runner.keep_failed(out_path, runner.failed_doc(
            inp, key, model, config.WINDOW_PROMPT, runner.lenient_entries(inp.skeleton, answer),
            runner.problem_ids(bad, answer, ids)))  # fmt: skip
        return runner.Outcome(
            inp.scene, "failed", f"joined: {hard}", sorted(first), n, "joined", swapped=swapped
        )
    entries = runner.merge_entries(inp.skeleton, answer)
    doc = runner.scene_doc(
        inp, key, model, digest, config.WINDOW_PROMPT, entries, problems, cps, cfg
    )
    doc["windows"] = n
    if runner.hand_made(
        out_path
    ):  # made in the editor while the model worked: never overwritten (ADR 0100)
        return runner.hand_outcome(inp.scene, out_path)
    runner._write_atomic(out_path, doc)
    runner.drop_failed(out_path)
    return runner.Outcome(
        inp.scene,
        "written",
        f"{len(entries)} entries in {n} windows",
        sorted(first),
        n,
        swapped=swapped,
    )
