"""The scene bundle (spec section 2), the scene's checks and its cache key, built by code from the footage folder.
Everything here is derived data (dialogue, names, the bible): it stays on the maintainer's backends (ADR 0067),
except that the Sonnet writer sends one scene's bundle to Anthropic without the game's lines (ADR 0106)."""

import csv
import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from itertools import combinations
from pathlib import Path

from ..dedupe import dedupe
from .config import MAX_NUM_CTX, OPTIONS
from .llm import content_of
from .rules import (
    Checks,
    anchor_of,
    box_text,
    exact_case_forms,
    guarded_names,
    has_run,
    key_of,
    merge_shots,
    occurrences,
    script_runs,
    shown_by,  # fmt: skip
    words,
)
from .skeleton import build_skeleton

CONFIDENCE = ("low", "medium", "high")
CHARS_PER_TOKEN_FLOOR = (
    3  # a conservative estimate: English JSON is ~4 characters per token; 3 over-counts
)


# What one frame may cost in prompt tokens (ADR 0074). MEASURED on ch1 with qwen3-vl:8b-instruct at 448 px: 1 image =
# 2865 prompt tokens, 4 = 7377, 12 = 19446, a slope of about 1500 per image (the server enlarges small images).
IMAGE_TOKENS = 1500

# ADR 0151: a line matched this well is real wherever it falls (fleet_review.lines.STRONG); a weaker one outside its
# scene's borders is left out of the timing. EPS: a time this close to a border is on it (fleet_review.state.EPS).
STRONG = 0.8
EPS = 0.0005


def timed_lines(ch: "Chapter", s: dict) -> list[dict]:
    """The lines.json entries pass 2 times scene `s` (a borders.confirmed.json entry) by: every line with a time,
    less the weak ones that are not wholly inside the borders."""

    def keep(x: dict) -> bool:
        if x.get("t") is None or x.get("end") is None:
            return False  # no time to place it at
        inside = x["t"] >= s["start"] - EPS and x["end"] <= s["end"] + EPS
        return inside or x.get("score", 1.0) >= STRONG

    return [x for x in ch.lines if x["scene"] == s["scene"] and keep(x)]


class ChapterError(Exception):
    """An input the whole chapter needs is missing: no scene runs (spec section 2)."""


@dataclass(frozen=True)
class Skip:
    scene: str
    reason: str


@dataclass(frozen=True)
class Chapter:
    chapter: str
    scenes: list[dict]  # borders.confirmed.json's scenes, in time order
    lines: list[dict]
    lines_sha256: str
    rows: list[dict]  # script-table rows of the chapter's events
    names: list[dict]
    names_sha256: str
    bible: list[dict]
    bible_sha256: str
    boxes: dict | None  # key -> (box_open, box_close), from a boxes.json that matches lines.json
    choices: dict  # scene -> {"keys": [typed event:order strings], "none": bool}, from fleet-review's choices.json
    roles: list[str] = field(default_factory=list)  # names.json's roles (ADR 0070): not guarded
    # ADR 0090 leftover scenes (no event): kept out of `scenes`, which every pass 2 and bible step reads as
    # in-engine or movie scenes; `fleet-pass2 run` names each one as skipped until pass 2 describes leftovers
    leftovers: list[str] = field(default_factory=list)
    # ADR 0075: (chapter, entities) of every earlier chapter's confirmed bible, the nearest chapter last
    earlier: list[tuple[str, list[dict]]] = field(default_factory=list)
    # ADR 0150 "Don't describe": the scenes borders.confirmed.json lists as dropped, id -> start; no card is written
    # for them
    dropped: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class SceneInput:
    scene: str
    kind: str
    bundle: dict  # what the model reads
    skeleton: list[dict]  # every entry with its code fields
    checks: Checks
    flags: list[dict]
    first_line_at: float | None
    names_sha256: str
    bible_sha256: str
    caps: dict  # the config's length caps the answer is validated against (they decide the checks)
    # ADR 0151: the input with every line placed, as built before weak lines were left out; None: none was
    every_line: "SceneInput | None" = None


def canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _doc(raw: bytes, name: str, *keys: str):
    """Parse a chapter file; a bad file raises a ChapterError naming it, never its content."""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):  # JSONDecodeError, UnicodeDecodeError, or nested too deep
        raise ChapterError(f"{name} is not valid JSON") from None
    for k in keys:
        if not isinstance(doc, dict) or k not in doc:
            raise ChapterError(f"{name} has no '{k}'")
        doc = doc[k]
    return doc


_SPEAKER_KEYS = {"speaker", "box", "forms", "shown_from"}


def _names(raw: bytes) -> list[dict]:
    """names.json's speakers, checked with fleet-review's rules (listen.read_names, final review M3): {chapter,
    speakers: [{speaker, box, forms, shown_from: {scene, order} | null}]}, no blank speaker or form (a blank guarded
    name would match every text). Messages name the file, never its content."""
    doc = _doc(raw, "names.json")
    speakers = (
        doc["speakers"]
        if isinstance(doc, dict)
        and set(doc) in ({"chapter", "speakers"}, {"chapter", "speakers", "roles"})
        else None
    )
    if not isinstance(speakers, list):
        raise ChapterError("names.json is {chapter, speakers}")
    for sp in speakers:
        at = sp.get("shown_from") if isinstance(sp, dict) else None
        ok = (
            isinstance(sp, dict)
            # exact_case (ADR 0086) is written only when true; a marked name is matched in its exact spelling
            and (set(sp) == _SPEAKER_KEYS or (set(sp) == _SPEAKER_KEYS | {"exact_case"} and sp["exact_case"] is True))
            and isinstance(sp["speaker"], str)
            and sp["speaker"].strip() != ""
            and isinstance(sp["box"], str)
            and isinstance(sp["forms"], list)
            and all(isinstance(f, str) and f.strip() != "" for f in sp["forms"])
            and (at is None or (isinstance(at, dict) and set(at) == {"scene", "order"}
                                and isinstance(at["scene"], str) and isinstance(at["order"], int)))
        )  # fmt: skip
        if not ok:
            raise ChapterError(
                "names.json: a speaker is {speaker, box, forms, shown_from: {scene, order} or null}"
            )
    roles = doc.get("roles", [])
    if not (
        isinstance(roles, list)
        and all(isinstance(r, str) and any(r == sp["speaker"] for sp in speakers) for r in roles)
    ):
        raise ChapterError("names.json: roles must be speakers of names.json")
    return speakers


def _checked_bible(entities):
    """bible.json's entities (ADR 0097): an appearance's `via` is "spoken" or "seen" (missing reads as spoken); any
    other value is refused, naming the entity, rather than read as seen."""
    for e in entities if isinstance(entities, list) else []:
        for a in e.get("appearances", []) if isinstance(e, dict) else []:
            if not isinstance(a, dict) or a.get("via", "spoken") not in ("spoken", "seen"):
                raise ChapterError(
                    f"bible.json: {e.get('id')}: an appearance is not an object with via spoken or seen"
                )
    return entities


def _roles(raw: bytes) -> list[str]:
    """names.json's roles (ADR 0070), checked by _names: speakers whose box shows a role from line 1."""
    return list(_doc(raw, "names.json").get("roles", []))


def _confirmed_bible(ch: Path) -> bytes | None:
    """bible.json's bytes, if it is confirmed: it records the sha256 of the draft it was confirmed from, and a newer
    bible.draft.json (one re-drafted after the confirmation) makes it stale. No draft file: the bible stands alone."""
    raw = _bytes(ch / "bible.json")
    if raw is None:
        return None
    draft = _bytes(ch / "bible.draft.json")
    if draft is not None:
        _doc(draft, "bible.draft.json")
        stamp = _doc(raw, "bible.json")
        if (
            not isinstance(stamp, dict)
            or stamp.get("draft_sha256") != hashlib.sha256(draft).hexdigest()
        ):
            return None
    return raw


