"""Speaker-first bible, stage 3 (ADR 0072): one model call per speaker picks the speaker in each candidate shot and
describes them; code fixes the protagonist's label and assembles the bible-v1 document."""

import copy
import hashlib
import re
from collections.abc import Callable
from pathlib import Path

from ..loop import JobFailed
from ..ollama import validate_doc
from ..packaged import load_schema
from .bible import BIBLE_ATTEMPTS, BibleError, bible_problems
from .bundle import Chapter, Skip, canonical, estimate, scene_shots
from .cast import cast
from .config import BIBLE_VERSION
from .rules import TOKEN_FALLBACKS, guarded_names, key_of, names_in


def _p(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


def _stand_in(text: str) -> str:
    for token, word in TOKEN_FALLBACKS.items():
        text = text.replace(token, word)
    return text


def _names_in(box: str, sp: dict) -> list[str]:
    own = [sp["speaker"], *(f.strip() for f in sp.get("forms", []) if f.strip())]
    return names_in(box, own)


def payload(
    entry: dict,
    shots_by_scene: dict[str, list[dict]],
    box: str | None,
    sid: str,
    texts: dict[str, str],
    others: list[dict] | None = None,
) -> tuple[dict, dict[str, tuple[str, int]], dict[str, str]]:
    """The model's input for one speaker: candidates c1.. with their people refs c1:1.. (pass 1 order), and
    `others`, the speakers already described ({label, full}), whom the model rules out.
    Returns (payload, candidate id -> (scene, shot), ref -> candidate id)."""
    cands, where, owner = [], {}, {}
    for i, c in enumerate(entry["candidates"], 1):
        cid = f"c{i}"
        shot = next(s for s in shots_by_scene[c["scene"]] if s["shot"] == c["shot"])
        people = []
        for n, person in enumerate(shot.get("people", []), 1):
            ref = f"{cid}:{n}"
            owner[ref] = cid
            people.append(
                {
                    "ref": ref,
                    **{k: person[k] for k in ("appearance", "position", "doing") if k in person},
                }
            )
        where[cid] = (c["scene"], c["shot"])
        cands.append({"id": cid, "setting": shot.get("setting", ""), "line": _stand_in(texts.get(c["line"], "")),
                      "people": people})  # fmt: skip
    return (
        {
            "speaker": sid,
            "box": _stand_in(box) if box else None,
            "others": list(others or []),
            "candidates": cands,
        },
        where,
        owner,
    )


def _shape() -> dict:
    s = copy.deepcopy(load_schema(BIBLE_VERSION))
    for key in ("label", "full"):  # caps are reported by bible_problems, with messages that teach
        s["properties"][key].pop("maxLength", None)
    return s


def check_picks(
    answer: dict, where: dict[str, tuple[str, int]], owner: dict[str, str]
) -> list[dict]:
    problems = [_p("$", "schema", m) for m in validate_doc(answer, _shape())]
    if problems:
        return problems
    seen: set[str] = set()
    for i, pk in enumerate(answer["picks"]):
        cid, ref = pk["candidate"], pk["ref"]
        if cid not in where:
            problems.append(_p(f"$.picks[{i}].candidate", "pick-unknown", "no such candidate"))
            continue
        if cid in seen:
            problems.append(
                _p(
                    f"$.picks[{i}].candidate",
                    "pick-twice",
                    f"candidate {cid} is picked more than once",
                )
            )
        seen.add(cid)
        if ref is not None and owner.get(ref) != cid:
            problems.append(
                _p(
                    f"$.picks[{i}].ref",
                    "ref-foreign",
                    f"ref {ref} is not a person in candidate {cid}",
                )
            )
    # A candidate left out of the picks counts as null (not seen there): it says what a null says, and on ch1 a
    # 12-candidate answer kept dropping the last few on every repair. The review page offers those shots to add.
    return problems


def _token_label(sp: dict) -> str | None:
    return TOKEN_FALLBACKS.get(sp["speaker"]) or TOKEN_FALLBACKS.get((sp.get("box") or "").strip())


def _role_label(sp: dict) -> str | None:
    box = (sp.get("box") or "").strip()
    if not re.search(r"\w", box) or "<" in box or _names_in(box, sp):
        return None
    low = box.lower()
    return low if low.startswith("the ") else f"the {low}"


def _visible_box(sp: dict) -> str | None:
    """The box the model may see: never the speaker's name or one of its forms."""
    box = (sp.get("box") or "").strip()
    return None if not box or _names_in(box, sp) else box


def run(
    ch: Chapter, data: Path, ask_fn: Callable[[dict, str], dict], model: str, digest: str, cfg: dict
) -> dict:
    entries = cast(ch, data, cfg["bible_candidates"])
    if isinstance(entries, Skip):
        raise BibleError([_p("$", "input", f"{entries.scene}: {entries.reason}")])
    shots_by_scene: dict[str, list[dict]] = {}
    for s in ch.scenes:
        got = scene_shots(data, s["scene"], s["start"])
        if isinstance(got, Skip):
            raise BibleError([_p("$", "input", f"{got.scene}: {got.reason}")])
        shots_by_scene[s["scene"]] = got
    texts = {
        key_of(r["scene"], r["order"]): r["text"] for r in ch.rows if isinstance(r.get("text"), str)
    }
    script = list(texts.values())
    names = {sp["speaker"]: sp for sp in ch.names}
    # a guarded word inside a token speaker's stand-in label leaves the guard: ch1's id "Protagonist" is in "the
    # protagonist", the label code gives that speaker. A real default name for the hero is not, and stays guarded.
    # (fleet-review's bible._guarded applies the same rule.)
    stand_ins = [fb for sp in names.values() if (fb := _token_label(sp))]
    guarded = [
        g
        for g in guarded_names(
            [r["speakerName"] for r in ch.rows if isinstance(r.get("speakerName"), str)], ch.names
        )
        if not any(names_in(fb, [g]) for fb in stand_ins)
    ]
    sids = {sp["speaker"]: f"spk-{i:02d}" for i, sp in enumerate(ch.names, 1)}
    pos = {s["scene"]: i for i, s in enumerate(ch.scenes)}
    literals = (
        list(texts)
        + [s["scene"] for s in ch.scenes]
        + list(sids.values())
        + [f"char-{n:02d}" for n in range(1, len(entries) + 1)]
    )
    entities: list[dict] = []
    skipped: list[dict] = []
    inputs = []
    # ADR 0072 amendment: the protagonist first, then the speakers with the fewest candidates (strangers, easy to
    # tell apart); companions with many shots go last, with everyone already described ruled out. Ids stay in cast
    # order, so the document reads in order of first line whatever the call order.
    ids = {e["speaker"]: f"char-{n:02d}" for n, e in enumerate(entries, 1)}
    rank = {e["speaker"]: n for n, e in enumerate(entries)}
    order = sorted(entries, key=lambda e: (_token_label(names[e["speaker"]]) is None,
                                           len(e["candidates"]), rank[e["speaker"]]))  # fmt: skip
    for entry in order:
        eid, sp = ids[entry["speaker"]], names[entry["speaker"]]
        others = [{"label": e["label"], "full": e["full"]} for e in entities if e["seen"]]
        call, where, owner = payload(
            entry, shots_by_scene, _visible_box(sp), sids[entry["speaker"]], texts, others
        )
        inputs.append(call)
        skip = {"scene": entry["first"]["scene"], "entity": eid}
        note, first_codes = "", None
        problems: list[dict] = []
        for _attempt in range(BIBLE_ATTEMPTS):
            fits, tokens, room = estimate(BIBLE_VERSION, call, note)
            if not fits:
                skipped.append({**skip, "reason": "too_long", "tokens": tokens, "budget": room})
                break
            try:
                answer = ask_fn(call, note)
            except JobFailed as e:
                if not e.retryable:
                    raise
                skipped.append({**skip, "reason": e.reason})
                break
            problems = (
                check_picks(answer, where, owner)
                if isinstance(answer, dict)
                else [_p("$", "schema", "not a JSON object")]
            )
            if not problems:
                made = _entity(eid, entry, answer, where, pos)
                token, role = _token_label(sp), _role_label(sp)
                if token is not None:  # the fallback stands even if no other label check would pass
                    made = {**made, "label": token}
                elif role is not None:
                    trial = {**made, "label": role}
                    if not bible_problems(entities + [trial], guarded, script, literals, cfg):
                        made = trial
                problems = bible_problems(entities + [made], guarded, script, literals, cfg)
            if not problems:
                entities.append(made)
                break
            first_codes = first_codes or sorted({p["code"] for p in problems})
            note = "your previous output was invalid: " + "; ".join(
                f"{p['path']} {p['code']}: {p['message']}" for p in problems[:8]
            )
        else:
            skipped.append({**skip, "reason": "invalid", "codes": sorted({p["code"] for p in problems}),
                            "first_codes": first_codes, "problems": problems[:20]})  # fmt: skip
    if entries and not entities:
        raise BibleError([_p("$", "no-answer", "no speaker answered")]
                         + [{**p, "path": f"{x['entity']} {p['path']}"} for x in skipped for p in x.get("problems", [])])  # fmt: skip
    # A skipped speaker still gets a card: blank texts the reviewer writes (they block confirm until then), no picks,
    # and its candidates to add from. The skip record stays as the reason.
    by_id = {ids[e["speaker"]]: e for e in entries}
    for s in skipped:
        entry = by_id[s["entity"]]
        entities.append({"id": s["entity"], "kind": "character", "label": "", "full": "",
                         "speaker": entry["speaker"], "first": dict(entry["first"]), "appearances": [],
                         "candidates": [{k: c[k] for k in ("scene", "shot", "line")} for c in entry["candidates"]],
                         "seen": False})  # fmt: skip
    entities.sort(key=lambda e: e["id"])
    skipped.sort(key=lambda s: s["entity"])
    return {"schema": "bible-v1", "method": "speaker-first", "chapter": ch.chapter,
            "inputs_sha256": hashlib.sha256(canonical({"speakers": inputs})).hexdigest(),
            "model": model, "model_digest": digest, "reference": None, "entities": entities,
            "skipped": skipped}  # fmt: skip


def _entity(
    eid: str,
    entry: dict,
    answer: dict,
    where: dict[str, tuple[str, int]],
    pos: dict[str, int],
) -> dict:
    picked = sorted(
        {where[p["candidate"]] for p in answer["picks"] if p["ref"] is not None},
        key=lambda w: (pos[w[0]], w[1]),
    )
    by: dict[str, list[int]] = {}
    for scene, shot in picked:
        by.setdefault(scene, []).append(shot)
    appearances = [{"scene": s, "shots": by[s]} for s in sorted(by, key=pos.__getitem__)]
    first = (
        {"scene": appearances[0]["scene"], "shot": appearances[0]["shots"][0]}
        if appearances
        else dict(entry["first"])
    )
    return {"id": eid, "kind": "character", "label": answer["label"].strip(), "full": answer["full"].strip(),
            "speaker": entry["speaker"], "first": first, "appearances": appearances,
            "candidates": [{k: c[k] for k in ("scene", "shot", "line")} for c in entry["candidates"]],
            "seen": bool(appearances)}  # fmt: skip
