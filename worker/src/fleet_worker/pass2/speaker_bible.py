"""Speaker-first bible, stage 3 (ADR 0072): one model call per speaker picks the speaker in each candidate shot and
describes them; code fixes the protagonist's label and assembles the bible-v1 document."""

import copy
import hashlib
import json
import re
import tempfile
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

from ..loop import JobFailed
from ..ollama import validate_doc
from ..packaged import load_schema
from . import evt
from .bible import BIBLE_ATTEMPTS, BibleError, bible_problems
from .bundle import Chapter, Skip, canonical, estimate, scene_shots
from .cast import cast, speaker_ids
from .config import BIBLE_VERSION, TEXT_BIBLE_VERSION
from .evt import Evt
from .frames import Frames, FramesError, frame_time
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
    staging: dict[str, dict] | None = None,
    glossary: list[dict] | None = None,
    taken: dict[tuple[str, int, int], dict] | None = None,
    looks: list[tuple[str, dict]] | None = None,
    framed: bool = False,
) -> tuple[dict, dict[str, tuple[str, int]], dict[str, str]]:
    """The model's input for one speaker: candidates c1.. with their people refs c1:1.. (pass 1 order), and
    `others`, the speakers already described ({label, full}), whom the model rules out. `staging` (from
    `stage_facts`) adds each candidate's hints from the game's event data; `glossary` (from `load_lore`) the lore.
    `taken` ((scene, shot, person) -> the entity that picked that person) marks a person already described with
    that entity's label, so "others" points at a person in the frame, not only at a description. `looks` (pass 1
    appearance of a picked person, its entity) marks a person elsewhere whose words are LOOKALIKE-similar.
    `framed` numbers the candidates' images ("frame": N), for bible-sf5.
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
            by = (taken or {}).get((c["scene"], c["shot"], n))
            if by is None and person.get("appearance"):
                # the same words elsewhere (ch1: the protagonist where only others speak); a hint, never refused
                by = next(
                    (e for a, e in looks or [] if _similar(person["appearance"], a) >= LOOKALIKE),
                    None,
                )
            if by is not None:
                people[-1]["described_as"] = by["label"]
        where[cid] = (c["scene"], c["shot"])
        cands.append({"id": cid, "setting": shot.get("setting", ""), "line": _stand_in(texts.get(c["line"], "")),
                      "people": people})  # fmt: skip
        if framed:  # the Nth image sent is this candidate's frame (ADR 0074)
            cands[-1]["frame"] = i
        scene_facts = (staging or {}).get(c["scene"])
        if scene_facts is not None:
            seen_here = scene_facts["shots"].get(c["shot"], {})
            cands[-1]["staging"] = {
                "on_stage": scene_facts["on_stage"],
                "likely": seen_here.get("likely", []),
                "possible": seen_here.get("possible", []),
                "other_actors": scene_facts["other_actors"],
            }
    doc = {
        "speaker": sid,
        "box": _stand_in(box) if box else None,
        "others": list(others or []),
        "candidates": cands,
    }
    if glossary is not None:
        doc["glossary"] = glossary
    return doc, where, owner


def load_lore(path: Path) -> list[dict]:
    """The game-derived glossary ({groups: [{id, name, looks, misread[], lookalike}]}), as the model gets it: the
    groups WITHOUT their names (a name is game text the model has no need of). Read at runtime, never committed."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"lore: cannot read {path.name} ({type(e).__name__})") from e
    groups = doc.get("groups") if isinstance(doc, dict) else None
    if not isinstance(groups, list) or not all(
        isinstance(g, dict) and isinstance(g.get("id"), (str, int)) for g in groups
    ):
        raise ValueError('lore: expected {"groups": [{"id": ..., "looks": ...}, ...]}')
    return [
        {"id": g["id"], "looks": g.get("looks", ""), "misread": list(g.get("misread", [])),
         "lookalike": bool(g.get("lookalike", False))}
        for g in groups
    ]  # fmt: skip


def stage_facts(
    ch: Chapter, evts: dict[str, Evt], shots_by_scene: dict[str, list[dict]], sids: dict[str, str]
) -> dict[str, dict]:
    """Per EVT scene, from the game's event data, in speaker ids only (never names or resource ids): who is on
    stage, how many placed models are not chapter speakers, and per shot who the camera likely or possibly shows
    (ADR 0076: a prior, not a complete list)."""
    ids = speaker_ids(ch)
    by_resource = {ids[name]: sid for name, sid in sids.items() if name in ids}
    out = {}
    for s in ch.scenes:
        e = evts.get(s["scene"])
        if e is None:
            continue
        rel = s["end"] - s["start"]
        lines = sorted(
            ({"t": x["t"] - s["start"], "end": x["end"] - s["start"]}
             for x in ch.lines if x["scene"] == s["scene"] and x["event"] == s["event"]),
            key=lambda x: x["t"],
        )  # fmt: skip
        mine = sorted(shots_by_scene[s["scene"]], key=lambda x: x["start"])
        ends = [n["start"] for n in mine[1:]] + [rel]
        seen = evt.shot_visibility(
            e, lines, [(x["shot"], x["start"], b) for x, b in zip(mine, ends, strict=True)]
        )
        shots = {}
        for shot, found in seen.items():
            shots[shot] = {lvl: sorted(by_resource[r] for r, v in found.items() if v == lvl and r in by_resource)
                           for lvl in (evt.LIKELY, evt.POSSIBLE)}  # fmt: skip
        out[s["scene"]] = {
            "on_stage": sorted(by_resource[r] for r in e.speaker_resources() if r in by_resource),
            "other_actors": sum(1 for a in e.actors if a.resource not in by_resource),
            "shots": shots,
        }
    return out