_CHAPTER = re.compile(r"ch([0-9]+)")


def _shaped(entities) -> list[dict]:
    """The fields another chapter reads from a confirmed bible, checked: the file can be edited by hand."""

    def good(e) -> bool:
        return (
            isinstance(e, dict)
            and all(isinstance(e.get(k), str) for k in ("label", "full"))
            and isinstance(e.get("speaker"), str | None)
            and isinstance(e.get("appearances"), list)
            and isinstance(also := e.get("also_speakers", []), list)
            and all(isinstance(s, str) for s in also)
        )

    if not isinstance(entities, list) or not all(good(e) for e in entities):
        raise ChapterError("bible.json: an entity is not the expected shape")
    return entities


def _earlier(data: Path, chapter: str) -> list[tuple[str, list[dict]]]:
    """The confirmed bibles of the chapters before this one, in chapter order (ADR 0075). A chapter with no confirmed
    bible is left out; a damaged one is an error that names it, never a character introduced twice in silence."""
    here = _CHAPTER.fullmatch(chapter)
    if here is None:
        return []
    found = []
    for p in data.iterdir():
        m = _CHAPTER.fullmatch(p.name)
        if m is None or int(m[1]) >= int(here[1]):
            continue
        try:
            raw = _bytes(p / "bible.json")
            if raw is None:
                continue
            entities = _checked_bible(_shaped(_doc(raw, "bible.json", "entities")))
            if _confirmed_bible(p) is not None:
                found.append((int(m[1]), p.name, entities))
        except ChapterError as e:
            raise ChapterError(f"{p.name}: {e}") from None
    return [(name, entities) for _, name, entities in sorted(found, key=lambda x: x[0])]


def speakers_of(b: dict) -> set[str]:
    """Every script name a bible entity answers to, case-folded: its speaker and the ones a merge added."""
    return {s.casefold() for s in [b.get("speaker"), *b.get("also_speakers", [])] if s}


def same_person(ch: Chapter, who: set[str]) -> set[str]:
    """`who` and every script name an earlier chapter's review merged with them. For any two names the nearest chapter
    that shows both decides: one card is one person, two cards (a split) are two. Merges then chain (a = b, b = c),
    the newest first, and never join two names that were split."""
    merged: list[tuple[str, str]] = []
    split: set[tuple[str, str]] = set()
    settled: set[tuple[str, str]] = set()
    for _, entities in reversed(ch.earlier):
        cards = [speakers_of(e) for e in entities]
        for pair in combinations(sorted(set().union(*cards)), 2):
            if pair in settled:
                continue
            settled.add(pair)
            if any(c.issuperset(pair) for c in cards):
                merged.append(pair)
            else:
                split.add(pair)
    group: dict[str, set[str]] = {}
    for a, b in merged:
        both = group.get(a, {a}) | group.get(b, {b})
        if split.isdisjoint(combinations(sorted(both), 2)):
            group.update(dict.fromkeys(both, both))
    return set(who).union(*(group.get(w, {w}) for w in who))


def introduced(ch: Chapter, b: dict) -> bool:
    """The player already knows this look (ADR 0075): the nearest earlier chapter that showed the character has the
    same description. One edited since, such as for a new costume or back to an old one, is introduced again."""
    who = same_person(ch, speakers_of(b))
    for _, entities in reversed(ch.earlier):
        shown = [e for e in entities if e.get("appearances") and speakers_of(e) & who]
        if shown:
            return any(e["full"].strip() == b["full"].strip() for e in shown)
    return False


def _moved(ch: Path) -> dict:
    """lines.moved.json (ADR 0153), which fleet-review writes: event -> {scene, lines} for each scene it moved to
    where its speech is heard; {} without one."""
    raw = _bytes(ch / "lines.moved.json")
    if raw is None:
        return {}
    events = _doc(raw, "lines.moved.json", "events")
    if not isinstance(events, dict) or not all(
        isinstance(m, dict) and isinstance(m.get("scene"), str) and isinstance(m.get("lines"), list)
        for m in events.values()
    ):
        raise ChapterError("lines.moved.json: events are {scene, lines}")
    return events


