"""The chapter story bible's review (spec section 3). fleet-pass2 bible writes <chapter>/bible.draft.json; the
maintainer's edits, merges and splits are corrections (scene: the chapter id, target "bible", value: the whole entity
list) against the draft's SHA-256; Confirm checks them and writes <chapter>/bible.json atomically. bible.json holds the
draft's hash (of the draft file's raw bytes, as the worker checks it), so a new draft makes the bible unconfirmed and
pass 2 stale (its bundle holds the bible slice)."""

import copy
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from . import pass2rules
from .listen import read_shots, scene_lines, write_json_atomic
from .security import inside
from .sources import SourceError
from .state import QueueItem
from .store import Store

DRAFT = "bible.draft.json"
CONFIRMED = "bible.json"
TARGET = "bible"
SEEN_FILE = "bible.seen.json"  # `fleet-pass2 bible --seen`: seen suggestions for a draft, keyed by its sha256
_ID = re.compile(r"(char|place)-(\d+)")
_EDITS = ("set", "confirm")  # a confirm row carries the whole list too, so it never reverts an edit


@dataclass(frozen=True)
class BibleState:
    draft: dict
    draft_sha: str
    entities: list[dict]  # the draft's, or the latest edit made on this draft
    edited: bool
    confirmed: bool  # bible.json exists and was confirmed from this draft
    seen_ids: frozenset[str] = frozenset()  # every id the draft or any edit of it ever had
    pending: bool = False  # bible.json confirms this draft, but later edits are not confirmed yet
    stale_seen: bool = False  # a bible.seen.json for another draft was ignored (ADR 0097 amendment)
    # {scene: its shot numbers} for each suggested scene whose manifest reads: Confirm writes no other seen shot
    known_shots: dict[str, set[int]] | None = None

    @property
    def skipped(self) -> list[dict]:
        return self.draft.get("skipped") or []


class BibleFileError(ValueError):
    """bible.draft.json or bible.json is not the JSON object it should be (a hand edit, a cut-off write)."""


def _parsed(raw: bytes, name: str) -> dict:
    try:
        doc = json.loads(raw)
    except ValueError as e:
        raise BibleFileError(f"{name} does not parse: {type(e).__name__}") from e
    if not isinstance(doc, dict):
        raise BibleFileError(f"{name} does not parse: not a JSON object")
    return doc


def bible_state(
    folder: Path, chapter: str, store: Store, scene_order: list[str] | None = None
) -> BibleState | None:
    """`scene_order` (the chapter's scenes) orders accepted seen appearances (ADR 0097) as Confirm wrote them."""
    path = folder / DRAFT
    if not path.is_file():
        return None
    raw = path.read_bytes()
    doc, sha = _parsed(raw, DRAFT), hashlib.sha256(raw).hexdigest()
    if not isinstance(doc.get("entities"), list):
        raise BibleFileError(f"{DRAFT} does not parse: no entity list")
    rows = [c for c in store.history(chapter) if c.target == TARGET and c.based_on == sha]
    c = store.effective(chapter, TARGET)
    edited = c is not None and c.based_on == sha and c.kind in _EDITS
    entities = c.value if edited else doc["entities"]
    # the one place bible.seen.json reaches the cards, so every reader (the page, answers, Confirm, the confirmed
    # check, merges, warnings) sees the same suggestions
    extra, stale_seen = seen_file(folder, sha, scene_order or [])
    entities = with_seen_file(entities, extra, scene_order or [], doc["entities"])
    known = known_shots(folder.parent, entities, scene_order or [])
    seen = {e["id"] for e in doc["entities"]}
    for r in rows:
        if r.kind in _EDITS:
            seen |= {e["id"] for e in r.value}
    conf = folder / CONFIRMED
    done = _parsed(conf.read_bytes(), CONFIRMED) if conf.is_file() else {}
    # an edit made after Confirm leaves bible.json behind, so the bible is unconfirmed again
    same_draft = done.get("draft_sha256") == sha
    # ADR 0097: bible.json holds the cards with their accepted seen appearances (a seen answer after Confirm leaves
    # it behind too); one confirmed before `via` existed reads as all spoken
    confirmed = same_draft and _via_spoken(done.get("entities")) == with_seen(
        entities, current_seen(store, chapter, sha, entities), scene_order, known
    )
    return BibleState(doc, sha, entities, edited, confirmed, frozenset(seen),
                      same_draft and not confirmed, stale_seen, known)  # fmt: skip


def known_shots(data: Path, entities: list[dict], scene_order: list[str]) -> dict[str, set[int]]:
    """{scene: shot numbers} from listen.read_shots for each of the chapter's scenes a card suggests, when its
    manifest reads (`data` is the chapter folder's parent, where the scene folders live). A scene without a
    readable manifest is left out, so its suggested shots are not checked."""
    wanted = {s["scene"] for e in entities for s in e.get("seen_suggestions") or []} & set(
        scene_order
    )
    out = {}
    for scene in sorted(wanted):
        try:
            shots = read_shots(inside(data, data / scene))
        except (SourceError, OSError):  # inside's PermissionError is an OSError
            continue
        if shots is not None:
            out[scene] = {s["shot"] for s in shots}
    return out


def _good_suggestion(s: object, scenes: set[str]) -> bool:
    # isinstance before membership: a list or dict `scene` is unhashable and must not raise
    return (isinstance(s, dict) and isinstance(s.get("scene"), str) and s["scene"] in scenes
            and s.get("level") in LEVELS and isinstance(s.get("shots"), list) and bool(s["shots"])
            and all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in s["shots"]))  # fmt: skip


def seen_file(folder: Path, sha: str, scene_order: list[str]) -> tuple[dict[str, list[dict]], bool]:
    """(bible.seen.json's suggestions by entity id when it was made on this draft, whether a file for another draft
    was ignored). The file is not trusted: one that does not parse or has another schema counts as absent, and an
    entry that is not {scene of this chapter, shots: non-empty list of ints >= 1, level likely|possible} is left
    out."""
    path = folder / SEEN_FILE
    if not path.is_file():
        return {}, False
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # RecursionError: a deeply nested file
        return {}, False
    if not isinstance(doc, dict) or doc.get("schema") != "bible-seen-v1":
        return {}, False
    if doc.get("draft_sha256") != sha:
        return {}, True
    sugs = doc.get("suggestions")
    if not isinstance(sugs, dict):
        return {}, False
    scenes = set(scene_order)
    out = {}
    for id_, v in sugs.items():
        good = [{"scene": s["scene"], "shots": sorted(set(s["shots"])), "level": s["level"]}
                for s in v if _good_suggestion(s, scenes)] if isinstance(v, list) else []  # fmt: skip
        if good:
            out[id_] = good
    return out, False


