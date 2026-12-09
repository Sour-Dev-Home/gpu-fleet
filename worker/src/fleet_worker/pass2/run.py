"""fleet-pass2 run (spec sections 5-7, 12): one call per scene, one repair, flags, pass2.json written atomically.
A rerun skips scenes whose key matches, so a Colab disconnect or a laptop sleep costs only the scene in flight."""

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .bundle import SceneInput, budget, cache_key, checks_doc
from .rules import PROPOSES, run_in, script_runs, validate_answer

PROMPT = "pass2-v4"  # v3 plus each bible entity's via, seen or spoken (ADR 0097); v3 added the caps (ADR 0096)
SOFT = frozenset({"cap"})  # problems that flag a written scene instead of failing it (ADR 0096)


@dataclass(frozen=True)
class Outcome:
    scene: str
    status: str  # written | cached | skipped | failed
    detail: str  # codes and numbers only: never model or game text
    first_codes: list[str]  # problem codes of the first answer (rule 5 and 7 counts per model)
    windows: int | None = None  # a split scene's window count (ADR 0099)
    failed_call: str | None = None  # "w3", "recap" or "joined" when a split scene failed (ADR 0099)
    entries_asked: int | None = (
        None  # entries the repair call asked for; None when no repair (ADR 0096 amendment)
    )
    entries_returned: int | None = None  # entries the repair call's answer held
    swapped: int = 0  # entries whose brief and full the code swapped (ADR 0096 amendment 2)
    entries_missing_reasked: int | None = None  # asked entries the re-ask left out, asked once more


def scene_doc(inp: SceneInput, key: str, model: str, digest: str, version: str, entries: list[dict],
              problems: list[dict], cps: float, cfg: dict) -> dict:  # fmt: skip
    over = [p["message"] for p in problems if p["code"] == "cap"]
    doc = {"schema": "pass2-v2", "scene": inp.scene, "kind": inp.kind, "key": key, "model": model,
           "model_digest": digest, "prompt_version": version, "names_sha256": inp.names_sha256,
           "bible_sha256": inp.bible_sha256, "checks": checks_doc(inp.checks),
           "flags": inp.flags + answer_flags(entries, cps, cfg["gap_margin"])
           + ([{"flag": "over-cap", "reasons": over}] if over else []), "entries": entries}  # fmt: skip
    if inp.first_line_at is not None:
        doc["firstLineAt"] = inp.first_line_at
    return doc


def merge_entries(skeleton: list[dict], answer: dict) -> list[dict]:
    by = {e["id"]: e for e in answer["entries"]}
    out = []
    for e in skeleton:
        a = by[e["id"]]
        m = {**e, "brief": a["brief"].strip(), "full": a["full"].strip()}
        if "importance" in a:
            m["importance"] = a["importance"]
        out.append(m)
    return out


def answer_flags(entries: list[dict], cps: float, margin: float) -> list[dict]:
    """pause-needed: an essential silent brief longer than its room less the margin; gap-overflow: the same for
    detail (spec section 6). Rank, never block."""
    pause, over = [], []
    for e in entries:
        if e["type"] != "silent" or not e.get("brief"):
            continue
        need = len(e["brief"]) / cps
        if need > e["room"] - margin:
            (pause if e.get("importance") == "essential" else over).append(
                f"{e['id']}: the brief needs {need:.1f} s; the room is {e['room']:.1f} s less a {margin:g} s margin"
            )
    return ([{"flag": "pause-needed", "reasons": pause}] if pause else []) + (
        [{"flag": "gap-overflow", "reasons": over}] if over else [])  # fmt: skip


