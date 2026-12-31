"""fleet-pass2 run (spec sections 5-7, 12): one call per scene, one repair, flags, pass2.json written atomically.
A rerun skips scenes whose key matches, so a Colab disconnect or a laptop sleep costs only the scene in flight."""

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .bundle import SceneInput, budget, cache_key, checks_doc, current_keys
from .rules import IMPORTANCE, PROPOSES, run_in, script_runs, validate_answer

PROMPT = "pass2-v8"  # v7 plus a setup-only card and orientation, the recap carrying the story, and a movie cue of one or two short sentences with no gap limit (ADR 0115); v7 was v6 plus the movie cue paragraph: one full sentence that fits its gap (ADR 0114); v6 was v5 plus each entry's own shots' descriptions and no dialogue words (ADR 0105); v5 was v4 plus each shot's prose description (ADR 0104); v4 added each bible entity's via, seen or spoken (ADR 0097); v3 added the caps (ADR 0096)
# problems that flag a written scene instead of failing it: a text over its cap (ADR 0096), and an importance the
# model did not propose (ADR 0105: it is only a proposal; the export needs the reviewer to confirm every one)
SOFT = frozenset({"cap", "importance"})
# a problem the writer is asked once to repair (it is in the repair note), and that flags the scene if it is still there
# afterwards, instead of failing it: a movie cue that is not a sentence (ADR 0114; the export refuses it until fixed),
# and a card or orientation of more than two sentences (ADR 0115; the reviewer trims it). `fits` ended with ADR 0115.
FLAG_AFTER_REPAIR = frozenset({"fragment", "setup", "cue-sentences"})
FAILED = "pass2.failed.json"  # a failed scene's last answer, for the scene editor (ADR 0100); never logged
FAILED_SCHEMA = "pass2-failed-v1"
HAND = "made by hand"  # the outcome detail of a scene the scene editor made (ADR 0100)


def hand_made(path: Path) -> bool:
    """Whether pass2.json was made in the scene editor (ADR 0100): the run never asks for it nor touches it. A file
    that does not parse is not hand-made (a good answer replaces it, as before)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("producer") == "hand"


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
    # a split call's last answer and its [{id, code}] (ADR 0100): run_split writes them to the failed file. Never in a
    # repr or a log: the answer holds derived text
    answer: dict | None = field(default=None, repr=False, compare=False)
    problems: list[dict] | None = field(default=None, repr=False, compare=False)


def scene_doc(inp: SceneInput, key: str, model: str, digest: str, version: str, entries: list[dict],
              problems: list[dict], cps: float, cfg: dict) -> dict:  # fmt: skip
    over = [p["message"] for p in problems if p["code"] == "cap"]
    fragments = [p["message"] for p in problems if p["code"] == "fragment"]
    setups = [p["message"] for p in problems if p["code"] == "setup"]
    cue_sentences = [p["message"] for p in problems if p["code"] == "cue-sentences"]
    unproposed = [e["id"] for e in entries if e["type"] in PROPOSES and "importance" not in e]
    doc = {"schema": "pass2-v2", "scene": inp.scene, "kind": inp.kind, "key": key, "model": model,
           "model_digest": digest, "prompt_version": version, "names_sha256": inp.names_sha256,
           "bible_sha256": inp.bible_sha256, "checks": checks_doc(inp.checks),
           "flags": inp.flags + answer_flags(entries, cps, cfg["gap_margin"])
           + ([{"flag": "over-cap", "reasons": over}] if over else [])
           + ([{"flag": "fragment", "reasons": fragments}] if fragments else [])
           + ([{"flag": "setup", "reasons": setups}] if setups else [])
           + ([{"flag": "cue-sentences", "reasons": cue_sentences}] if cue_sentences else [])
           + ([{"flag": "no-importance", "reasons": unproposed}] if unproposed else []), "entries": entries}  # fmt: skip
    if inp.first_line_at is not None:
        doc["firstLineAt"] = inp.first_line_at
    return doc


def merge_entries(skeleton: list[dict], answer: dict) -> list[dict]:
    by = {e["id"]: e for e in answer["entries"]}
    out = []
    for e in skeleton:
        a = by[e["id"]]
        m = {**e, "brief": a["brief"].strip(), "full": a["full"].strip()}
        if (
            a.get("importance") in IMPORTANCE
        ):  # an invalid proposal is dropped; the reviewer sets one (ADR 0105)
            m["importance"] = a["importance"]
        out.append(m)
    return out


def answer_flags(entries: list[dict], cps: float, margin: float) -> list[dict]:
    """pause-needed: an essential silent brief longer than its room less the margin; gap-overflow: the same for
    detail (spec section 6). Rank, never block."""
    pause, over = [], []
    for e in entries:
        if e["type"] != "silent" or not e.get("brief") or "room" not in e:
            continue  # a movie cue has no room since ADR 0115: the movie pauses for it
        need = len(e["brief"]) / cps
        if need > e["room"] - margin:
            (pause if e.get("importance") == "essential" else over).append(
                f"{e['id']}: the brief needs {need:.1f} s; the room is {e['room']:.1f} s less a {margin:g} s margin"
            )
    return ([{"flag": "pause-needed", "reasons": pause}] if pause else []) + (
        [{"flag": "gap-overflow", "reasons": over}] if over else [])  # fmt: skip


def cue_gaps(path: Path, cps: float) -> list[dict] | None:
    """ADR 0115: for the run log, each cue of a written movie scene as numbers only (never the text): id, at,
    silence_after, brief length in characters, seconds spoken at cps, and slack (silence_after less the seconds spoken;
    information only, nothing fails from it). silence_after and slack are None for a cue written before ADR 0115. None
    for a scene that is not a movie or a file that cannot be read."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("kind") != "movie":
        return None
    out = []
    for e in doc.get("entries", []):
        if e.get("type") != "silent":
            continue
        chars = len(e.get("brief", ""))
        spoken = chars / cps
        after = e.get("silence_after")
        out.append({"id": e["id"], "at": e.get("at"), "silence_after": after, "chars": chars,
                    "spoken_s": round(spoken, 2),
                    "slack_s": None if after is None else round(after - spoken, 2)})  # fmt: skip
    return out