def with_seen_file(
    entities: list[dict], extra: dict[str, list[dict]], scene_order: list[str],
    draft_entities: list[dict] | None = None,
) -> list[dict]:  # fmt: skip
    """The cards with bible.seen.json's suggestions merged into their own (`merge_suggestions`): a card the file
    does not name keeps its own, and a merged card keeps what the dropped card brought (its stored suggestions
    already hold the union). An id that is not a current card (merged away before `--seen` ran) goes to the card
    whose `speaker` or `also_speakers` holds that draft entity's speaker; with none it is ignored."""
    if not extra:
        return entities
    out = copy.deepcopy(entities)
    by_id = {e.get("id"): e for e in out}
    speaker_of = {
        d.get("id"): d.get("speaker") for d in draft_entities or [] if isinstance(d, dict)
    }
    for id_, sugs in extra.items():
        e = by_id.get(id_)
        if e is None and (sp := speaker_of.get(id_)):
            e = next(
                (x for x in out if sp == x.get("speaker") or sp in (x.get("also_speakers") or [])),
                None,
            )
        if e is not None:
            e["seen_suggestions"] = merge_suggestions(
                e.get("seen_suggestions") or [], sugs, scene_order
            )
    return out


def _pos(scene_order: list[str], first: dict) -> tuple[int, int]:
    return scene_order.index(first["scene"]), first["shot"]


def edit(entities: list[dict], id_: str, label: str, full: str, speaker: str | None) -> list[dict]:
    out = copy.deepcopy(entities)
    e = next(x for x in out if x["id"] == id_)
    e["label"], e["full"], e["speaker"] = label.strip(), full.strip(), speaker
    if e["label"] and e["full"]:
        e.pop(
            "needs_place", None
        )  # a described card is an ordinary card, however its text got there (ADR 0080)
    return out


# ---- ADR 0080: the reviewer places the speakers code could not locate ----
PLACE = "place"  # the correction target of a click; one row per click, the latest per entity wins
PLACES = "bible.places.json"  # the clicks, mirrored for fleet-pass2 bible --placed (the worker never reads the store)
PLACED = "bible.placed.json"  # what --placed wrote: a description per placed entity, for the draft it was made on


def check_place(entities: list[dict], id_: str, scene: str, shot: int, x: float, y: float,
                draft_entities: list[dict] | None = None) -> None:  # fmt: skip
    """Refuse a click that cannot be one: the entity must exist and still need placing, the shot must be one of its
    candidates, and x and y are fractions of the frame (0..1, y down). With `draft_entities` (final review M4) the
    candidates are the draft card's, the list `fleet-pass2 bible --placed` checks: a candidate a merge brought in
    from another card would be skipped there as not placeable."""
    e = next((e for e in entities if e["id"] == id_), None)
    if e is None:
        raise ValueError(f"no entity {id_}")
    if not e.get("needs_place"):
        raise ValueError(f"{id_} does not need placing")
    if draft_entities is not None:
        e = next((d for d in draft_entities if d.get("id") == id_), None) or {}
    if not any(c["scene"] == scene and c["shot"] == shot for c in e.get("candidates") or []):
        raise ValueError(f"{scene} shot {shot} is not one of {id_}'s candidate shots")
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("x and y must be between 0 and 1")


def current_places(store: Store, chapter: str, sha: str, entities: list[dict]) -> dict[str, dict]:
    """{entity id: {scene, shot, x, y}}: each entity's latest click on this draft that no revert undid, for the cards
    that still need placing in `entities` (the current cards: a card an edit filled is done, its click is stale and
    must not cost the worker another model call)."""
    waiting = {e["id"] for e in entities if e.get("needs_place")}
    rows = [c for c in store.history(chapter) if c.target == PLACE]
    undone = {c.supersedes for c in rows if c.kind == "revert"}  # a revert row carries no based_on
    out: dict[str, dict] = {}
    for c in rows:
        if (
            c.kind != "revert"
            and c.id not in undone
            and c.based_on == sha
            and c.value["id"] in waiting
        ):
            out[c.value["id"]] = {k: c.value[k] for k in ("scene", "shot", "x", "y")}
    return out


def mirror_places(
    folder: Path, chapter: str, sha: str, store: Store, entities: list[dict]
) -> dict[str, dict]:
    """Write every current click to <chapter>/bible.places.json (atomically) and return them."""
    places = current_places(store, chapter, sha, entities)
    write_json_atomic(folder / PLACES, {"schema": "bible-places-v1", "chapter": chapter, "draft_sha256": sha,
                                        "places": places})  # fmt: skip
    return places


def placed_descriptions(folder: Path, sha: str) -> tuple[dict[str, dict], bool]:
    """(the descriptions in bible.placed.json that were made on this draft, whether a file for another draft was
    ignored). A file that does not parse counts as absent."""
    path = folder / PLACED
    if not path.is_file():
        return {}, False
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("draft_sha256") != sha:
            return {}, True
        return {
            k: {
                "label": v["label"],
                "full": v["full"],
                "scene": v["scene"],
                "shot": v["shot"],
                "x": v["x"],
                "y": v["y"],
            }
            for k, v in doc["entities"].items()
        }, False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, False


def _same_place(a: dict, b: dict) -> bool:
    try:
        return (
            a["scene"] == b["scene"]
            and a["shot"] == b["shot"]
            and abs(a["x"] - b["x"]) <= 1e-6
            and abs(a["y"] - b["y"]) <= 1e-6
        )
    except (KeyError, TypeError):
        return False


def placed_for_clicks(
    placed: dict[str, dict], places: dict[str, dict], entities: list[dict]
) -> tuple[dict[str, dict], list[str]]:
    """(the placed descriptions made for each card's current click, the ids of waiting cards whose description was
    made for another click). Final review I2: a re-click or a revert retires the old description, so the page never
    fills a card with the text of the person clicked before."""
    waiting = {e["id"] for e in entities if e.get("needs_place")}
    keep: dict[str, dict] = {}
    moved: list[str] = []
    for k, v in placed.items():
        if k in places and _same_place(v, places[k]):
            keep[k] = v
        elif k in waiting:
            moved.append(k)
    return keep, sorted(moved)


# ---- ADR 0097: the event data suggests where a character is seen silent; the reviewer confirms per scene ----
SEEN = "seen"  # the correction target of a seen answer: {id, scene, accept, shots}; the latest per (id, scene) wins
LEVELS = ("likely", "possible")