def _write_atomic(path: Path, doc: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _without_unasked_importance(answer: dict | None, proposes: set[str]) -> dict | None:
    """The answer schema allows importance on every entry, so the model adds it where none is asked (an orientation);
    code drops it there instead of failing the scene (ADR 0096). Anything malformed goes to the checks unchanged."""
    if not isinstance(answer, dict) or not isinstance(answer.get("entries"), list):
        return answer
    entries = [
        {k: v for k, v in e.items() if k != "importance"}
        if isinstance(e, dict) and "importance" in e and e.get("id") not in proposes
        else e
        for e in answer["entries"]
    ]
    return {**answer, "entries": entries}


def _swapped(answer: dict | None) -> tuple[dict | None, int]:
    """The model mixes up the two fields (ch1-s003): an entry whose brief is longer than its full gets them swapped
    (ADR 0096 amendment 2). Deterministic; anything else goes to the checks unchanged."""
    if not isinstance(answer, dict) or not isinstance(answer.get("entries"), list):
        return answer, 0
    n, out = 0, []
    for e in answer["entries"]:
        b, f = (e.get("brief"), e.get("full")) if isinstance(e, dict) else (None, None)
        # measured as rules' brief-longer measures them: without surrounding whitespace (a padded full is still short)
        if isinstance(b, str) and isinstance(f, str) and len(b.strip()) > len(f.strip()):
            e = {**e, "brief": f, "full": b}
            n += 1
        out.append(e)
    return {**answer, "entries": out}, n


NOT_JSON = {"path": "$", "code": "json", "message": "not JSON"}
_AT = re.compile(r"\$\.entries\[(?:id=(.*)\]$|(\d+)\])")


def _index(path: str) -> int | None:
    m = _AT.match(path)
    return int(m.group(2)) if m and m.group(2) is not None else None


def _entry_of(p: dict, answer: dict | None, ids: set[str]) -> str | None:
    """The skeleton id a problem belongs to; None when it belongs to no one entry: the whole answer ("$"), an entry
    without a text id, or an id the skeleton does not hold."""
    m = _AT.match(p["path"])
    if m is None:
        return None
    if m.group(1) is not None:
        return m.group(1)
    e = answer["entries"][int(m.group(2))] if answer is not None else None
    return e["id"] if isinstance(e, dict) and e.get("id") in ids else None


def _who(p: dict, answer: dict | None, i: int | None) -> str:
    """A problem outside the skeleton, named the way the model can find it: the entry's own id if it wrote one, else
    "an entry"; "the answer" for a problem with the whole answer. Never a $.entries[i] index into an unseen answer."""
    e = answer["entries"][i] if answer is not None and i is not None else None
    if isinstance(e, dict) and isinstance(e.get("id"), str):
        return f'"{e["id"]}"'
    return "an entry" if p["path"].startswith("$.entries") else "the answer"


def _note(
    hard: list[dict], answer: dict | None, ids: set[str], runs: set[tuple[str, ...]], n: int
) -> str:
    """The repair note (ADR 0096 amendment): hard problems only, keyed by entry id (a $.entries[i] path points into an
    answer the model never sees), at most 8. A script-run line quotes the copied run: game text the prompt already
    holds, so it goes to the model only, never to a log, a file or the console."""
    lines = []
    for p in hard[:8]:
        eid = _entry_of(p, answer, ids)
        i = _index(p["path"])
        line = f"{eid or _who(p, answer, i)} {p['code']}: {p['message']}"
        if p["code"] == "script-run" and answer is not None and i is not None:
            copied = run_in(answer["entries"][i][p["path"].rsplit(".", 1)[1]], runs, n)
            if copied:
                line += f'; say it in your own words, not "{" ".join(copied)}"'
        lines.append(line)
    return "your previous output was invalid: " + "; ".join(lines)


def _count(answer: dict | None) -> int:
    return (
        len(answer["entries"])
        if isinstance(answer, dict) and isinstance(answer.get("entries"), list)
        else 0
    )


def _single_call(inp: SceneInput, ask_fn: Callable[[dict, str], dict | None], model: str, digest: str, cfg: dict,
                 cps: float, out_path: Path, key: str, version: str) -> Outcome:  # fmt: skip
    """One call for the whole scene and at most one repair (ADR 0096 amendment): the repair keeps every entry of the
    first answer with no hard problem and re-asks the rest with only their bundle entries; the joined answer is checked
    as the whole scene. A problem that belongs to no one entry (not JSON, the answer's shape, an unknown id) re-asks
    the whole scene."""
    proposes = {e["id"] for e in inp.skeleton if e["type"] in PROPOSES}
    order = {e["id"]: k for k, e in enumerate(inp.skeleton)}

    swaps = [0]

    def ask(b: dict, note: str) -> dict | None:
        a, n = _swapped(_without_unasked_importance(ask_fn(b, note), proposes))
        swaps[0] += n
        return a

    def check(answer: dict | None, skeleton: list[dict], partial: bool = False) -> list[dict]:
        if answer is None:
            return [NOT_JSON]
        return validate_answer(answer, inp.kind, skeleton, inp.checks, cfg, partial=partial)

    answer = ask(inp.bundle, "")
    problems = check(answer, inp.skeleton)
    first = sorted({p["code"] for p in problems})
    asked = returned = reasked = None
    # ADR 0096: a text over its cap is soft (flagged; the reviewer shortens it and the export refuses it until then);
    # every other problem is hard. A length alone is not worth a repair that may break a hard rule.
    hard = [p for p in problems if p["code"] not in SOFT]
    if hard:
        n = int(cfg["script_run_words"])
        runs = script_runs(inp.checks.script, n)
        owners = {_entry_of(p, answer, set(order)) for p in hard}
        note = _note(hard, answer, set(order), runs, n)
        if None in owners:
            answer = ask(inp.bundle, note)
            problems = check(answer, inp.skeleton)
            asked, returned = len(inp.skeleton), _count(answer)
        else:
            redo = [e for e in inp.skeleton if e["id"] in owners]
            kept: dict[str, dict] = {}
            for e in answer[
                "entries"
            ]:  # every entry is an object with a known id, or an owner would be None
                if e["id"] not in owners:
                    kept.setdefault(e["id"], e)
            sub = {**inp.bundle, "entries": [x for x in inp.bundle["entries"] if x["id"] in owners]}
            again = ask(sub, note)
            asked, returned = len(redo), _count(again)
            whole = [p for p in check(again, redo, partial=True) if p["path"] == "$"]
            if whole:  # not JSON, or not {entries: [...]}: nothing to join
                problems = whole
            else:
                got = [e for e in again["entries"] if isinstance(e, dict) and e.get("id") in owners]
                have = {e["id"] for e in got}
                lost = [e for e in redo if e["id"] not in have]
                if lost:  # ADR 0096 amendment 2: one targeted ask for the ids the re-ask left out
                    ids = {e["id"] for e in lost}
                    sub2 = {
                        **inp.bundle,
                        "entries": [x for x in inp.bundle["entries"] if x["id"] in ids],
                    }
                    third = ask(sub2, "answer these ids: " + ", ".join(e["id"] for e in lost))
                    reasked = len(lost)
                    if not [p for p in check(third, lost, partial=True) if p["path"] == "$"]:
                        got += [
                            e
                            for e in third["entries"]
                            if isinstance(e, dict) and e.get("id") in ids
                        ]
                answer = {"entries": sorted([*kept.values(), *got], key=lambda e: order[e["id"]])}
                problems = check(answer, inp.skeleton)
    hard = [p for p in problems if p["code"] not in SOFT]
    if hard:
        return Outcome(inp.scene, "failed", f"invalid after repair: {sorted({p['code'] for p in hard})}", first,
                       entries_asked=asked, entries_returned=returned, swapped=swaps[0],
                       entries_missing_reasked=reasked)  # fmt: skip
    entries = merge_entries(inp.skeleton, answer)
    doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)
    _write_atomic(out_path, doc)
    return Outcome(inp.scene, "written", f"{len(entries)} entries", first, entries_asked=asked,
                   entries_returned=returned, swapped=swaps[0], entries_missing_reasked=reasked)  # fmt: skip