def lenient_entries(skeleton: list[dict], answer: dict | None) -> list[dict]:
    """The skeleton with whatever the answer gave each entry (ADR 0100): brief and full when they are strings (else
    empty), importance where the type proposes one and the value is known (else None). Never raises on a bad
    answer: a failed answer is kept as far as it goes."""
    got: dict[str, dict] = {}
    if isinstance(answer, dict) and isinstance(answer.get("entries"), list):
        for e in answer["entries"]:
            if isinstance(e, dict) and isinstance(e.get("id"), str):
                got.setdefault(e["id"], e)
    out = []
    for s in skeleton:
        a = got.get(s["id"], {})
        m = dict(s)
        for k in ("brief", "full"):
            m[k] = a[k].strip() if isinstance(a.get(k), str) else ""
        if s["type"] in PROPOSES:
            m["importance"] = a.get("importance") if a.get("importance") in IMPORTANCE else None
        out.append(m)
    return out


def problem_ids(problems: list[dict], answer: dict | None, ids: set[str]) -> list[dict]:
    """[{id, code}] for the failed file: the skeleton entry each problem belongs to (None for the whole answer or an
    entry the skeleton does not hold), once each. Never a message: messages may name characters, and the editor
    checks the texts again itself."""
    out: list[dict] = []
    for p in problems:
        try:
            eid = _entry_of(p, answer, ids)
        except (
            IndexError,
            KeyError,
            TypeError,
        ):  # a path into an answer that is not {entries: [...]}
            eid = None
        row = {"id": eid if eid in ids else None, "code": p["code"]}
        if row not in out:
            out.append(row)
    return out


def failed_doc(inp: SceneInput, key: str, model: str, version: str, entries: list[dict],
               problems: list[dict]) -> dict:  # fmt: skip
    return {"schema": FAILED_SCHEMA, "scene": inp.scene, "kind": inp.kind, "key": key, "prompt_version": version,
            "model": model, "entries": entries, "problems": problems}  # fmt: skip


def keep_failed(out_path: Path, doc: dict) -> None:
    """Beside pass2.json, atomically; the next failure replaces it (ADR 0100). Not beside a hand-made pass2.json
    (Use can land while the model works): that scene is written, so it has no failed answer."""
    if hand_made(out_path):
        drop_failed(out_path)
        return
    _write_atomic(out_path.with_name(FAILED), doc)