def check_seen(entities: list[dict], id_: str, scene: str, accept: object) -> None:
    """Refuse an answer that cannot be one: the entity exists, the scene is one of its seen suggestions, and accept
    is true or false. Messages hold ids only."""
    e = next((e for e in entities if e["id"] == id_), None)
    if e is None:
        raise ValueError(f"no entity {id_}")
    if not any(s["scene"] == scene for s in e.get("seen_suggestions") or []):
        raise ValueError(f"{scene} is not a seen suggestion of {id_}")
    if not isinstance(accept, bool):
        raise TypeError("accept must be true or false")


def current_seen(
    store: Store, chapter: str, sha: str, entities: list[dict]
) -> dict[str, dict[str, bool]]:
    """{entity id: {scene: accepted}}: each (id, scene)'s latest answer on this draft that no revert undid, for the
    suggestions the current cards still hold (a card merged away takes its answers with it). An answer covers only
    the shots it was given for: when its recorded `shots` differ from the scene's suggested shots now (a `--seen`
    rerun added one), the scene is unanswered again. A row without `shots` (before they were recorded) still counts."""
    sugs = {e["id"]: {s["scene"]: sorted(set(s["shots"])) for s in e.get("seen_suggestions") or []}
            for e in entities}  # fmt: skip
    rows = [c for c in store.history(chapter) if c.target == SEEN]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    out: dict[str, dict[str, bool]] = {}
    for c in rows:
        if c.kind == "revert" or c.id in undone or c.based_on != sha:
            continue
        v = c.value
        now = sugs.get(v["id"], {}).get(v["scene"])
        if now is None:
            continue
        if "shots" in v and sorted(set(v["shots"])) != now:
            out.get(v["id"], {}).pop(v["scene"], None)  # the latest answer was for other shots
            continue
        out.setdefault(v["id"], {})[v["scene"]] = v["accept"]
    return {k: v for k, v in out.items() if v}


def seen_value(entities: list[dict], id_: str, scene: str, accept: bool) -> dict:
    """A seen correction's value: the answer with the shots it covers, from the card's suggestion (never the
    client's)."""
    e = next(e for e in entities if e["id"] == id_)
    s = next(s for s in e.get("seen_suggestions") or [] if s["scene"] == scene)
    return {"id": id_, "scene": scene, "accept": accept, "shots": sorted(set(s["shots"]))}


def with_seen(
    entities: list[dict], answers: dict[str, dict[str, bool]], scene_order: list[str] | None,
    known: dict[str, set[int]] | None = None,
) -> list[dict]:  # fmt: skip
    """The entities as bible.json holds them (ADR 0097): every appearance with `via`, "spoken" (the reviewed picks)
    or "seen" (an accepted suggestion's shots less the spoken ones: spoken wins for a shot that is both), a scene's
    spoken before its seen; `first` the earliest of either. Suggestions, answered or not, are left out. Without
    `scene_order` scenes sort by id (only bible_state's check of an older caller uses that). `known` ({scene: shot
    numbers}, `known_shots`) drops a seen shot a scene's readable manifest does not list."""
    known = known or {}
    out = copy.deepcopy(entities)
    for e in out:
        sugs = e.pop("seen_suggestions", None) or []
        spoken = {a["scene"]: set(a["shots"]) for a in e["appearances"]}
        apps = [
            {"scene": a["scene"], "shots": list(a["shots"]), "via": "spoken"}
            for a in e["appearances"]
        ]
        mine = answers.get(e["id"], {})
        for s in sugs:
            shots = sorted(set(s["shots"]) - spoken.get(s["scene"], set()))
            if s["scene"] in known:
                shots = [n for n in shots if n in known[s["scene"]]]
            if mine.get(s["scene"]) is True and shots:
                apps.append({"scene": s["scene"], "shots": shots, "via": "seen"})
        if len(apps) == len(
            e["appearances"]
        ):  # nothing seen added: the reviewed order and first stand
            e["appearances"] = apps
            continue
        pos = {s: i for i, s in enumerate(scene_order)} if scene_order else None

        def at(scene: str, pos=pos) -> tuple:
            return (pos.get(scene, len(pos)),) if pos is not None else (scene,)

        apps.sort(key=lambda a: (*at(a["scene"]), a["via"] != "spoken"))
        e["appearances"] = apps
        e["first"] = min(({"scene": a["scene"], "shot": min(a["shots"])} for a in apps),
                         key=lambda f: (*at(f["scene"]), f["shot"]))  # fmt: skip
    return out


UNANSWERED = "unanswered"  # ADR 0116: no valid answer (a stale one counts as none)
UNCONFIRMED = "not confirmed"  # answered, but bible.json does not hold that answer yet
UNREADABLE = (
    "unreadable"  # the draft or bible.json does not parse: the scene is held (fails closed)
)

# One reason line per kind (fleet-design 7): what is open, then what to do. {names} are speaker names or the file problem.
_SAYS = {
    UNANSWERED: "Answer who is on screen in {scene}: {names}.",
    UNCONFIRMED: "Answered in {scene}, now press Confirm bible: {names}.",
    UNREADABLE: "{scene} is held because the story bible cannot be read: {names}.",
}
OpenItem = tuple[
    str, str, str
]  # (entity id, reason, the speaker name, or the id of a card with none)


def spoken_shots(e: dict) -> dict[str, set[int]]:
    """{scene: shots the card speaks in}. A missing `via` reads as spoken (ADR 0097). The one rule for "spoken wins",
    shared by seen_rows (the rows the cast page offers) and open_seen (what the queue and export hold), so the two
    never disagree about whether a suggestion has anything left to answer."""
    return {
        a["scene"]: set(a["shots"])
        for a in e.get("appearances") or []
        if a.get("via", "spoken") == "spoken"
    }


def open_seen(
    entities: list[dict], answers: dict[str, dict[str, bool]], confirmed: list[dict] | None,
    scene_order: list[str] | None = None, known: dict[str, set[int]] | None = None,
) -> dict[str, list[OpenItem]]:  # fmt: skip
    """ADR 0116: {scene: [(entity id, reason, name)]} for every seen suggestion still open, counted per (id, scene) (a
    person who speaks in the scene has a spoken appearance there, which says nothing about the silent suggestion). Open
    is unanswered (`answers` is `current_seen`'s, so a stale answer is none), or answered while `confirmed` (bible.json's
    entities; None when it is missing or confirms another draft) holds not what Confirm would write for that answer:
    a seen appearance whose shots differ, or one that a rejection should have removed. The name is the card's speaker
    (a character name), never its label or description."""
    want = with_seen(entities, answers, scene_order, known)

    def seen(ents: list[dict] | None) -> dict[tuple[str, str], list[int]]:
        return {(e["id"], a["scene"]): sorted(a["shots"]) for e in ents or [] for a in e["appearances"]
                if a.get("via") == "seen"}  # fmt: skip

    have, need = seen(confirmed), seen(want)
    out: dict[str, list[OpenItem]] = {}
    for e in entities:
        name = e.get("speaker") or e["id"]
        spoken = spoken_shots(e)
        for s in e.get("seen_suggestions") or []:
            key = (e["id"], s["scene"])
            if not set(s["shots"]) - spoken.get(s["scene"], set()):
                continue  # every shot is spoken: nothing to answer, and seen_rows lists no row for it

            if s["scene"] not in answers.get(e["id"], {}):
                out.setdefault(s["scene"], []).append((e["id"], UNANSWERED, name))
            elif have.get(key) != need.get(key):
                out.setdefault(s["scene"], []).append((e["id"], UNCONFIRMED, name))
    return out