def _moved_lines(lines: list[dict], moved: dict, scenes: list[dict]) -> list[dict]:
    """lines.json's entries with every moved event's replaced by those of its new place, under the confirmed scene
    that holds it (a segmenter re-run may have renumbered it). With none, they are left out."""
    event_of = {s["scene"]: s.get("event") for s in scenes}
    holder = {s.get("event"): s["scene"] for s in scenes}
    out = [x for x in lines if x.get("event") not in moved]
    for event, m in moved.items():
        name = m["scene"] if event_of.get(m["scene"]) == event else holder.get(event)
        if name is not None:
            out += [{**x, "scene": name, "event": event} for x in m["lines"]]
    return out


def load_chapter(data: Path, chapter: str, table: Path, *, need_bible: bool = True) -> Chapter:
    ch = data / chapter
    raw = _bytes(ch / "borders.confirmed.json")
    if raw is None:
        raise ChapterError(
            "no borders.confirmed.json: confirm the scenes and run fleet-review export"
        )
    doc = json.loads(raw)
    every = sorted(doc["scenes"], key=lambda s: s["start"])
    dropped = {d["id"]: d["start"] for d in doc.get("dropped", [])}
    if any(s.get("kind") not in ("evt", "movie", "leftover") for s in every):
        raise ChapterError(
            "borders.confirmed.json has a scene with no kind: run fleet-review export again"
        )
    scenes = [s for s in every if s["kind"] != "leftover"]
    lines_raw = _bytes(ch / "lines.json")
    if lines_raw is None:
        raise ChapterError("no lines.json: run the segmenter")
    names_raw = _bytes(ch / "names.json")
    if names_raw is None:
        raise ChapterError("names not confirmed: no names.json for this chapter")
    bible_raw = _confirmed_bible(ch) if need_bible else None
    if bible_raw is None and need_bible:
        raise ChapterError(
            "bible not confirmed: run fleet-pass2 bible and confirm it in fleet-review"
        )
    lines_sha = hashlib.sha256(lines_raw).hexdigest()
    moved = _moved(ch)
    boxes = None
    boxes_raw = _bytes(ch / "boxes.json")
    if boxes_raw is not None:
        doc = json.loads(boxes_raw)
        if (
            doc.get("lines_sha256") == lines_sha
        ):  # a boxes.json from another segmenter run is ignored (ADR 0065)
            boxes = {
                key_of(x["event"], x["order"]): (x["box_open"], x["box_close"])
                for x in doc["lines"]
                if x["event"] not in moved  # ADR 0153: found on the footage of the old place
            }
    choices_raw = _bytes(ch / "choices.json")
    events = {s["event"] for s in scenes}
    rows = []
    path = table / "script-table.jsonl"
    with path.open(encoding="utf-8") as f:
        for raw_row in f:
            if raw_row.strip():
                r = json.loads(raw_row)
                if r.get("scene") in events and isinstance(r.get("order"), int):
                    rows.append(r)
    return Chapter(
        chapter=chapter,
        scenes=scenes,
        lines=_moved_lines(json.loads(lines_raw)["lines"], moved, scenes),
        lines_sha256=lines_sha,
        rows=rows,
        names=_names(names_raw),
        roles=_roles(names_raw),
        names_sha256=hashlib.sha256(names_raw).hexdigest(),
        bible=_checked_bible(_doc(bible_raw, "bible.json", "entities"))
        if bible_raw is not None
        else [],
        bible_sha256=hashlib.sha256(bible_raw).hexdigest() if bible_raw is not None else "",
        boxes=boxes,
        choices=_doc(choices_raw, "choices.json", "scenes") if choices_raw is not None else {},
        leftovers=[s["scene"] for s in every if s["kind"] == "leftover"],
        earlier=_earlier(data, chapter),
        dropped=dropped,
    )


