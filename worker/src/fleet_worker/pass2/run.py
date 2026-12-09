"""fleet-pass2 run (spec sections 5-7, 12): one call per scene, one repair, flags, pass2.json written atomically.
A rerun skips scenes whose key matches, so a Colab disconnect or a laptop sleep costs only the scene in flight."""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .bundle import SceneInput, budget, cache_key, checks_doc
from .rules import PROPOSES, validate_answer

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
    note, first, problems, answer = "", [], [], None
    proposes = {e["id"] for e in inp.skeleton if e["type"] in PROPOSES}
    for attempt in (1, 2):
        answer = _without_unasked_importance(ask_fn(inp.bundle, note), proposes)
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
        )
    entries = merge_entries(inp.skeleton, answer)
    doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)
    _write_atomic(out_path, doc)
    return Outcome(inp.scene, "written", f"{len(entries)} entries", first)