def open_for(
    st: BibleState, folder: Path, chapter: str, store: Store, scene_order: list[str] | None = None
) -> dict[str, list[OpenItem]]:
    """`open_seen` for a chapter whose `BibleState` is already built (it reads bible.json once more for the entities)."""
    done = (
        _parsed((folder / CONFIRMED).read_bytes(), CONFIRMED)
        if (folder / CONFIRMED).is_file()
        else {}
    )
    conf = done.get("entities") if done.get("draft_sha256") == st.draft_sha else None
    answers = current_seen(store, chapter, st.draft_sha, st.entities)
    got = open_seen(
        st.entities, answers, conf if isinstance(conf, list) else None, scene_order, st.known_shots
    )
    return {
        sc: v for sc, v in got.items() if scene_order is None or sc in scene_order
    }  # the chapter's scenes only


def open_by_scene(
    folder: Path, chapter: str, store: Store, scene_order: list[str] | None = None
) -> dict[str, list[OpenItem]]:
    """ADR 0116: `open_seen` for a chapter as its page and Confirm see it. No draft: none. A draft or bible.json that
    cannot be read holds every scene of `scene_order` (reason UNREADABLE, the file problem as the name): the export
    gate fails closed, never open."""
    try:
        st = bible_state(folder, chapter, store, scene_order)
        return {} if st is None else open_for(st, folder, chapter, store, scene_order)
    except BibleFileError as e:
        return {sc: [("", UNREADABLE, str(e))] for sc in scene_order or []}


def open_groups(items: list[OpenItem]) -> list[tuple[str, list[tuple[str, str]]]]:
    """A scene's open items as [(reason, [(id, name)])], one group per reason line, in a fixed order."""
    return [
        (r, [(i, n) for i, rr, n in items if rr == r])
        for r in _SAYS
        if any(rr == r for _, rr, _ in items)
    ]


def open_sentence(scene: str, reason: str, names: str) -> str:
    return _SAYS[reason].format(scene=scene, names=names)


def open_lines(scene: str, items: list[OpenItem]) -> list[str]:
    """One plain sentence per reason: speaker names and the scene only, never a description."""
    return [
        open_sentence(scene, r, ", ".join(n for _, n in people)) for r, people in open_groups(items)
    ]


def open_url(chapter: str, items: list[OpenItem]) -> str:
    """The cast card of the first open person (the chapter's cast page when the file cannot be read)."""
    first = items[0][0]
    return f"/chapter/{chapter}/bible" + (f"#{first}" if first else "")


def open_in(data: Path, store: Store, scenes: Iterable) -> dict[str, tuple[str, list[OpenItem]]]:
    """ADR 0116: {scene: (chapter, open items)} for every chapter among `scenes` (SceneBorders), the one rule that
    the queue, the pipeline and the export all read."""
    order: dict[str, list[str]] = {}
    for s in sorted(scenes, key=lambda s: s.start):
        order.setdefault(s.chapter, []).append(s.scene)
    return {sc: (ch, items) for ch, o in order.items()
            for sc, items in open_by_scene(data / ch, ch, store, o).items()}  # fmt: skip


def _via_spoken(entities: object) -> object:
    """bible.json's entities with a missing `via` read as spoken: a bible confirmed before ADR 0097 has none."""
    if not isinstance(entities, list):
        return entities
    out = copy.deepcopy(entities)
    for e in out:
        for a in e.get("appearances", []) if isinstance(e, dict) else []:
            if isinstance(a, dict):
                a.setdefault("via", "spoken")
    return out


def merge_suggestions(a: list[dict], b: list[dict], scene_order: list[str]) -> list[dict]:
    """Two cards' seen suggestions as one: per scene the union of shots, likely when either is."""
    by: dict[str, dict] = {}
    for s in [*a, *b]:
        cur = by.setdefault(s["scene"], {"scene": s["scene"], "shots": set(), "level": "possible"})
        cur["shots"] |= set(s["shots"])
        if s["level"] == "likely":
            cur["level"] = "likely"
    pos = {s: i for i, s in enumerate(scene_order)}
    return [{**v, "shots": sorted(v["shots"])}
            for _, v in sorted(by.items(), key=lambda kv: pos.get(kv[0], len(pos)))]  # fmt: skip


def merged_answers(
    before: list[dict], after: list[dict], answers: dict[str, dict[str, bool]], keep: str, drop: str
) -> dict[str, bool]:
    """The kept card's seen answers after a merge. An answer covers only the shots it was given for, so it survives
    only where the merged scene holds exactly that card's shots; the dropped card's carry over, the kept card's win
    where both still apply, and a scene the union grew past an answer is unanswered again."""

    def shots(ents: list[dict], id_: str) -> dict[str, set[int]]:
        e = next((x for x in ents if x["id"] == id_), {})
        return {s["scene"]: set(s["shots"]) for s in e.get("seen_suggestions") or []}

    now = shots(after, keep)
    mine, theirs = answers.get(keep, {}), answers.get(drop, {})
    was, dropped = shots(before, keep), shots(before, drop)
    # a scene the kept card answered is decided by that answer alone: kept, or cleared when the scene grew past it
    # (never the dropped card's answer instead: two answers for one person that disagree go back to the reviewer)
    out = {s: v for s, v in mine.items() if s in now and now[s] == was.get(s)}
    out.update(
        {s: v for s, v in theirs.items() if s not in mine and s in now and now[s] == dropped.get(s)}
    )
    return out


