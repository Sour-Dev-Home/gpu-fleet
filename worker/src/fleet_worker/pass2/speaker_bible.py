"""Speaker-first bible, stage 3 (ADR 0072): one model call per speaker picks the speaker in each candidate shot and
describes them; code fixes the protagonist's label and assembles the bible-v1 document."""

import copy
import hashlib
import json
import re
import sys
import tempfile
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

from ..loop import JobFailed
from ..ollama import validate_doc
from ..packaged import load_schema
from ..progress import progress
from . import evt
from .bible import BIBLE_ATTEMPTS, BibleError, bible_problems
from .bundle import Chapter, Skip, canonical, estimate, same_person, scene_shots, speakers_of
from .cast import cast, speaker_ids, spoken_shots, spread
from .config import BIBLE_VERSION, GEOMETRY_BIBLE_VERSION, TEXT_BIBLE_VERSION
from .evt import Evt
from .frames import Frames, FramesError, crop_rect, frame_time
from .rules import TOKEN_FALLBACKS, exact_case_forms, guarded_names, key_of, names_in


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


def _event_lines(ch: Chapter, s: dict) -> list[dict]:
    """The scene's heard lines of its own event, as seconds from the scene start (what `evt.frame_seconds` needs)."""
    return sorted(
        ({"t": x["t"] - s["start"], "end": x["end"] - s["start"]}
         for x in ch.lines if x["scene"] == s["scene"] and x["event"] == s["event"]),
        key=lambda x: x["t"],
    )  # fmt: skip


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
        lines = _event_lines(ch, s)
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


def seen_suggestions(
    ch: Chapter,
    staging: dict[str, dict],
    spoken: dict[str, set[tuple[str, int]]],
    sids: dict[str, str],
) -> dict[str, list[dict]]:
    """ADR 0097: per speaker, the confirmed EVT scenes where the event data says the camera shows them in a shot
    where they do not speak: [{scene, shots, level}] in chapter order, level "likely" when any of the shots is likely,
    else "possible". `spoken` holds every shot of each speaker's own lines (uncapped). A movie scene has no event
    data, so no suggestion; a speaker with none is left out."""
    out: dict[str, list[dict]] = {}
    for name, sid in sids.items():
        mine = []
        for s in ch.scenes:
            facts = staging.get(s["scene"])
            if s.get("kind") != "evt" or facts is None:
                continue
            likely, possible = set(), set()
            for shot, seen in facts["shots"].items():
                if (s["scene"], shot) in spoken.get(name, set()):
                    continue  # spoken wins for a shot that is both
                if sid in seen.get(evt.LIKELY, []):
                    likely.add(shot)
                elif sid in seen.get(evt.POSSIBLE, []):
                    possible.add(shot)
            if likely or possible:
                mine.append({"scene": s["scene"], "shots": sorted(likely | possible),
                             "level": evt.LIKELY if likely else evt.POSSIBLE})  # fmt: skip
        if mine:
            out[name] = mine
    return out


def chapter_seen(
    ch: Chapter, data: Path, staging: dict[str, dict], sids: dict[str, str]
) -> dict[str, list[dict]]:
    """ADR 0097: `seen_suggestions` per speaker name, as the draft run and `--seen` (`seen_beside`) both make them.
    Every shot of each speaker's own lines counts as spoken, uncapped (not bible_candidates)."""
    every = cast(ch, data, len(ch.lines) + 1)
    spoken = {e["speaker"]: {(c["scene"], c["shot"]) for c in e["candidates"]}
              for e in (every if not isinstance(every, Skip) else [])}  # fmt: skip
    for who, shots in spoken_shots(
        ch, data
    ).items():  # a line over 3+ shots also speaks in the middle ones
        spoken.setdefault(who, set()).update(shots)
    return seen_suggestions(ch, staging, spoken, sids)


def _suggested(ch: Chapter, e: dict, sugs: dict[str, list[dict]]) -> list[dict]:
    """The suggestions of every name an entity holds, as fleet-review's merge joins them: per scene the union of the
    shots, likely when either is."""
    by: dict[str, dict] = {}
    for s in (s for w in (e.get("speaker"), *e.get("also_speakers", [])) for s in sugs.get(w, [])):
        cur = by.setdefault(s["scene"], {**s, "shots": []})
        cur["shots"] = sorted({*cur["shots"], *s["shots"]})
        if s["level"] == evt.LIKELY:
            cur["level"] = evt.LIKELY
    return [by[s["scene"]] for s in ch.scenes if s["scene"] in by]