def run_scene(inp: SceneInput, ask_fn: Callable[[dict, str], dict | None], model: str, digest: str, cfg: dict,
              cps: float, out_path: Path, *, version: str = PROMPT, partial: bool = False) -> Outcome:  # fmt: skip
    """ask_fn(bundle, note) -> the parsed answer, or None when it was not JSON."""
    key = cache_key(inp, digest, version)
    if out_path.is_file():
        try:
            if json.loads(out_path.read_text(encoding="utf-8")).get("key") == key:
                return Outcome(inp.scene, "cached", "", [])
        except ValueError:
            pass  # an unreadable old file is replaced by a good answer, never trusted
    fits, tokens = budget(inp, version)
    if not fits:
        return Outcome(inp.scene, "skipped", f"bundle too large for num_ctx: ~{tokens} tokens", [])
    if not partial:
        return _single_call(inp, ask_fn, model, digest, cfg, cps, out_path, key, version)
    # a split scene's window or recap call (ADR 0099): its own whole-call repair, unchanged by the ADR 0096 amendment
    note, first, problems, answer, swaps = "", [], [], None, 0
    proposes = {e["id"] for e in inp.skeleton if e["type"] in PROPOSES}
    for attempt in (1, 2):
        answer, n = _swapped(_without_unasked_importance(ask_fn(inp.bundle, note), proposes))
        swaps += n
        problems = (validate_answer(answer, inp.kind, inp.skeleton, inp.checks, cfg, partial=partial)
                    if answer is not None
                    else [{"path": "$", "code": "json", "message": "not JSON"}])  # fmt: skip
        if attempt == 1:
            first = sorted({p["code"] for p in problems})
        # ADR 0096: a text over its cap is soft (flagged; the reviewer shortens it and the export refuses it until
        # then); every other problem is hard. A length alone is not worth a repair that may break a hard rule.
        if not [p for p in problems if p["code"] not in SOFT]:
            break
        # each message holds ids, lengths, caps and character names (ADR 0081), never dialogue
        # (rules.validate_answer), so it can go back; the run log keeps codes only
        note = "your previous output was invalid: " + "; ".join(
            f"{p['path']} {p['code']}: {p['message']}" for p in problems[:8]
        )
    hard = [p for p in problems if p["code"] not in SOFT]
    if hard:
        return Outcome(
            inp.scene,
            "failed",
            f"invalid after repair: {sorted({p['code'] for p in hard})}",
            first,
            swapped=swaps,
        )
    entries = merge_entries(inp.skeleton, answer)
    doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)
    _write_atomic(out_path, doc)
    return Outcome(inp.scene, "written", f"{len(entries)} entries", first, swapped=swaps)