def apply_merged_answers(
    store: Store, chapter: str, sha: str, producer: str, before: list[dict], after: list[dict],
    keep: str, drop: str,
) -> list[int]:  # fmt: skip
    """Write what `merged_answers` says as corrections on the kept card (a set row, or a revert of each live row of
    a cleared scene). Returns the new correction ids."""
    answers = current_seen(store, chapter, sha, before)
    want = merged_answers(before, after, answers, keep, drop)
    have = answers.get(keep, {})
    ids = []
    for scene, v in want.items():
        if have.get(scene) != v:
            value = seen_value(
                after, keep, scene, v
            )  # the shots the merged scene holds, which the answer covers
            ids.append(store.add(chapter, SEEN, "set", value, based_on=sha, producer=producer).id)
    for scene in set(have) - set(want):
        hist = store.history(chapter)
        undone = {c.supersedes for c in hist if c.kind == "revert"}
        for c in hist:
            if (c.target == SEEN and c.kind != "revert" and c.id not in undone and c.based_on == sha
                    and c.value["id"] == keep and c.value["scene"] == scene):  # fmt: skip
                ids.append(store.revert(c.id).id)
    return ids


def seen_rows(
    e: dict, answers: dict[str, bool], shots: dict[str, list[dict] | None] | None = None
) -> list[dict]:
    """A card's suggestions as the page lists them: likely first, then possible, each in chapter order (the draft's
    order), with the saved answer (None while unanswered) and each suggested shot's frame (`_shot_frame`, from
    listen.read_shots), so the reviewer looks before answering (the maintainer, 2026-12-08). A shot the character
    speaks in is not listed (with_seen drops it: spoken wins), and a suggestion with no other shot is not either."""
    spoken = spoken_shots(e)
    rows = []
    for lvl in LEVELS:
        for s in e.get("seen_suggestions") or []:
            left = [n for n in s["shots"] if n not in spoken.get(s["scene"], set())]
            if s["level"] == lvl and left:
                rows.append({**s, "shots": left, "answer": answers.get(s["scene"]),
                             "frames": [{"shot": n, **_shot_frame(s["scene"], n, shots)} for n in left]})  # fmt: skip
    return rows


MARKS = "bible.marks"  # ADR 0092: the reviewer's Keep/Drop answers, the whole map per row, against the draft's hash
SHOW = 8  # tiles shown before "Show N more"
ANSWERS = ("keep", "drop")


def frame_key(scene: str, shot: int) -> str:
    return f"{scene}:{int(shot)}"


def current_marks(
    store: Store, chapter: str, sha: str, entities: list[dict]
) -> dict[str, dict[str, str]]:
    """The answers in effect for this draft: the newest live marks row made on it. A row from another draft, an
    entity merged away, or a value that is not an answer is ignored."""
    c = store.effective(chapter, MARKS)
    if c is None or c.based_on != sha or not isinstance(c.value, dict):
        return {}
    ids = {e["id"] for e in entities}
    return {i: {k: v for k, v in m.items() if isinstance(k, str) and v in ANSWERS}
            for i, m in c.value.items() if i in ids and isinstance(m, dict)}  # fmt: skip


def with_answers(marks: dict, id_: str, answers: dict[str, str]) -> dict:
    out = {i: dict(m) for i, m in marks.items()}
    out.setdefault(id_, {}).update(answers)
    return out


def without_scenes(marks: dict, id_: str, scenes: list[str]) -> dict:
    """After a split: the moved scenes' answers leave the old entity (the new one starts unmarked)."""
    out = {i: dict(m) for i, m in marks.items()}
    if id_ in out:
        out[id_] = {k: v for k, v in out[id_].items() if k.rpartition(":")[0] not in scenes}
    return out


def flag_shown(frames: list[dict], n: int = SHOW) -> list[dict]:
    """The first n tiles: each scene's first frame in story order, then the rest in story order."""
    firsts, seen = [], set()
    for i, f in enumerate(frames):
        if f["scene"] not in seen:
            seen.add(f["scene"])
            firsts.append(i)
    first_set = set(firsts)
    rest = [i for i in range(len(frames)) if i not in first_set]
    keep = set(firsts[:n] + rest[: max(0, n - len(firsts))])
    return [{**f, "shown": i in keep} for i, f in enumerate(frames)]


def done_of(e: dict, frames: list[dict], mine: dict[str, str]) -> bool:
    if e.get("needs_place"):
        return False
    if not frames:  # nothing to mark: done once its texts are written (ruling B5)
        return bool(e["label"].strip() and e["full"].strip())
    return all(frame_key(f["scene"], f["shot"]) in mine for f in frames)


def to_mark(entities: list[dict], frames: dict[str, list[dict]], marks: dict) -> list[str]:
    return [e["id"] for e in entities
            if not done_of(e, frames.get(e["id"], []), marks.get(e["id"], {}))]  # fmt: skip


def merge(entities: list[dict], keep: str, drop: str, scene_order: list[str]) -> list[dict]:
    if keep == drop:
        raise ValueError("an entity cannot merge into itself")
    out = copy.deepcopy(entities)
    k = next(x for x in out if x["id"] == keep)
    d = next(x for x in out if x["id"] == drop)
    by = {a["scene"]: set(a["shots"]) for a in k["appearances"]}
    for a in d["appearances"]:
        by[a["scene"]] = by.get(a["scene"], set()) | set(a["shots"])
    k["appearances"] = [{"scene": s, "shots": sorted(by[s])} for s in scene_order if s in by]
    k["first"] = min((k["first"], d["first"]), key=lambda f: _pos(scene_order, f))
    if k["speaker"] is None:
        k["speaker"] = d["speaker"]
    if d["speaker"] or d.get(
        "also_speakers"
    ):  # a merged speaker-first entity keeps both script names
        both = {*k.get("also_speakers", []), d["speaker"], *d.get("also_speakers", [])}
        if both - {k["speaker"], None}:
            k["also_speakers"] = sorted(both - {k["speaker"], None})
    if "candidates" in k or "candidates" in d:
        seen_keys, merged = set(), []
        for c in [*k.get("candidates", []), *d.get("candidates", [])]:
            if (c["scene"], c["shot"]) not in seen_keys:
                seen_keys.add((c["scene"], c["shot"]))
                merged.append(c)
        k["candidates"] = merged
    if "seen" in k or "seen" in d:
        k["seen"] = bool(k.get("seen") or d.get("seen"))
    if k.get("seen_suggestions") or d.get(
        "seen_suggestions"
    ):  # ADR 0097: one person, both cards' suggestions
        k["seen_suggestions"] = merge_suggestions(
            k.get("seen_suggestions") or [], d.get("seen_suggestions") or [], scene_order
        )
    return [x for x in out if x["id"] != drop]