def drop_failed(out_path: Path) -> None:
    """A written scene has no failed answer any more."""
    out_path.with_name(FAILED).unlink(missing_ok=True)


def hand_outcome(scene: str, out_path: Path) -> "Outcome":
    """The skip of a hand-made scene. It is written, so a failed file beside it (left by a run that was mid-way when
    Use landed) goes (ADR 0100)."""
    drop_failed(out_path)
    return Outcome(scene, "hand", HAND, [])


def drop_stale_failed(out_path: Path, key: str) -> None:
    """A skipped scene keeps a failed file only while it still belongs to the scene's current inputs (its stored key is
    the key just computed); one that differs, or cannot be read, is dropped (ADR 0100)."""
    path = out_path.with_name(FAILED)
    try:
        same = json.loads(path.read_text(encoding="utf-8")).get("key") == key
    except FileNotFoundError:
        return
    except (OSError, ValueError, AttributeError):
        same = False
    if not same:
        drop_failed(out_path)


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


def _deduped(answer: dict | None) -> dict | None:
    """The model sometimes writes one id twice (ch1-s003 window 7): keep the first copy of each id, as the reviewer
    sees one text per entry anyway (ADR 0105). Anything malformed goes to the checks unchanged."""
    if not isinstance(answer, dict) or not isinstance(answer.get("entries"), list):
        return answer
    seen, out = set(), []
    for e in answer["entries"]:
        key = e.get("id") if isinstance(e, dict) and isinstance(e.get("id"), str) else None
        if key is not None and key in seen:
            continue
        if key is not None:
            seen.add(key)
        out.append(e)
    return {**answer, "entries": out}


def _swapped(answer: dict | None, only: set[str] | None = None) -> tuple[dict | None, int]:
    """The model mixes up the two fields (ch1-s003): an entry whose brief is longer than its full gets them swapped
    (ADR 0096 amendment 2). Deterministic; anything else goes to the checks unchanged. only: a re-ask counts a swap
    only in the entries it was asked for, since the others are dropped."""
    if not isinstance(answer, dict) or not isinstance(answer.get("entries"), list):
        return answer, 0
    n, out = 0, []
    for e in answer["entries"]:
        b, f = (e.get("brief"), e.get("full")) if isinstance(e, dict) else (None, None)
        # measured as rules' brief-longer measures them: without surrounding whitespace (a padded full is still short)
        if isinstance(b, str) and isinstance(f, str) and len(b.strip()) > len(f.strip()):
            n += only is None or e.get("id") in only
            e = {**e, "brief": f, "full": b}
        out.append(e)
    return {**answer, "entries": out}, n


_SENTENCES = re.compile(r"(?<=[.!?])\s+")


_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "st", "jr", "sr", "vs", "etc", "e.g", "i.e"}
_ENDS_SENTENCE = re.compile(r"[.!?…][\"'”’)\]]*$")
_INITIAL = re.compile(r"(?:^|\s)[A-Z]\.$")


def _sentences(text: str) -> list[str]:
    """Split on sentence ends, but never after an abbreviation (Mr., etc.) or an initial (J.)."""
    out: list[str] = []
    for piece in _SENTENCES.split(text.strip()):
        if out:
            last = out[-1]
            word = last.rsplit(None, 1)[-1].rstrip(".").lower()
            if last.endswith(".") and (word in _ABBREVIATIONS or _INITIAL.search(last)):
                out[-1] = f"{last} {piece}"
                continue
        out.append(piece)
    return out


def _trim_text(text: str, cap: int | None) -> str:
    """Whole sentences only, within the cap; a text with nothing to drop comes back exactly as it was."""
    pieces = _sentences(text)
    n = len(pieces)
    if n > 1 and not _ENDS_SENTENCE.search(pieces[-1]):
        pieces.pop()  # an unfinished sentence, e.g. cut at the schema's maxLength
    if cap is not None and len(" ".join(pieces)) > cap:
        keep = 1  # even a first sentence over the cap stays; the soft cap flag marks it
        while keep < len(pieces) and len(" ".join(pieces[: keep + 1])) <= cap:
            keep += 1
        pieces = pieces[:keep]
    return text if len(pieces) == n else " ".join(pieces)