def seen_beside(
    ch: Chapter, data: Path, draft: dict, evts: dict[str, Evt]
) -> dict[str, list[dict]]:
    """ADR 0097 amendment: the suggestions a draft run with these event files would give each of `draft`'s entities,
    by entity id, without a model call and without touching the draft (`fleet-pass2 bible --seen`)."""
    shots_by_scene: dict[str, list[dict]] = {}
    for s in ch.scenes:
        got = scene_shots(data, s["scene"], s["start"])
        if isinstance(got, Skip):
            raise BibleError([_p("$", "input", f"{got.scene}: {got.reason}")])
        shots_by_scene[s["scene"]] = got
    *_, sids, _, _ = _text_rules(ch, len(draft["entities"]))
    staging = stage_facts(ch, evts, shots_by_scene, sids) if evts else None
    sugs = chapter_seen(ch, data, staging, sids) if staging else {}
    return {e["id"]: mine for e in draft["entities"] if (mine := _suggested(ch, e, sugs))}


def _shape() -> dict:
    s = copy.deepcopy(load_schema(BIBLE_VERSION))
    for key in ("label", "full"):  # caps are reported by bible_problems, with messages that teach
        s["properties"][key].pop("maxLength", None)
    return s


COPY_FLOOR = 0.5  # word-level similarity to another speaker's `full` under which it is never a copy
COPY_ALONE = 0.8  # the bar when the answer picked nobody, so there is no person to compare with


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.casefold().split(), b.casefold().split()).ratio()


def copied(
    made: dict, entities: list[dict], picked: list[str], located: bool = False
) -> list[dict]:
    """A description that repeats one already written for another speaker. ch1-s002 shot 5: pass 1 had the gossip
    right, yet the answer echoed the protagonist's text from `others` (0.67 similar to it, 0.25 to the person
    picked). It is copied when it is at least COPY_FLOOR similar to the other entity's `full` and closer to it than
    to the pass 1 appearance of every person it picked (`picked`): a person who really looks like the other
    speaker's card is not an echo. With nobody picked, only COPY_ALONE counts. The message names the other entity's
    id, never its text, so problem logs stay free of game-derived text. A `located` speaker (geometry or placed: code
    chose the person, the model saw a crop of that one person) has no pick to compare with, so only COPY_ALONE counts
    whatever `picked` holds: wording varies between runs and the 0.5 floor flagged a different man's text (ADR 0074)."""
    out = []
    for e in entities:
        if not e["full"]:
            continue
        s = _similar(made["full"], e["full"])
        if picked and not located:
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


Box = tuple[float, float, float, float]


def geometry_boxes(
    ch: Chapter,
    entry: dict,
    shots_by_scene: dict[str, list[dict]],
    evts: dict[str, Evt] | None,
) -> list[Box | None]:
    """Per candidate, in order: the speaker's own screen box from the game's camera and actor data (ADR 0074
    amendment), or None. The time is the frame's (the line's middle, clamped into the shot), as seconds from the scene
    start, which is the timebase `evt.frame_seconds` gives camera commands. Only EVT scenes whose person models include
    the speaker's resource id have boxes."""
    res = speaker_ids(ch).get(entry["speaker"])
    times = frame_times(ch, entry, shots_by_scene)
    scenes = {s["scene"]: s for s in ch.scenes}
    seconds: dict[str, Callable[[int], float]] = {}
    out: list[Box | None] = []
    for c, t in zip(entry["candidates"], times, strict=True):
        e = (evts or {}).get(c["scene"])
        if e is None or res is None:
            out.append(None)
            continue
        s = scenes[c["scene"]]
        if c["scene"] not in seconds:
            seconds[c["scene"]] = evt.frame_seconds(e, _event_lines(ch, s))
        out.append(evt.speaker_box(e, seconds[c["scene"]], t - s["start"], res))
    return out


# the words pass 1 uses for where a person stands, by third of the frame
_SIDES = {"left": ("left",), "centre": ("centre", "center", "middle"), "right": ("right",)}