def set_shot(
    entities: list[dict], id_: str, scene: str, shot: int, on: bool, scene_order: list[str],
    known: dict[str, set[int]] | None = None, also: frozenset[tuple[str, int]] = frozenset(),
) -> list[dict]:  # fmt: skip
    """Add or remove one shot of an entity's appearances (the page's Keep/Drop on a frame). The scene is in the
    chapter. Adding: the shot is one of the entity's candidates, or (no candidates) in `known`, each scene's shot
    numbers, or in `also` (shots the reviewer already marked, so a dropped one can come back). Removing any picked
    shot is allowed; removing one that is not picked is refused (ADR 0092). Messages hold the id and numbers only."""
    out = copy.deepcopy(entities)
    e = next(x for x in out if x["id"] == id_)
    if scene not in scene_order:
        raise ValueError(f"{id_}: scene is not in this chapter")
    if on:
        if e.get("candidates"):  # an empty list (a split-off half) falls back to the scene's shots
            ok = (
                any(c["scene"] == scene and c["shot"] == shot for c in e["candidates"])
                or (scene, shot) in also
            )
            if not ok:
                raise ValueError(f"{id_}: shot {shot} is not one of its candidates")
        elif known is not None and shot not in known.get(scene, ()) and (scene, shot) not in also:
            raise ValueError(f"{id_}: shot {shot} is not a shot of the scene")
    by = {a["scene"]: set(a["shots"]) for a in e["appearances"]}
    if on:
        by.setdefault(scene, set()).add(int(shot))
    elif shot in by.get(scene, ()):
        by[scene].discard(int(shot))
    else:
        raise ValueError(f"{id_}: shot {shot} is not picked")
    e["appearances"] = [{"scene": s, "shots": sorted(by[s])} for s in scene_order if by.get(s)]
    if e["appearances"]:
        first = e["appearances"][0]
        e["first"] = {"scene": first["scene"], "shot": first["shots"][0]}
    if "seen" in e or e.get("candidates") is not None:
        e["seen"] = bool(e["appearances"])
    return out


def split(entities: list[dict], id_: str, scenes: list[str], scene_order: list[str],
          used: frozenset[str] | set[str] = frozenset()) -> list[dict]:  # fmt: skip
    """Move some of an entity's scenes to a new entity. The new id numbers past every id in `entities` and in
    `used` (the ids the draft and its edits ever had), so an id that was merged away is never given to another."""
    out = copy.deepcopy(entities)
    e = next(x for x in out if x["id"] == id_)
    moved = [a for a in e["appearances"] if a["scene"] in scenes]
    kept = [a for a in e["appearances"] if a["scene"] not in scenes]
    if not moved or not kept:
        raise ValueError("a split moves some of the entity's scenes, not none or all")
    prefix = "char" if e["kind"] == "character" else "place"
    nums = [
        int(m.group(2))
        for i in {x["id"] for x in out} | set(used)
        if (m := _ID.fullmatch(i)) and m.group(1) == prefix
    ]
    n = max(nums, default=0) + 1
    e["appearances"] = kept
    e["first"] = {"scene": kept[0]["scene"], "shot": min(kept[0]["shots"])}
    new = {**copy.deepcopy(e), "id": f"{prefix}-{n:02d}", "label": f"{e['label']} ({n})", "appearances": moved,
           "first": {"scene": moved[0]["scene"], "shot": min(moved[0]["shots"])}, "speaker": None}  # fmt: skip
    new.pop("also_speakers", None)  # the script's names stay with the entity that keeps them
    # the event data placed the script's speaker, who stays with the old card: so do its seen suggestions (ADR 0097)
    new.pop("seen_suggestions", None)
    if "candidates" in new:
        new["candidates"] = []
    if "seen" in new:
        new["seen"] = True
    out.append(new)
    return sorted(out, key=lambda x: _pos(scene_order, x["first"]))


def _guarded(names: list[dict] | None, rows: list[dict], roles: Iterable[str] = ()) -> list[str]:
    """The names a label may not hold: pass 2's guard over the table's speakers, so the bible and pass 2 agree. It
    already leaves out any word inside a token speaker's stand-in label (ADR 0085 amendment 2026-12-08): ch1's
    speaker id "Protagonist" is in "the protagonist", which the protagonist's card must carry. A real default name
    for the hero is not in that label, so it stays guarded."""
    return pass2rules.guarded_names(
        [r["speakerName"] for r in rows if isinstance(r.get("speakerName"), str)], names, roles
    )


def token_fallback(sp: dict) -> str | None:
    """The stand-in label of a token speaker: the speaker id is the token, or (as the namer writes the protagonist)
    the box is: {speaker: <default name>, box: "<HERO_NAME>"}. None for anyone else."""
    fb = pass2rules.TOKEN_FALLBACKS
    return fb.get(sp["speaker"]) or fb.get((sp.get("box") or "").strip())


def display_name(sp: dict) -> str:
    """How the page shows a names.json speaker: a token speaker as its stand-in (never the default name or the
    token), anyone else by the speaker id."""
    return token_fallback(sp) or sp["speaker"]


def speaker_labels(entities: list[dict], names: list[dict] | None, rows: list[dict], script: list[str],
                   cfg: dict, roles: Iterable[str] = ()) -> dict[str, dict]:  # fmt: skip
    """Task 13h: per names.json speaker, what linking it does to an entity's label. locked: a token speaker (the
    protagonist) takes its fallback ("the protagonist"), and problems() holds it there. suggest: "the " + the box,
    lowercased, when the box is a usable role ("Aged Lord"): not "???" or punctuation, not the name or one of its
    forms, no token, and passing the same label checks problems() runs (the name guard holds every table speaker,
    so a role that is itself a speakerName is never suggested)."""
    guarded, literals = _guarded(names, rows, roles), [e["id"] for e in entities]
    exact = pass2rules.exact_case_forms(names)
    out = {}
    for sp in names or []:
        locked = token_fallback(sp)
        box = (sp.get("box") or "").strip()
        own = {sp["speaker"].casefold(), *(f.strip().casefold() for f in sp.get("forms", []))}
        suggest = None
        usable = re.search(r"\w", box) and "<" not in box and box.casefold() not in own
        if locked is None and usable:
            low = box.lower()
            cand = low if low.startswith("the ") else f"the {low}"
            probe = {"id": "probe", "label": cand, "full": "x"}
            if not pass2rules.bible_problems([probe], guarded, script, literals, cfg, exact):
                suggest = cand
        out[sp["speaker"]] = {"suggest": suggest, "locked": locked}
    return out


def _links(e: dict) -> list[str]:
    """Every script name an entity is linked to: its speaker, then the ones a merge added."""
    return [s for s in [e["speaker"], *e.get("also_speakers", [])] if s is not None]