def _shape() -> dict:
    s = copy.deepcopy(load_schema(BIBLE_VERSION))
    for key in ("label", "full"):  # caps are reported by bible_problems, with messages that teach
        s["properties"][key].pop("maxLength", None)
    return s


COPY_FLOOR = 0.5  # word-level similarity to another speaker's `full` under which it is never a copy
COPY_ALONE = 0.8  # the bar when the answer picked nobody, so there is no person to compare with


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.casefold().split(), b.casefold().split()).ratio()


def copied(made: dict, entities: list[dict], picked: list[str]) -> list[dict]:
    """A description that repeats one already written for another speaker. ch1-s002 shot 5: pass 1 had the gossip
    right, yet the answer echoed the protagonist's text from `others` (0.67 similar to it, 0.25 to the person
    picked). It is copied when it is at least COPY_FLOOR similar to the other entity's `full` and closer to it than
    to the pass 1 appearance of every person it picked (`picked`): a person who really looks like the other
    speaker's card is not an echo. With nobody picked, only COPY_ALONE counts. The message names the other entity's
    id, never its text, so problem logs stay free of game-derived text."""
    out = []
    for e in entities:
        if not e["full"]:
            continue
        s = _similar(made["full"], e["full"])
        if picked:
            echo = s >= COPY_FLOOR and s > max(_similar(made["full"], a) for a in picked)
        else:
            echo = s >= COPY_ALONE
        if echo:
            msg = f"repeats {e['id']}'s description: describe the person at your picked shots"
            out.append(_p("$.full", "copied", msg))
    return out


def collapse_picks(answer: object) -> object:
    """One pick per candidate where the entries name at most one person: ch1 sf4 answered one entry per person in
    the shot, the speaker's ref and null for the rest ([c1:1, null]), or null for each ("none of these"). Those say
    one thing; two different people for one candidate are left as they are, for pick-twice. Anything not shaped like
    picks is returned unchanged, for the schema check to report."""
    if not isinstance(answer, dict) or not isinstance(answer.get("picks"), list):
        return answer
    picks = answer["picks"]
    if not all(isinstance(p, dict) and "candidate" in p for p in picks):
        return answer
    refs: dict[object, set] = {}
    for p in picks:
        refs.setdefault(p["candidate"], set())
        if p.get("ref") is not None:
            refs[p["candidate"]].add(p["ref"])
    out, done = [], set()
    for p in picks:
        cid = p["candidate"]
        named = refs[cid]
        if len(named) > 1:
            out.append(p)
        elif cid not in done:
            done.add(cid)
            out.append({**p, "ref": next(iter(named), None)})
    return {**answer, "picks": out}


LOOKALIKE = (
    0.7  # word similarity to a described person's pass 1 text that marks a look-alike (a hint only)
)


def _person(ref: str, where: dict[str, tuple[str, int]]) -> tuple[str, int, int]:
    """c3:2 -> (scene, shot, 2): the person pass 1 listed second in candidate c3's shot."""
    cid, n = ref.split(":")
    return (*where[cid], int(n))