def people_at(people: list[dict], box: Box) -> list[str]:
    """The pass 1 appearance of the person standing where the box is (its centre's third of the frame, read from
    pass 1's `position` words), as a one-item list; empty when none or more than one person's position says so (the
    copy rule then takes its 0.8 bar)."""
    x = (box[0] + box[2]) / 2
    side = "left" if x < 1 / 3 else "right" if x > 2 / 3 else "centre"
    found = [
        p["appearance"]
        for p in people
        if p.get("appearance")
        and any(w in str(p.get("position", "")).casefold() for w in _SIDES[side])
    ]
    return found if len(found) == 1 else []


def _grab_crops(
    frames: Frames,
    ch: Chapter,
    entry: dict,
    shots_by_scene: dict[str, list[dict]],
    boxes: list[Box | None],
    times: list[float] | None = None,
) -> list[bytes]:
    """One crop per geometry candidate, in candidate order, from the same temporary directory discipline as
    `_grab_frames`: removed when this returns or fails; the bytes alone stay in memory until the speaker is done.
    `times` (one per candidate) overrides `frame_times`."""
    times = times if times is not None else frame_times(ch, entry, shots_by_scene)
    try:
        with tempfile.TemporaryDirectory(prefix="fleet-bible-frames-") as tmp:
            return [
                frames.crop(t, crop_rect(b), Path(tmp) / f"{n}.jpg")
                for n, (t, b) in enumerate(
                    ((t, b) for t, b in zip(times, boxes, strict=True) if b), 1
                )
            ]
    except FramesError as e:
        raise BibleError([_p("$", "input", f"frames: {e}")]) from e


def _shape6() -> dict:
    s = copy.deepcopy(load_schema(GEOMETRY_BIBLE_VERSION))
    for key in ("label", "full"):  # caps are reported by bible_problems, with messages that teach
        s["properties"][key].pop("maxLength", None)
    return s


def _fixed_label(made, sp, entities, guarded, script, literals, cfg, exact=()) -> dict:
    """The label code fixes: a token speaker's stand-in (it stands even if no other label check would pass), else the
    speaker's role box when it passes the text rules."""
    token, role = _token_label(sp), _role_label(sp)
    if token is not None:
        return {**made, "label": token}
    if role is not None:
        trial = {**made, "label": role}
        if not bible_problems(entities + [trial], guarded, script, literals, cfg, exact):
            return trial
    return made


def _text_rules(ch: Chapter, n_entities: int):
    """What the text checks need, shared by `run` and `describe_placed`: the script's lines by key and as a list, the
    speakers by id, the guarded names, the spk-NN ids and the scaffolding literals."""
    texts = {
        key_of(r["scene"], r["order"]): r["text"] for r in ch.rows if isinstance(r.get("text"), str)
    }
    script = list(texts.values())
    names = {sp["speaker"]: sp for sp in ch.names}
    # guarded_names already leaves out a word inside a token speaker's stand-in label (ADR 0085 amendment
    # 2026-12-08): ch1's id "Protagonist" is in "the protagonist", the label code gives that speaker.
    exact = exact_case_forms(ch.names)  # ADR 0086: names that are also ordinary words
    guarded = guarded_names(
        [r["speakerName"] for r in ch.rows if isinstance(r.get("speakerName"), str)],
        ch.names,
        ch.roles,
    )
    sids = {sp["speaker"]: f"spk-{i:02d}" for i, sp in enumerate(ch.names, 1)}
    literals = (
        list(texts)
        + [s["scene"] for s in ch.scenes]
        + list(sids.values())
        + [f"char-{n:02d}" for n in range(1, n_entities + 1)]
    )
    return texts, script, names, guarded, sids, literals, exact


def carried(ch: Chapter, speaker: str) -> tuple[str, dict] | None:
    """(chapter, entity) of the nearest earlier chapter whose confirmed bible describes this speaker (ADR 0075)."""
    who = same_person(ch, {speaker.casefold()})
    for chapter, entities in reversed(ch.earlier):
        for e in entities:
            if speakers_of(e) & who and e["label"].strip() and e["full"].strip():
                return chapter, e
    return None