def problems(entities: list[dict], names: list[dict] | None, rows: list[dict], script: list[str],
             cfg: dict, draft: bool = False, scene_ids: list[str] | tuple[str, ...] = (),
             roles: Iterable[str] = ()) -> list[str]:  # fmt: skip
    """Task 6's checks (the same as fleet-pass2 bible's) plus: a speaker link is a names.json speaker or empty, and
    an entity linked to a token speaker (the protagonist) has exactly the token's fallback as its label.
    draft: a save before confirm, where a text not written yet (a skipped speaker's blank card) is allowed; only
    confirm needs every text. scene_ids: the chapter's scenes, scaffolding as the worker's checks hold them."""
    guarded = _guarded(names, rows, roles)
    literals = [e["id"] for e in entities] + list(scene_ids)
    out = [
        p["message"]
        for p in pass2rules.bible_problems(
            entities, guarded, script, literals, cfg, pass2rules.exact_case_forms(names)
        )
        if not (draft and p["code"] == "empty")
    ]
    locks = {sp["speaker"]: fb for sp in names or [] if (fb := token_fallback(sp))}
    for e in entities:
        fb = locks.get(e["speaker"] or "")
        if draft and not e["label"].strip():
            continue
        if fb is not None and e["label"].strip() != fb:
            out.append(f"{e['id']}: linked to {fb}, so its label must be exactly '{fb}'")
    allowed = {sp["speaker"] for sp in names or []}
    out += [f"{e['id']}: speaker must be one of names.json's speakers" for e in entities
            if any(s not in allowed for s in _links(e))]  # fmt: skip
    # one script name is one person: two entities linked to it are one person the model split in two
    by_speaker: dict[str, list[str]] = {}
    for e in entities:
        for s in _links(e):
            by_speaker.setdefault(s, []).append(e["id"])
    out += [f"{' and '.join(ids)} are linked to the same name: merge them into one entity"
            for ids in by_speaker.values() if len(ids) > 1]  # fmt: skip
    return out


def shotless(entities: list[dict], seen: dict[str, dict[str, bool]] | None = None) -> list[str]:
    """The ids with no shot pass 2 would get: no spoken shot and no seen scene accepted "On screen" (ADR 0097; the
    maintainer, 2026-12-08: a character only ever seen silent still reaches pass 2)."""
    seen = seen or {}

    def on_screen(e: dict) -> bool:
        return any(s.get("shots") and seen.get(e["id"], {}).get(s["scene"]) is True
                   for s in e.get("seen_suggestions") or [])  # fmt: skip

    by_id = {e["id"]: e for e in entities}
    return [i for i in pass2rules.shotless_ids(entities) if not on_screen(by_id[i])]


def warnings(entities: list[dict], seen: dict[str, dict[str, bool]] | None = None) -> list[str]:
    """What the checks allow but the maintainer should know (final review M5): pass 2 gives each scene the bible
    entities that appear in it, so an entity with no shots never reaches pass 2."""
    return [f"{i} has no shots; pass 2 will never see it" for i in shotless(entities, seen)]


def confirm(
    folder: Path,
    st: BibleState,
    entities: list[dict],
    seen: dict[str, dict[str, bool]] | None = None,
    scene_order: list[str] | None = None,
) -> Path:
    """bible.json's draft_sha256 is the SHA-256 of bible.draft.json's raw bytes (st.draft_sha), never of re-serialised
    JSON: the worker compares it with the hash of the file it reads. The entities go through `with_seen` (ADR 0097):
    `seen` holds the reviewer's answers to the seen suggestions; a seen shot a readable manifest does not list
    (`st.known_shots`, read by bible_state) is not written."""
    path = folder / CONFIRMED
    ents = with_seen(entities, seen or {}, scene_order, st.known_shots)
    write_json_atomic(path, {"schema": "bible-v1", "chapter": st.draft["chapter"], "draft_sha256": st.draft_sha,
                             "model": st.draft["model"], "model_digest": st.draft["model_digest"],
                             "entities": ents})  # fmt: skip
    return path


def frame_url(scene: str, t: float) -> str:
    """The one thumbnail URL the page uses: the frame at t source seconds (a shot's start, a line's start)."""
    return f"/media/{scene}/frame?t={t:.3f}"


def listen_url(scene: str) -> str:
    return f"/scene/{scene}/listen"  # the room has no time parameter: it opens at the scene's start


def entity_strips(
    entities: list[dict],
    scene_order: list[str],
    shots: dict[str, list[dict] | None],
    scene_end: dict[str, float],
) -> dict[str, list[dict]]:
    """Every shot the model placed each entity in, grouped by scene in chapter order: {id: [{scene, listen, frames:
    [{shot, t, end, src}]}]}. `shots` holds listen.read_shots per scene; a shot it lacks keeps its place, without a
    frame. A shot ends where the next one starts, the scene's last at the scene's end (`scene_end`)."""
    pos = {s: i for i, s in enumerate(scene_order)}
    out = {}
    for e in entities:
        groups = []
        for a in sorted(e["appearances"], key=lambda a: pos.get(a["scene"], len(pos))):
            mine = sorted(shots.get(a["scene"]) or [], key=lambda s: s["start"])
            start = {s["shot"]: s["start"] for s in mine}
            nxt = {s["shot"]: n["start"] for s, n in pairwise(mine)}
            if mine:
                nxt[mine[-1]["shot"]] = scene_end.get(a["scene"])
            frames = [{"shot": n, "t": start.get(n), "end": nxt.get(n),
                       "src": frame_url(a["scene"], start[n]) if n in start else None} for n in a["shots"]]  # fmt: skip
            groups.append({"scene": a["scene"], "listen": listen_url(a["scene"]), "frames": frames})
        out[e["id"]] = groups
    return out


def _shot_times(
    scene: str, shot: int, shots: dict[str, list[dict] | None]
) -> tuple[float | None, float | None]:
    """(start, end) of one shot: its start and the next shot's start; None, None for a shot the table does not know."""
    table = sorted(shots.get(scene) or [], key=lambda s: s["start"])
    at = next((i for i, s in enumerate(table) if s["shot"] == shot), None)
    if at is None:
        return None, None
    return table[at]["start"], table[at + 1]["start"] if at + 1 < len(table) else None


def candidate_frames(
    entities: list[dict], shots: dict[str, list[dict] | None]
) -> dict[str, list[dict]]:
    """A speaker-first entity's candidate shots (the bible draft's `candidates`) with the frame the page shows:
    {id: [{scene, shot, line, t, src}]}. A shot listen.read_shots does not know has no frame (t and src None)."""
    out = {}
    for e in entities:
        row = []
        for c in e.get("candidates") or []:
            start, end = _shot_times(c["scene"], c["shot"], shots)  # the lightbox plays start..end
            # final review I1: a place-me candidate carries the time the worker crops at (`t`, source seconds); the
            # page shows that frame for the click. Anything else shows the shot's start.
            own = c.get("t")
            at = own if isinstance(own, int | float) and not isinstance(own, bool) else start
            src = frame_url(c["scene"], at) if at is not None else None
            row.append({**c, "t": at, "end": end, "src": src})
        out[e["id"]] = row
    return out