def _trimmed(answer: dict | None, caps: dict[str, tuple[int | None, int | None]]) -> dict | None:
    """Each text keeps only whole sentences, and only as many as fit its cap (ADR 0105 amendment, measured 2026-12-11:
    with v6 97% of texts ran over and 46 of 174 stopped mid-sentence at the schema's 800). caps: entry id ->
    (brief_max, full_max) from the bundle entries the call asked for. Anything malformed goes to the checks unchanged."""
    if not isinstance(answer, dict) or not isinstance(answer.get("entries"), list):
        return answer
    out = []
    for e in answer["entries"]:
        if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"] in caps:
            b_cap, f_cap = caps[e["id"]]
            fixed = {
                k: _trim_text(e[k], cap)
                for k, cap in (("brief", b_cap), ("full", f_cap))
                if isinstance(e.get(k), str) and e[k].strip()
            }
            raw, e = e, {**e, **fixed}
            b, f = e.get("brief"), e.get("full")
            if (
                isinstance(b, str)
                and isinstance(f, str)
                and f.strip()
                and len(b.strip()) > len(f.strip())
            ):
                # trimming the full to a short first sentence can leave the brief longer (a hard brief-longer
                # failure, ch1 2026-12-11): trim the brief to the full's length, or swap them when it cannot fit
                shorter = _trim_text(b, len(f.strip()))
                if len(shorter.strip()) <= len(f.strip()):
                    e = {**e, "brief": shorter}
                else:
                    # each text is trimmed again from the model's own words, to the cap of the field it moves into
                    new_b, new_f = _trim_text(raw["full"], b_cap), _trim_text(raw["brief"], f_cap)
                    if len(new_b.strip()) > len(new_f.strip()):
                        new_b, new_f = f, b
                    e = {**e, "brief": new_b, "full": new_f}
        out.append(e)
    return {**answer, "entries": out}


def _caps(bundle: dict) -> dict[str, tuple[int | None, int | None]]:
    return {
        x["id"]: (x.get("brief_max"), x.get("full_max"))
        for x in bundle.get("entries", [])
        if isinstance(x, dict) and isinstance(x.get("id"), str)
    }