def _merge_observations(obs: list[dict]) -> dict:
    return {
        "setting": " / ".join(dict.fromkeys(o["setting"] for o in obs)),
        # old results may hold a repetition loop (ADR 0135): each distinct item once
        "people": dedupe(p for o in obs for p in o["people"]),
        "actions": dedupe(a for o in obs for a in o["actions"]),
        "on_screen_text": list(dict.fromkeys(t for o in obs for t in o["on_screen_text"])),
        "camera": " / ".join(dict.fromkeys(o["camera"] for o in obs)),
        "confidence": min((o["confidence"] for o in obs), key=CONFIDENCE.index),
    }


def _described(path: Path, sha256: str) -> str:
    """A piece's prose description (describe-v1, ADR 0104); "" if the file is missing, unreadable, another version,
    or made from another cut of the clip (its input_sha256 is not the manifest row's)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(doc, dict) or doc.get("version") != "describe-v1":
        return ""
    if doc.get("input_sha256") != sha256:
        return ""
    text = doc.get("text")
    return text if isinstance(text, str) else ""


def drop_script_sentences(text: str, runs: set[tuple[str, ...]], n: int) -> str:
    """The description without the sentences that hold a script run (the same test as the script-run rule), line
    breaks kept. A sentence quoting dialogue would be copied back by the model and refused."""
    out_lines = []
    for line in text.split("\n"):
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", line.strip()) if s]
        # a run can span two kept sentences, so test the joined text and drop the sentence holding the run's first word
        while sentences:
            joined = " ".join(sentences)
            start = _first_run_word(joined, runs, n)
            if start is None:
                break
            owner, seen = 0, 0
            for i, s in enumerate(sentences):
                seen += len(words(s))
                if start < seen:
                    owner = i
                    break
            sentences.pop(owner)
        out_lines.append(" ".join(sentences))
    return "\n".join(out_lines)


def _first_run_word(text: str, runs: set[tuple[str, ...]], n: int) -> int | None:
    """The index, in words(text), of the first word that starts a script run; None when there is none."""
    w = words(text)
    return next((i for i in range(len(w) - n + 1) if tuple(w[i : i + n]) in runs), None)


def scene_shots(data: Path, scene: str, start: float) -> list[dict] | Skip:
    """The scene's shots with their pieces' pass 1 observations merged (in piece order); times from the scene start."""
    path = data / scene / "manifest.tsv"
    if not path.is_file():
        return Skip(scene, "no manifest.tsv: run fleet-segment shots")
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if "piece" not in (reader.fieldnames or []):  # cut before shots were split into pieces
            return Skip(
                scene,
                "manifest.tsv has no piece column (an old cut): run fleet-segment shots again",
            )
        rows = sorted(reader, key=lambda r: (int(r["shot"]), int(r["piece"])))
    by_shot: dict[int, list[dict]] = {}
    for r in rows:
        shot, piece = int(r["shot"]), int(r["piece"])
        result = data / scene / "pass1" / f"{shot:03d}-{piece}.json"
        if not result.is_file():
            return Skip(scene, f"no pass 1 result for shot {shot} piece {piece}")
        r["observation"] = json.loads(result.read_text(encoding="utf-8"))["observation"]
        r["description"] = _described(
            data / scene / "describe" / f"{shot:03d}-{piece}.json", r["sha256"]
        )
        by_shot.setdefault(shot, []).append(r)
    out = []
    for shot, pieces in sorted(by_shot.items()):
        out.append({"shot": shot, "start": round(float(pieces[0]["start"]) - start, 3),
                    "length": round(sum(float(p["length"]) for p in pieces), 3),
                    "description": "\n".join(p["description"] for p in pieces if p["description"]),
                    **_merge_observations([p["observation"] for p in pieces])})  # fmt: skip
    return out


def build_scene(
    ch: Chapter, data: Path, scene: str, cfg: dict, cps: float, *, every_line: bool = False
) -> SceneInput | Skip:
    """`every_line`: place the weak lines outside the borders too (ADR 0151), only to recognise an older key."""
    s = next((x for x in ch.scenes if x["scene"] == scene), None)
    if s is None:
        raise ChapterError(f"no scene {scene} in this chapter's borders.confirmed.json")
    start, end, kind, event = s["start"], s["end"], s["kind"], s["event"]
    shots = scene_shots(data, scene, start)
    if isinstance(shots, Skip):
        return shots
    # story order, dropped scenes in their place: a name shown in one is known in every later scene (ADR 0150)
    at = [(x["start"], x["scene"]) for x in ch.scenes]
    order = [name for _, name in sorted(at + [(t, name) for name, t in ch.dropped.items()])]
    rows = sorted((r for r in ch.rows if r["scene"] == event), key=lambda r: r["order"])
    if not rows:
        return Skip(scene, f"the script table has no rows for {event}")
    by_order = {r["order"]: r for r in rows}
    mine = [x for x in ch.lines if x["scene"] == scene]
    all_timed = all(x.get("t") is not None and x.get("end") is not None for x in mine)
    used = mine if every_line else timed_lines(ch, s)
    timed = {(x["event"], x["order"]) for x in used}
    # counted over every line of the scene: the game plays a left-out line too, so it still takes its occurrence
    placed = [
        x
        for x in occurrences([{**x, "label": by_order.get(x["order"], {}).get("label")}
                              for x in mine])
        if (x["event"], x["order"]) in timed
    ]  # fmt: skip
    placed_by = {key_of(x["event"], x["order"]): x for x in placed}
    unplaced = [{"event": event, "order": r["order"], "label": r.get("label")}
                for r in rows if key_of(event, r["order"]) not in placed_by]  # fmt: skip
    dialogue = []
    for r in rows:
        k = key_of(event, r["order"])
        p = placed_by.get(k)
        voiced = True if p else (bool(r.get("voice")) if r.get("source") == "evt" else None)
        d = {
            "key": k,
            "speaker_as_shown": box_text(ch.names, order, scene, r.get("speakerName"), r["order"]),
            "text": r.get("text") if isinstance(r.get("text"), str) else "",
            "voiced": voiced,
            "placed": p is not None,
        }
        if p:
            d["t"], d["end"] = round(p["t"] - start, 3), round(p["end"] - start, 3)
        dialogue.append(d)
    # ADR 0099 amendment 2: an on-screen item holding a script run is a burned-in subtitle; the model would copy it
    # and `script-run` would refuse the answer, so the model never sees it (the same test as the rule)
    n = int(cfg["script_run_words"])
    runs = script_runs([d["text"] for d in dialogue if d["text"]], n)
    shots = [{**x, "on_screen_text": [t for t in x["on_screen_text"] if not has_run(t, runs, n)]}
             for x in shots]  # fmt: skip
    # ADR 0104 amendment: a description sentence quoting dialogue is dropped for the same reason (s001, 2026-12-10)
    shots = [{**x, "description": drop_script_sentences(x["description"], runs, n)} for x in shots]
    table_choices = {key_of(event, r["order"]) for r in rows if r.get("choice") is True}
    marked = ch.choices.get(scene, {})
    choices = frozenset(table_choices | set(marked.get("keys", [])))
    choice_known = any("choice" in r for r in rows) or scene in ch.choices
    merged = merge_shots(
        [{"shot": x["shot"], "piece": 1, "start": x["start"] + start} for x in shots]
    )
    sk = build_skeleton(
        kind, start, end, placed, unplaced, merged, cfg, cps, choices=choices, boxes=ch.boxes
    )
    flags = list(sk["flags"])
    if kind == "evt" and not choice_known:
        flags.append(
            {
                "flag": "choice-unknown",
                "reasons": [f"{scene}: no choice data in the table and no marks"],
            }
        )
    first_order, last_order = rows[0]["order"], rows[-1]["order"]
    shown = {
        e["id"]: shown_by(ch.names, order, scene, *anchor_of(e, first_order, last_order))
        for e in sk["entries"]
    }
    here = [b for b in ch.bible if any(a["scene"] == scene for a in b["appearances"])]

    def refer_as(eid: str) -> dict:
        names = {n.casefold() for n in shown[eid]}
        return {b["id"]: next((s for s in [b["speaker"], *b.get("also_speakers", [])]
                               if s and s.casefold() in names), b["label"])
                for b in here}  # fmt: skip

    by_shot = {x["shot"]: x["description"] for x in shots}
    model_entries = []
    for e in sk["entries"]:
        m = {"id": e["id"], "type": e["type"], "shots": e["shots"], "refer_as": refer_as(e["id"])}
        if e["shots"]:
            # ADR 0105: the entry's own shots' (script-filtered) descriptions, so the model cannot take another shot's
            m["what_happens"] = "\n".join(by_shot[n] for n in e["shots"] if n in by_shot)
        if e["type"] in ("box", "choice"):
            m["key"] = key_of(e["event"], e["order"])
        for k in ("after", "offset", "at", "shot_at", "silence_after", "room", "fits_chars"):
            if k in e:
                m[k] = e[k]
        # the caps the answer is checked against (ADR 0096): a model never told them wrote twice the length
        m["brief_max"], m["full_max"] = cfg[f"{e['type']}_brief_cap"], cfg[f"{e['type']}_full_cap"]
        # a model plans in words, not characters: at 7 characters a word the budget lands under the cap
        m["brief_words"], m["full_words"] = m["brief_max"] // 7, m["full_max"] // 7
        model_entries.append(m)

    def first_entry(b: dict) -> str | None:
        holding = [e for e in sk["entries"] if first_of(b)["shot"] in e["shots"]]
        return min(holding, key=lambda e: e["seq"])["id"] if holding else None

    def via(b: dict) -> str:
        """ADR 0097: "spoken" when the character speaks in this scene (an appearance with no `via`, as in a bible
        confirmed before it, is spoken), else "seen": present and silent."""
        # a line in this scene's dialogue is theirs even when they are off camera (no spoken appearance)
        who = {s.casefold() for s in [b["speaker"], *b.get("also_speakers", [])] if s}
        if any(
            isinstance(r.get("speakerName"), str) and r["speakerName"].casefold() in who
            for r in rows
        ):
            return "spoken"
        kinds = {a.get("via", "spoken") for a in b["appearances"] if a["scene"] == scene}
        return "spoken" if "spoken" in kinds else "seen"

    def first_of(b: dict) -> dict:
        """The card's first appearance the player is told about: one in a dropped scene (ADR 0150) is not."""
        if b["first"]["scene"] not in ch.dropped:
            return b["first"]
        kept = [a for a in b["appearances"] if a["scene"] not in ch.dropped]
        if not kept:
            return b["first"]
        a = min(kept, key=lambda a: order.index(a["scene"]) if a["scene"] in order else len(order))
        return {"scene": a["scene"], "shot": min(a["shots"])}

    new = {b["id"] for b in here if first_of(b)["scene"] == scene and not introduced(ch, b)}
    bible = [{"id": b["id"], "label": b["label"], "full": b["full"], "first_here": b["id"] in new,
              "first_entry": first_entry(b) if b["id"] in new else None, "via": via(b),
              "shots": sorted({n for a in b["appearances"] if a["scene"] == scene for n in a["shots"]})}
             for b in here]  # fmt: skip
    card_path = data / scene / "card.json"
    bundle = {"scene": scene, "kind": kind, "length": round(end - start, 3), "shots": shots,
              # ADR 0105: the model sees who speaks and when, never the words (the rule still checks the real text)
              "dialogue": [{**d, "text": ""} for d in dialogue],
              "entries": model_entries, "bible": bible,
              "card": json.loads(card_path.read_text(encoding="utf-8")) if card_path.is_file() else None,
              "choices": sorted(choices)}  # fmt: skip
    literals = ([e["id"] for e in sk["entries"] if not e["id"].isalpha()] + [d["key"] for d in dialogue]
                + [event, scene] + [b["id"] for b in ch.bible])  # fmt: skip
    marks = (
        ["???"]
        if any("???" in (d["speaker_as_shown"] or "") or "???" in d["text"] for d in dialogue)
        else []
    )
    checks = Checks(
        guarded=guarded_names(
            [r["speakerName"] for r in ch.rows if isinstance(r.get("speakerName"), str)],
            ch.names,
            ch.roles,
        ),
        shown=shown,
        script=[d["text"] for d in dialogue if d["text"]],
        literals=literals,
        marks=marks,
        exact=exact_case_forms(ch.names),  # ADR 0086
    )
    caps = {k: v for k, v in cfg.items() if k.endswith(("_brief_cap", "_full_cap"))}
    older = None
    if not every_line and all_timed and len(used) < len(mine):
        older = build_scene(ch, data, scene, cfg, cps, every_line=True)
    return SceneInput(scene, kind, bundle, sk["entries"], checks, flags, sk["firstLineAt"], ch.names_sha256,
                      ch.bible_sha256, caps, older)  # fmt: skip