def line_texts(rows: list[dict] | None) -> dict[str, str]:
    """The script table's text by line key (`event:order`, the key a candidate's `line` holds), tokens shown as their
    stand-in: the caption under a candidate frame (ADR 0083). Empty without the table."""
    return {
        f"{r['scene']}:{r['order']}": _stand_in(r["text"])
        for r in rows or []
        if isinstance(r.get("text"), str)
    }


def _shot_frame(scene: str, shot: int, shots: dict[str, list[dict] | None] | None) -> dict:
    """{t, end, src} of one shot as candidate_frames computes them; all None for a shot the table does not know."""
    start, end = _shot_times(scene, shot, shots or {})
    return {"t": start, "end": end, "src": frame_url(scene, start) if start is not None else None}


def card_frames(
    entities: list[dict],
    strips: dict[str, list[dict]],
    cands: dict[str, list[dict]],
    texts: dict[str, str],
    scene_order: list[str],
    marks: dict[str, dict[str, str]] | None = None,
    shots: dict[str, list[dict] | None] | None = None,
) -> dict[str, list[dict]]:
    """Each card's one frames grid (ADR 0092): every shot it is placed in (entity_strips), every candidate shot
    (candidate_frames) and every shot the reviewer marked (a dropped shot stays listed, unpicked), once each, in story
    order: {id: [{scene, shot, t, end, src, text, picked}]}. text is the candidate's dialogue line ("" when none).
    A marked shot gets its frame from `shots` (listen.read_shots) as candidate_frames does; one `shots` does not know
    has t, end and src None. Malformed mark keys and keys of scenes outside the chapter are skipped."""
    pos = {s: i for i, s in enumerate(scene_order)}
    out = {}
    for e in entities:
        got: dict[tuple[str, int], dict] = {}
        for c in cands.get(e["id"], []):
            got[(c["scene"], c["shot"])] = {
                "scene": c["scene"], "shot": c["shot"], "t": c["t"], "end": c["end"], "src": c["src"],
                "text": texts.get(c.get("line") or "", ""), "picked": False,
            }  # fmt: skip
        for g in strips.get(e["id"], []):
            for f in g["frames"]:
                key = (g["scene"], f["shot"])
                base = got.get(key) or {
                    "scene": g["scene"], "shot": f["shot"], "t": f["t"], "end": f["end"], "src": f["src"],
                    "text": "",
                }  # fmt: skip
                got[key] = {**base, "picked": True}
        for k in (marks or {}).get(e["id"], {}):
            scene, _, num = k.rpartition(":")
            if scene not in pos or not num.isdecimal() or (scene, int(num)) in got:
                continue
            got[(scene, int(num))] = {
                "scene": scene, "shot": int(num), **_shot_frame(scene, int(num), shots),
                "text": "", "picked": False,
            }  # fmt: skip
        out[e["id"]] = sorted(
            got.values(), key=lambda f: (pos.get(f["scene"], len(pos)), f["shot"])
        )
    return out


def _stand_in(text: str) -> str:
    for token, word in pass2rules.TOKEN_FALLBACKS.items():
        text = text.replace(token, word)
    return text


def speaker_cards(
    scenes: list[tuple[str, str]],
    lines: list[dict] | None,
    rows: list[dict] | None,
    names: list[dict] | None,
    per: int = 3,
) -> list[dict] | None:
    """One card per names.json speaker with a timed line in these scenes ((scene, event) in chapter order): up to
    `per` frames at the start of their lines, one per scene before a second from the same scene, in time order. A
    line's speaker is the table's speakerName (the key names.json and the entity link use); `box` is what the room
    says the box shows (listen.scene_lines). Tokens show as their stand-in. None without the script table."""
    if rows is None:
        return None
    if not lines or not names:
        return []
    order = [s for s, _ in scenes]
    by = {(r["scene"], r["order"]): r for r in rows}
    said: dict[str, list[dict]] = {}
    for scene, event in scenes:
        placed, _ = scene_lines(lines, scene, event, rows, names, order)
        for x in sorted(placed, key=lambda x: x["t"]):
            r = by.get((x["event"], x["order"]), {})
            who, text = r.get("speakerName"), r.get("text")
            said.setdefault(who, []).append({
                "scene": scene, "t": x["t"], "end": x["end"], "src": frame_url(scene, x["t"]), "listen": listen_url(scene),
                "text": _stand_in(text) if isinstance(text, str) else "", "box": x["speaker"]})  # fmt: skip
    cards = []
    for sp in names:
        mine = said.get(sp["speaker"], [])
        if not mine:
            continue
        picked, seen = [], set()
        for f in mine:  # the first line of each scene, then the rest, until `per`
            if f["scene"] not in seen and len(picked) < per:
                picked.append(f)
                seen.add(f["scene"])
        picked += [f for f in mine if f not in picked][: per - len(picked)]
        picked.sort(key=lambda f: (order.index(f["scene"]), f["t"]))
        cards.append({"speaker": sp["speaker"], "shown": display_name(sp), "frames": picked})
    return cards


def queue_items(
    folders: dict[str, Path],
    first_scene: dict[str, str],
    store: Store,
    orders: dict[str, list[str]] | None = None,
) -> list[QueueItem]:
    """`orders`: each chapter's scenes in order (bible_state's scene_order)."""
    out = []
    for chapter, folder in folders.items():
        try:
            st = bible_state(folder, chapter, store, (orders or {}).get(chapter))
        # final review M10: skip this chapter with a note (stage 0, ADR 0092), never fail the queue
        except BibleFileError as e:
            out.append(QueueItem(first_scene[chapter], "bible", 0, f"Can't read: {e}",
                                 url=f"/chapter/{chapter}/bible", kind="problem"))  # fmt: skip
            continue
        if st is not None and not st.confirmed:
            out.append(QueueItem(first_scene[chapter], "bible", 5,
                                 f"The story bible for {chapter} is not confirmed yet.",
                                 url=f"/chapter/{chapter}/bible", kind="bible"))  # fmt: skip
        if (
            st is not None
        ):  # ADR 0116: one item per scene; its key stays put while the first open person changes
            order = (orders or {}).get(chapter)
            for scene, items in open_for(st, folder, chapter, store, order).items():
                out.append(QueueItem(scene, "bible", 5, " ".join(open_lines(scene, items)),
                                     url=f"/chapter/{chapter}/bible?open={scene}", kind="bible"))  # fmt: skip
    return out