def _cleaned(
    raw: dict | None, bundle: dict, proposes: set[str], only: set[str] | None = None
) -> tuple[dict | None, int]:
    """The cleaning every answer gets before validation: unasked importance dropped, a repeated id deduped, swapped
    fields put right (the caps follow the right field), then each text trimmed to whole sentences within its cap."""
    a, n = _swapped(_deduped(_without_unasked_importance(raw, proposes)), only)
    return _trimmed(a, _caps(bundle)), n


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
                 cps: float, out_path: Path, key: str, version: str, offsite: bool = False) -> Outcome:  # fmt: skip
    """One call for the whole scene and at most one repair (ADR 0096 amendment): the repair keeps every entry of the
    first answer with no hard problem and re-asks the rest with only their bundle entries; the joined answer is checked
    as the whole scene. A problem that belongs to no one entry (not JSON, the answer's shape, an unknown id) re-asks
    the whole scene."""
    proposes = {e["id"] for e in inp.skeleton if e["type"] in PROPOSES}
    order = {e["id"]: k for k, e in enumerate(inp.skeleton)}

    swaps = [0]

    def ask(b: dict, note: str, only: set[str] | None = None) -> dict | None:
        a, n = _cleaned(ask_fn(b, note), b, proposes, only)
        swaps[0] += n
        return a

    def check(answer: dict | None, skeleton: list[dict], partial: bool = False) -> list[dict]:
        if answer is None:
            return [NOT_JSON]
        return validate_answer(answer, inp.kind, skeleton, inp.checks, cfg, partial=partial)

    answer = ask(inp.bundle, "")
    last = answer  # the last answer that parsed: what the failed file keeps (ADR 0100)
    problems = check(answer, inp.skeleton)
    first = sorted({p["code"] for p in problems})
    asked = returned = reasked = None
    # ADR 0096: a text over its cap is soft (flagged; the reviewer shortens it and the export refuses it until then);
    # every other problem is hard. A length alone is not worth a repair that may break a hard rule.
    hard = [p for p in problems if p["code"] not in SOFT]
    if hard:
        n = int(cfg["script_run_words"])
        runs = (
            set() if offsite else script_runs(inp.checks.script, n)
        )  # runs: what a note may quote
        owners = {_entry_of(p, answer, set(order)) for p in hard}
        note = _note(hard, answer, set(order), runs, n)
        if None in owners:
            answer = ask(inp.bundle, note)
            last = answer if answer is not None else last
            problems = check(answer, inp.skeleton)
            asked, returned = len(inp.skeleton), _count(answer)
            still = [p for p in problems if p["code"] not in SOFT | FLAG_AFTER_REPAIR]
            if answer is not None and still and all(p["code"] == "missing" for p in still):
                # ADR 0096 amendment 2 for the whole-answer path too: the repair came back as JSON but left ids out,
                # so ask once for exactly those (seen on ch1-s003, 2026-12-11)
                ids = {_entry_of(p, answer, set(order)) for p in still} - {None}
                lost = [e for e in inp.skeleton if e["id"] in ids]
                sub2 = {
                    **inp.bundle,
                    "entries": [x for x in inp.bundle["entries"] if x["id"] in ids],
                }
                third = ask(sub2, "answer these ids: " + ", ".join(e["id"] for e in lost), ids)
                reasked = len(lost)
                if lost and not [p for p in check(third, lost, partial=True) if p["path"] == "$"]:
                    extra = [
                        e for e in third["entries"] if isinstance(e, dict) and e.get("id") in ids
                    ]
                    mine = [e for e in answer["entries"] if isinstance(e, dict)]
                    answer = {
                        "entries": sorted(
                            [*mine, *extra], key=lambda e: order.get(e.get("id"), len(order))
                        )
                    }
                    last = answer
                    problems = check(answer, inp.skeleton)
        else:
            redo = [e for e in inp.skeleton if e["id"] in owners]
            kept: dict[str, dict] = {}
            for e in answer[
                "entries"
            ]:  # every entry is an object with a known id, or an owner would be None
                if e["id"] not in owners:
                    kept.setdefault(e["id"], e)
            sub = {**inp.bundle, "entries": [x for x in inp.bundle["entries"] if x["id"] in owners]}
            again = ask(sub, note, set(owners))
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
                    third = ask(sub2, "answer these ids: " + ", ".join(e["id"] for e in lost), ids)
                    reasked = len(lost)
                    if not [p for p in check(third, lost, partial=True) if p["path"] == "$"]:
                        got += [
                            e
                            for e in third["entries"]
                            if isinstance(e, dict) and e.get("id") in ids
                        ]
                answer = {"entries": sorted([*kept.values(), *got], key=lambda e: order[e["id"]])}
                last = answer
                problems = check(answer, inp.skeleton)
    hard = [p for p in problems if p["code"] not in SOFT | FLAG_AFTER_REPAIR]
    if hard:
        keep_failed(out_path, failed_doc(inp, key, model, version, lenient_entries(inp.skeleton, last),
                                         problem_ids(hard, answer, set(order))))  # fmt: skip
        return Outcome(inp.scene, "failed", f"invalid after repair: {sorted({p['code'] for p in hard})}", first,
                       entries_asked=asked, entries_returned=returned, swapped=swaps[0],
                       entries_missing_reasked=reasked)  # fmt: skip
    entries = merge_entries(inp.skeleton, answer)
    doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)
    if hand_made(
        out_path
    ):  # made in the editor while the model worked: never overwritten (ADR 0100)
        return hand_outcome(inp.scene, out_path)
    _write_atomic(out_path, doc)
    drop_failed(out_path)
    return Outcome(inp.scene, "written", f"{len(entries)} entries", first, entries_asked=asked,
                   entries_returned=returned, swapped=swaps[0], entries_missing_reasked=reasked)  # fmt: skip