def _carry(
    ch: Chapter,
    data: Path,
    entries: list[dict],
    cfg: dict,
    shots_by_scene: dict[str, list[dict]],
    evts: dict[str, Evt] | None,
    check: Callable[[list[dict]], list[dict]],
) -> list[tuple[str, dict]]:
    """ADR 0075: (chapter it came from, entity) for each character of this cast an earlier chapter confirmed, with
    that text and no model call. Names merged there stay one entity. The shots are code's proposal for the reviewer to
    keep or drop: in each scene, where the event data locates the speaker, else where their lines are heard. Text that breaks this
    chapter's rules (`check`) is left out, so those speakers are described like new ones."""
    known = {e["speaker"]: c for e in entries if (c := carried(ch, e["speaker"])) is not None}
    if not known:
        return []
    # every shot is looked at before the limit, so it never drops a scene or the shots that were located
    wide = cast(ch, data, 2 * len(ch.lines) + 1, evts)
    limit = max(cfg["bible_candidates"], len(ch.scenes))
    if isinstance(wide, Skip):  # `run` has read the same shots already
        return []
    pos = {s["scene"]: i for i, s in enumerate(ch.scenes)}
    names = {sp["speaker"]: sp for sp in ch.names}
    number = {e["speaker"]: n for n, e in enumerate(entries, 1)}
    out: list[tuple[str, dict]] = []
    done: set[str] = set()
    for speaker, (origin, old) in known.items():
        if speaker in done:
            continue
        group = [e for e in wide if e["speaker"] in known and known[e["speaker"]][1] is old]
        # the name the earlier card is linked to leads; the others are the ones merged into it
        group.sort(key=lambda e: e["speaker"].casefold() != (old.get("speaker") or "").casefold())
        done |= {e["speaker"] for e in group}
        boxes = [geometry_boxes(ch, e, shots_by_scene, evts) for e in group]
        pairs = [x for e, b in zip(group, boxes, strict=True) for x in zip(e["candidates"], b, strict=True)]  # fmt: skip
        located = {c["scene"] for c, box in pairs if box}
        at = [c for c, box in pairs if box or c["scene"] not in located]
        scenes = list(pos)
        # merged names can speak in one shot: it counts once
        every, at = (list({(c["scene"], c["shot"]): c for c in cs}.values()) for cs in ([c for c, _ in pairs], at))  # fmt: skip
        at = spread(at, scenes, limit)
        shots = {(c["scene"], c["shot"]): c for c in [*spread(every, scenes, limit), *at]}
        lead = group[0]["speaker"]
        entry = {**group[0], "candidates": [shots[k] for k in sorted(shots, key=lambda k: (pos[k[0]], k[1]))]}  # fmt: skip
        text = {"label": _token_label(names[lead]) or old["label"], "full": old["full"]}
        made = _entity(f"char-{number[lead]:02d}", entry, text, {}, pos, [(c["scene"], c["shot"]) for c in at])  # fmt: skip
        if len(group) > 1:
            made["also_speakers"] = sorted(e["speaker"] for e in group[1:])
        if problems := check([e for _, e in out] + [made]):
            codes = ", ".join(sorted({p["code"] for p in problems}))  # codes only, never the text
            print(f"{made['id']}: not carried from {origin}: {codes}", file=sys.stderr)
        else:
            out.append((origin, made))
    return out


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
    pick: bool = False,
) -> dict:
    """`pick` keeps the bible-sf5 frame-only pick for a speaker code cannot locate (ADR 0080 retired it as the
    default: with frames, such a speaker gets a "place me" card, `needs_place`, and no model call).
    `evts` (scene id -> parsed event file) narrows the cast and adds staging hints; `lore` (from `load_lore`) is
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
    texts, script, names, guarded, sids, literals, exact = _text_rules(ch, len(entries))
    staging = stage_facts(ch, evts, shots_by_scene, sids) if evts else None
    pos = {s["scene"]: i for i, s in enumerate(ch.scenes)}
    entities: list[dict] = []
    place_cards: list[
        dict
    ] = []  # ADR 0080: speakers code could not locate, left for the reviewer to place
    skipped: list[dict] = []
    inputs = []
    # ADR 0072 amendment: the protagonist first, then the speakers with the fewest candidates (strangers, easy to
    # tell apart); companions with many shots go last, with everyone already described ruled out. Ids stay in cast
    # order, so the document reads in order of first line whatever the call order.
    ids = {e["speaker"]: f"char-{n:02d}" for n, e in enumerate(entries, 1)}
    rank = {e["speaker"]: n for n, e in enumerate(entries)}
    # ADR 0075: the characters an earlier chapter confirmed come first, so every call below rules them out
    for origin, made in _carry(
        ch, data, entries, cfg, shots_by_scene, evts,
        lambda es: bible_problems(es, guarded, script, literals, cfg, exact),
    ):  # fmt: skip
        entities.append(made)
        inputs.append({k: made[k] for k in ("speaker", "also_speakers", "label", "full") if k in made})  # fmt: skip
        inputs[-1]["speaker"] = sids[made["speaker"]]
        if answers is not None:
            answers[made["id"]] = {"speaker": sids[made["speaker"]], "outcome": "carried", "from": origin,
                                   "attempts": [], "answer": None}  # fmt: skip
    kept = {w for e in entities for w in (e["speaker"], *e.get("also_speakers", []))}
    order = sorted((e for e in entries if e["speaker"] not in kept),
                   key=lambda e: (_token_label(names[e["speaker"]]) is None, len(e["candidates"]), rank[e["speaker"]]))  # fmt: skip
    # (scene, shot, person) -> the entity that picked them; and each picked person's pass 1 words, for look-alikes
    taken: dict[tuple[str, int, int], dict] = {}
    described: list[tuple[str, dict]] = []
    for number, entry in enumerate(order, len(kept)):
        progress("bible", number, len(entries), ids[entry["speaker"]])
        eid, sp = ids[entry["speaker"]], names[entry["speaker"]]
        others = [{"label": e["label"], "full": e["full"]} for e in entities if e["seen"]]
        boxes = geometry_boxes(ch, entry, shots_by_scene, evts) if frames is not None else []
        geo = any(boxes)
        if frames is not None and not geo and not pick:
            # ADR 0080: code could not locate this speaker, so the model does not pick: a "place me" card the
            # reviewer clicks, and `fleet-pass2 bible --placed` describes
            inputs.append({"speaker": sids[entry["speaker"]], "needs_place": True})
            if answers is not None:
                answers[eid] = {"speaker": sids[entry["speaker"]], "outcome": "needs_place",
                                "attempts": [], "answer": None}  # fmt: skip
            shots = [(c["scene"], c["shot"]) for c in entry["candidates"]]
            card = _entity(eid, entry, {"label": "", "full": ""}, {}, pos, shots)
            # final review I1: each candidate carries the time `describe_placed` crops at, so the page shows the
            # reviewer that very frame to click (not the shot's start, which can be another moment or shot)
            for c, t in zip(
                card["candidates"], frame_times(ch, entry, shots_by_scene), strict=True
            ):
                c["t"] = t
            place_cards.append({**card, "needs_place": True})
            continue
        ver = GEOMETRY_BIBLE_VERSION if geo else version
        if geo:  # code located the speaker; the model only describes the crops (ADR 0074 amendment)
            hits = [c for c, b in zip(entry["candidates"], boxes, strict=True) if b]
            where = {f"c{n}": (c["scene"], c["shot"]) for n, c in enumerate(hits, 1)}
            owner: dict[str, str] = {}
            shown = _visible_box(sp)
            call = {"speaker": sids[entry["speaker"]], "box": _stand_in(shown) if shown else None,
                    "others": others, "crops": len(hits)}  # fmt: skip
            if lore is not None:
                call["glossary"] = lore
            images = _grab_crops(frames, ch, entry, shots_by_scene, boxes)  # type: ignore[arg-type]
            looks = {}
            geo_picked = [
                a
                for c, b in zip(entry["candidates"], boxes, strict=True)
                if b
                for a in people_at(
                    next(s for s in shots_by_scene[c["scene"]] if s["shot"] == c["shot"]).get(
                        "people", []
                    ),
                    b,
                )
            ]
        else:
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
            looks = {
                p["ref"]: p.get("appearance", "") for c in call["candidates"] for p in c["people"]
            }
            geo_picked = []
        inputs.append(call)
        record = {
            "speaker": sids[entry["speaker"]],
            "outcome": "skipped",
            "attempts": [],
            "answer": None,
        }
        if geo:
            record["via"] = "geometry"
        if answers is not None:
            answers[eid] = record
        skip = {"scene": entry["first"]["scene"], "entity": eid}
        note, first_codes = "", None
        problems: list[dict] = []
        for _attempt in range(BIBLE_ATTEMPTS):
            fits, tokens, room = estimate(ver, call, note, len(images))
            if not fits:
                skipped.append({**skip, "reason": "too_long", "tokens": tokens, "budget": room})
                break
            try:
                if geo:
                    raw = ask_fn(call, note, images=images, version=ver)  # type: ignore[call-arg]
                else:
                    raw = ask_fn(call, note, images=images) if images else ask_fn(call, note)
            except JobFailed as e:
                if not e.retryable:
                    raise
                skipped.append({**skip, "reason": e.reason})
                break
            if geo:
                # the picks are code's: every geometry candidate, no person ref, marked so (answers file)
                problems = (
                    [_p("$", "schema", m) for m in validate_doc(raw, _shape6())]
                    if isinstance(raw, dict)
                    else [_p("$", "schema", "not a JSON object")]
                )
                answer = (
                    {
                        "picks": [
                            {"candidate": cid, "ref": None, "via": "geometry"} for cid in where
                        ],
                        **raw,
                    }
                    if not problems
                    else raw
                )
            else:
                answer = collapse_picks(raw)
                problems = (
                    check_picks(answer, where, owner, taken)
                    if isinstance(answer, dict)
                    else [_p("$", "schema", "not a JSON object")]
                )
            if not problems:
                made = _entity(
                    eid, entry, answer, where, pos, list(where.values()) if geo else None
                )
                made = _fixed_label(made, sp, entities, guarded, script, literals, cfg, exact)
                problems = bible_problems(entities + [made], guarded, script, literals, cfg, exact)
                picked = geo_picked or [
                    looks[pk["ref"]] for pk in answer["picks"] if pk["ref"] in looks
                ]
                problems += copied(made, entities, picked, located=bool(geo))
            # as the model gave it (the checks saw collapse_picks(raw)); a geometry answer carries code's picks
            record["answer"] = (
                answer if geo and isinstance(answer, dict) and "picks" in answer else raw
            )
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
    progress("bible", len(entries), len(entries))
    if entries and not entities and not place_cards:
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
    entities.extend(place_cards)
    if staging:  # ADR 0097: where the event data says each speaker is seen silent, for the reviewer to confirm
        sugs = chapter_seen(ch, data, staging, sids)
        for e in entities:
            if mine := _suggested(ch, e, sugs):
                e["seen_suggestions"] = mine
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
    shots: list[tuple[str, int]] | None = None,
) -> dict:
    """`shots` (geometry speakers) are the appearances as code found them; else the shots of the model's picks."""
    picked = sorted(
        set(shots)
        if shots is not None
        else {where[p["candidate"]] for p in answer["picks"] if p["ref"] is not None},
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


# ADR 0080: the box around a reviewer's click, as shares of the frame (a person standing is taller than wide); the
# click is its centre, shifted back inside the frame at the edges. `crop_rect` then adds its usual margin.
PLACE_BOX_W, PLACE_BOX_H = 0.30, 0.70


def place_box(x: float, y: float) -> Box:
    x0 = min(max(x - PLACE_BOX_W / 2, 0.0), 1 - PLACE_BOX_W)
    y0 = min(max(y - PLACE_BOX_H / 2, 0.0), 1 - PLACE_BOX_H)
    return (x0, y0, x0 + PLACE_BOX_W, y0 + PLACE_BOX_H)


def _good_place(pl: object) -> bool:
    """A click as fleet-review writes it: scene, shot and x, y in 0..1 (the places file is read from disk, so it is
    checked, not trusted)."""
    if not isinstance(pl, dict):
        return False
    xy = (pl.get("x"), pl.get("y"))
    return (
        isinstance(pl.get("scene"), str)
        and isinstance(pl.get("shot"), int)
        and not isinstance(pl.get("shot"), bool)
        and all(isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= 1 for v in xy)
    )


def describe_placed(
    ch: Chapter,
    data: Path,
    draft: dict,
    places: dict[str, dict],
    ask_fn: Callable[..., dict],
    cfg: dict,
    frames: Frames,
    *,
    lore: list[dict] | None = None,
    answers: dict | None = None,
) -> tuple[dict[str, dict], list[dict]]:
    """ADR 0080: describe the speakers the reviewer placed (`places`: entity id -> {scene, shot, x, y}). One crop
    around each click goes through the bible-sf6 describe path, with its schema, text checks and repair attempts.
    Returns ({id: {scene, shot, x, y, box, label, full}}, skipped). The draft is only read."""
    shots_by_scene: dict[str, list[dict]] = {}
    for s in ch.scenes:
        got = scene_shots(data, s["scene"], s["start"])
        if isinstance(got, Skip):
            raise BibleError([_p("$", "input", f"{got.scene}: {got.reason}")])
        shots_by_scene[s["scene"]] = got
    _, script, names, guarded, sids, literals, exact = _text_rules(ch, len(draft["entities"]))
    done = [e for e in draft["entities"] if not e.get("needs_place") and e["label"] and e["full"]]
    by_id = {e["id"]: e for e in draft["entities"]}
    out: dict[str, dict] = {}
    skipped: list[dict] = []
    for eid in sorted(places):
        pl, ent = places[eid], by_id.get(eid)
        skip = {"entity": eid}
        if not _good_place(pl):
            skipped.append({**skip, "reason": "bad-place"})
            continue
        cand = next(
            (
                c
                for c in (ent or {}).get("candidates", [])
                if (c["scene"], c["shot"]) == (pl["scene"], pl["shot"])
            ),
            None,
        )
        if (
            ent is None
            or not ent.get("needs_place")
            or cand is None
            or ent.get("speaker") not in names
        ):
            skipped.append({**skip, "reason": "not-placeable"})
            continue
        sp, box = names[ent["speaker"]], place_box(pl["x"], pl["y"])
        shown = _visible_box(sp)
        others = [{"label": e["label"], "full": e["full"]} for e in done if e.get("seen")]
        call: dict = {"speaker": sids[ent["speaker"]], "box": _stand_in(shown) if shown else None,
                      "others": others, "crops": 1}  # fmt: skip
        if lore is not None:
            call["glossary"] = lore
        one = {**ent, "candidates": [cand]}
        at = cand.get("t")
        # final review I1: crop the frame the page showed for the click (the draft's time for it); a draft made
        # before candidates carried their time falls back to computing it the same way
        good = isinstance(at, int | float) and not isinstance(at, bool)
        images = _grab_crops(
            frames, ch, one, shots_by_scene, [box], times=[float(at)] if good else None
        )
        picked = people_at(
            next(s for s in shots_by_scene[cand["scene"]] if s["shot"] == cand["shot"]).get(
                "people", []
            ),
            box,
        )
        record = {"speaker": call["speaker"], "outcome": "skipped", "via": "placed", "attempts": [],
                  "answer": None}  # fmt: skip
        if answers is not None:
            answers[eid] = record
        note, problems = "", []
        for _attempt in range(BIBLE_ATTEMPTS):
            fits, tokens, room = estimate(GEOMETRY_BIBLE_VERSION, call, note, 1)
            if not fits:
                skipped.append({**skip, "reason": "too_long", "tokens": tokens, "budget": room})
                break
            try:
                raw = ask_fn(call, note, images=images, version=GEOMETRY_BIBLE_VERSION)
            except JobFailed as e:
                if not e.retryable:
                    raise
                skipped.append({**skip, "reason": e.reason})
                break
            problems = (
                [_p("$", "schema", m) for m in validate_doc(raw, _shape6())]
                if isinstance(raw, dict)
                else [_p("$", "schema", "not a JSON object")]
            )
            record["answer"] = raw
            if not problems:
                made = {"id": eid, "kind": "character", "label": raw["label"].strip(),
                        "full": raw["full"].strip(), "speaker": ent["speaker"]}  # fmt: skip
                made = _fixed_label(made, sp, done, guarded, script, literals, cfg, exact)
                problems = bible_problems(done + [made], guarded, script, literals, cfg, exact)
                problems += copied(made, done, picked, located=True)
            record["attempts"].append(sorted({p["code"] for p in problems}))
            if not problems:
                record["outcome"] = "accepted"
                done.append({**made, "seen": True})
                out[eid] = {"scene": pl["scene"], "shot": pl["shot"], "x": pl["x"], "y": pl["y"],
                            "box": list(box), "label": made["label"], "full": made["full"]}  # fmt: skip
                break
            note = "your previous output was invalid: " + "; ".join(
                f"{p['path']} {p['code']}: {p['message']}" for p in problems[:8]
            )
        else:
            skipped.append(
                {**skip, "reason": "invalid", "codes": sorted({p["code"] for p in problems})}
            )
    return out, skipped