def checks_doc(checks: Checks) -> dict:
    """The checks as pass2.json and the cache key hold them: `exact` (ADR 0086) only when not empty, so every scene
    with no exact-case name keeps the key and the file it had before the field existed."""
    out = asdict(checks)
    if not out["exact"]:
        del out["exact"]
    return out


def cache_key(inp: SceneInput, digest: str, version: str) -> str:
    """SHA-256 of what decides the answer and its checks (spec section 6; ADR 0012's shape): the bundle (dialogue,
    refer_as and the bible slice), the skeleton, the checks (names), the model digest and the prompt version."""
    return hashlib.sha256(canonical({"bundle": inp.bundle, "skeleton": inp.skeleton, "checks": checks_doc(inp.checks),
                                     "caps": inp.caps, "options": OPTIONS[version],
                                     "model_digest": digest, "prompt_version": version})).hexdigest()  # fmt: skip


def current_keys(inp: SceneInput, digest: str, version: str) -> set[str]:
    """The keys under which a written pass2.json is current: today's, and the one from before weak lines were left
    out (ADR 0151), so that landing that rule rewrites no scene already written and reviewed."""
    older = [inp.every_line] if inp.every_line else []
    return {cache_key(i, digest, version) for i in (inp, *older)}


def estimate(version: str, payload: dict, note: str = "", images: int = 0) -> tuple[bool, int, int]:
    """(fits, estimated prompt tokens, token budget): the prompt, payload and `images` frames must leave num_predict
    free in num_ctx. Pass 2 and the bible share this estimate."""
    tokens = math.ceil(len(content_of(version, payload, note)) / CHARS_PER_TOKEN_FLOOR)
    tokens += images * IMAGE_TOKENS
    o = OPTIONS[version]
    room = o["num_ctx"] - o["num_predict"]
    return tokens <= room, tokens, room


def num_ctx_for(version: str, payload: dict, note: str = "") -> int | None:
    """ADR 0098: the version's pinned num_ctx if the prompt fits it, else MAX_NUM_CTX if it fits that, else None.
    The same 3-characters-a-token floor as `estimate`; the repair note counts, so a repair may need the larger size."""
    fits, tokens, _ = estimate(version, payload, note)
    if fits:
        return OPTIONS[version]["num_ctx"]
    return MAX_NUM_CTX if tokens <= MAX_NUM_CTX - OPTIONS[version]["num_predict"] else None


def budget(inp: SceneInput, version: str) -> tuple[bool, int]:
    """(fits, estimated prompt tokens): the prompt and bundle must leave num_predict free in the num_ctx the scene
    gets (ADR 0098: the pinned size or MAX_NUM_CTX)."""
    _, tokens, _ = estimate(version, inp.bundle)
    return num_ctx_for(version, inp.bundle) is not None, tokens