def check_picks(
    answer: dict,
    where: dict[str, tuple[str, int]],
    owner: dict[str, str],
    taken: dict[tuple[str, int, int], dict] | None = None,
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
                    f"candidate {cid} is picked more than once: one person per candidate, the one who"
                    " speaks its line (or null)",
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
        elif ref is not None and (by := (taken or {}).get(_person(ref, where))) is not None:
            # the id only: a label is model text drawn from game footage, kept out of problem logs
            problems.append(
                _p(
                    f"$.picks[{i}].ref",
                    "pick-taken",
                    f"ref {ref} is {by['id']}, a speaker already described: pick another person or null",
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


def frame_times(ch: Chapter, entry: dict, shots_by_scene: dict[str, list[dict]]) -> list[float]:
    """One time per candidate (source seconds): the middle of the candidate line's heard time, clamped inside the
    candidate shot (a line that starts in one shot and ends in the next has a candidate in each)."""
    scenes = {s["scene"]: s for s in ch.scenes}
    lines = {(x["scene"], key_of(x["event"], x["order"])): x for x in ch.lines}
    out = []
    for c in entry["candidates"]:
        s = scenes[c["scene"]]
        mine = sorted(shots_by_scene[c["scene"]], key=lambda x: x["start"])
        i = next(n for n, x in enumerate(mine) if x["shot"] == c["shot"])
        start = s["start"] + mine[i]["start"]
        end = s["start"] + mine[i + 1]["start"] if i + 1 < len(mine) else s["end"]
        line = lines[(c["scene"], c["line"])]
        out.append(frame_time(line["t"], line["end"], start, end))
    return out


def _grab_frames(
    frames: Frames, ch: Chapter, entry: dict, shots_by_scene: dict[str, list[dict]]
) -> list[bytes]:
    """The speaker's frames, in candidate order. The files live in a temporary directory only while they are grabbed
    (removed when this returns or fails); the bytes are all that stay, in memory, until the speaker is done."""
    times = frame_times(ch, entry, shots_by_scene)
    try:
        with tempfile.TemporaryDirectory(prefix="fleet-bible-frames-") as tmp:
            return [frames.one(t, Path(tmp) / f"{n}.jpg") for n, t in enumerate(times, 1)]
    except FramesError as e:
        raise BibleError([_p("$", "input", f"frames: {e}")]) from e


def run(
    ch: Chapter,
    data: Path,
    ask_fn: Callable[[dict, str], dict],
    model: str,
    digest: str,
    cfg: dict,
    *,
    evts: dict[str, Evt] | None = None,
    lore: list[dict] | None = None,
    answers: dict | None = None,
    frames: Frames | None = None,
    version: str | None = None,
) -> dict:
    """`evts` (scene id -> parsed event file) narrows the cast and adds staging hints; `lore` (from `load_lore`) is
    the glossary; `answers`, when given, is filled with each speaker's final model answer and the problem codes of
    every attempt (keyed by entity id; it holds game-derived text, so it goes beside the draft, never in git).
    `frames` (ADR 0074) gives each candidate one image: ask_fn is then called `ask_fn(call, note, images=[jpeg, ...])`,
    the Nth image for the candidate with "frame": N. They are grabbed into a temporary directory that is removed
    before the model is asked, and never kept. `version` is the prompt version the budget counts (bible-sf5 with
    frames, else bible-sf4)."""
    version = version or (BIBLE_VERSION if frames is not None else TEXT_BIBLE_VERSION)
    entries = cast(ch, data, cfg["bible_candidates"], evts)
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
    staging = stage_facts(ch, evts, shots_by_scene, sids) if evts else None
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
    # (scene, shot, person) -> the entity that picked them; and each picked person's pass 1 words, for look-alikes
    taken: dict[tuple[str, int, int], dict] = {}
    described: list[tuple[str, dict]] = []
    for entry in order:
        eid, sp = ids[entry["speaker"]], names[entry["speaker"]]
        others = [{"label": e["label"], "full": e["full"]} for e in entities if e["seen"]]
        call, where, owner = payload(
            entry,
            shots_by_scene,
            _visible_box(sp),
            sids[entry["speaker"]],
            texts,
            others,
            staging,
            lore,
            taken,
            described,
            framed=frames is not None,
        )
        images = _grab_frames(frames, ch, entry, shots_by_scene) if frames is not None else []
        inputs.append(call)
        looks = {p["ref"]: p.get("appearance", "") for c in call["candidates"] for p in c["people"]}
        record = {
            "speaker": sids[entry["speaker"]],
            "outcome": "skipped",
            "attempts": [],
            "answer": None,
        }
        if answers is not None:
            answers[eid] = record
        skip = {"scene": entry["first"]["scene"], "entity": eid}
        note, first_codes = "", None
        problems: list[dict] = []
        for _attempt in range(BIBLE_ATTEMPTS):
            fits, tokens, room = estimate(version, call, note, len(images))
            if not fits:
                skipped.append({**skip, "reason": "too_long", "tokens": tokens, "budget": room})
                break
            try:
                raw = ask_fn(call, note, images=images) if images else ask_fn(call, note)
            except JobFailed as e:
                if not e.retryable:
                    raise
                skipped.append({**skip, "reason": e.reason})
                break
            answer = collapse_picks(raw)
            problems = (
                check_picks(answer, where, owner, taken)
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
                picked = [looks[pk["ref"]] for pk in answer["picks"] if pk["ref"] in looks]
                problems += copied(made, entities, picked)
            record["answer"] = raw  # as the model gave it; the checks saw collapse_picks(raw)
            record["attempts"].append(sorted({p["code"] for p in problems}))
            if not problems:
                record["outcome"] = "accepted"
                entities.append(made)
                for pk in answer["picks"]:
                    if pk["ref"] is not None:
                        taken[_person(pk["ref"], where)] = made
                        if looks.get(pk["ref"]):
                            described.append((looks[pk["ref"]], made))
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