def run_scene(inp: SceneInput, ask_fn: Callable[[dict, str], dict | None], model: str, digest: str, cfg: dict,
              cps: float, out_path: Path, *, version: str = PROMPT, partial: bool = False,
              offsite: bool = False) -> Outcome:  # fmt: skip
    """ask_fn(bundle, note) -> the parsed answer, or None when it was not JSON. offsite: the writer is not on the
    maintainer's machines (ADR 0106), so no note quotes the game's lines and the local context limit does not apply."""
    if hand_made(out_path):
        return hand_outcome(inp.scene, out_path)
    key = cache_key(inp, digest, version)
    if out_path.is_file():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8")).get("key")
            if old in current_keys(inp, digest, version):
                drop_failed(
                    out_path
                )  # the scene is written and current: an older failed answer is stale
                return Outcome(inp.scene, "cached", "", [])
        except ValueError:
            pass  # an unreadable old file is replaced by a good answer, never trusted
    fits, tokens = budget(inp, version)
    if not fits and not offsite:
        drop_stale_failed(out_path, key)
        return Outcome(inp.scene, "skipped", f"bundle too large for num_ctx: ~{tokens} tokens", [])
    if not partial:
        return _single_call(inp, ask_fn, model, digest, cfg, cps, out_path, key, version, offsite)
    # a split scene's window or recap call (ADR 0099): its own whole-call repair, unchanged by the ADR 0096 amendment
    note, first, problems, answer, swaps, last = "", [], [], None, 0, None
    proposes = {e["id"] for e in inp.skeleton if e["type"] in PROPOSES}
    for attempt in (1, 2):
        answer, n = _cleaned(ask_fn(inp.bundle, note), inp.bundle, proposes)
        swaps += n
        last = answer if answer is not None else last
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
    if answer is None:
        # ADR 0105: the second try was not JSON, whatever the first was (ch1-s001 w5, 2026-12-11: neither was); one more
        # whole try with a plain instruction, since the alternative is a failed scene
        answer, n = _cleaned(
            ask_fn(
                inp.bundle, "your previous output was not JSON: reply with one JSON object only"
            ),
            inp.bundle,
            proposes,
        )
        swaps += n
        last = answer if answer is not None else last
        problems = (validate_answer(answer, inp.kind, inp.skeleton, inp.checks, cfg, partial=partial)
                    if answer is not None
                    else [{"path": "$", "code": "json", "message": "not JSON"}])  # fmt: skip
    hard = [p for p in problems if p["code"] not in SOFT | FLAG_AFTER_REPAIR]
    skel_ids = {e["id"] for e in inp.skeleton}
    owners = {_entry_of(p, answer, skel_ids) for p in hard} if answer is not None else {None}
    if hard and None not in owners:
        # ADR 0105: when every problem left after the repair belongs to a known entry, a window asks once for just
        # those entries, as a single-call scene does: the ids it left out (ch1-s003 w2) or got wrong (w3 importance)
        redo = [e for e in inp.skeleton if e["id"] in owners]
        if all(p["code"] == "missing" for p in hard):
            note = "answer these ids: " + ", ".join(e["id"] for e in redo)
        else:
            n_run = int(cfg["script_run_words"])
            runs = set() if offsite else script_runs(inp.checks.script, n_run)
            note = _note(hard, answer, skel_ids, runs, n_run)
        sub = {**inp.bundle, "entries": [x for x in inp.bundle["entries"] if x["id"] in owners]}
        third, n = _cleaned(ask_fn(sub, note), sub, proposes, set(owners))
        swaps += n
        if redo and isinstance(third, dict) and isinstance(third.get("entries"), list):
            pos = {e["id"]: i for i, e in enumerate(inp.skeleton)}
            extra = [e for e in third["entries"] if isinstance(e, dict) and e.get("id") in owners]
            back = {e.get("id") for e in extra}
            # an owner the third answer left out keeps its earlier copy, so a failure still hands the editor the text
            keep = [
                e
                for e in answer["entries"]
                if isinstance(e, dict) and (e.get("id") not in owners or e.get("id") not in back)
            ]
            answer = {
                **answer,
                "entries": sorted([*keep, *extra], key=lambda e: pos.get(e.get("id"), len(pos))),
            }
            last = answer
            problems = validate_answer(
                answer, inp.kind, inp.skeleton, inp.checks, cfg, partial=partial
            )
            hard = [p for p in problems if p["code"] not in SOFT | FLAG_AFTER_REPAIR]
    if hard:
        return Outcome(
            inp.scene,
            "failed",
            f"invalid after repair: {sorted({p['code'] for p in hard})}",
            first,
            swapped=swaps,
            answer=last,
            problems=problem_ids(hard, answer, {e["id"] for e in inp.skeleton}),
        )
    entries = merge_entries(inp.skeleton, answer)
    doc = scene_doc(inp, key, model, digest, version, entries, problems, cps, cfg)
    _write_atomic(out_path, doc)
    return Outcome(inp.scene, "written", f"{len(entries)} entries", first, swapped=swaps)
