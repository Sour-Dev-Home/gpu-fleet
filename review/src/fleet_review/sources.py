"""Pipeline outputs the app reads, each with the sha256 a correction is based on (spec section 2, adapters).

- `<data>/<chapter>/borders.json`: the segmenter's (or the manifest import's) scene borders; spec "borders.json
  contract". A scene's hash covers its own entry only, so re-running one scene does not make its neighbours stale.
- `<data>/<scene>/card-draft.json`: a card job's draft, `{"producer", "frame_times", "card"}`.
"""

import contextlib
import csv
import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import files
from .store import Correction, Store, origin

TIMES_OF_DAY = ("day", "night", "dusk-dawn", "indoors", "unclear")
CARD_KEYS = {"time_of_day", "setting", "lighting", "recurring_people", "recurring_objects"}


class SourceError(Exception):
    """A pipeline file the app cannot use; the message names the file."""


def canonical_sha(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


BORDER_KEYS = ("scene", "event", "kind", "start", "end")


def border_sha(entry: dict) -> str:
    """Hash of the fields that define a scene's border (ADR 0050); reasons, explain, cuts and confidence
    are the producer's explanation and do not make a confirmation stale."""
    return canonical_sha({k: entry.get(k) for k in BORDER_KEYS})


@dataclass(frozen=True)
class SceneBorders:
    chapter: str
    scene: str
    event: str
    kind: str
    start: float
    end: float
    confidence: str
    reasons: tuple[str, ...]
    cuts: tuple[float, ...]
    events: tuple[dict, ...]
    sha256: str
    producer: str
    source: str
    source_sha256: str
    dropped: bool = False  # ADR 0150: "Don't describe"; only a loader that keeps them sets it


DROP = "scene.drop"  # the corrections target of "Don't describe" (ADR 0150)


@dataclass(frozen=True)
class Drop:
    """A live drop row: the scene, its event and the time shown when it was dropped."""

    scene: str
    chapter: str
    event: str
    start: float
    end: float
    correction: Correction


PLACE = (
    "scene.place"  # the corrections target of "Move it here", "Bring back here" and "Add it here"
)
MOVED = "lines.moved.json"  # <chapter>/: the line times of the placed scenes (ADR 0153)


def _live_rows(history: list[Correction], target: str) -> list[Correction]:
    rows = [c for c in history if c.target == target]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    return [c for c in rows if c.kind != "revert" and c.id not in undone]


@dataclass(frozen=True)
class Place:
    """A live place row (ADR 0153): an event's scene, put where its speech is heard."""

    scene: str
    chapter: str
    event: str
    kind: str
    start: float
    end: float
    was: tuple[float, float] | None  # where it was, or was dropped; None: it had no scene
    lines: tuple[dict, ...]  # {order, t, end, score} heard at the new place
    described: str | None  # sha256 of the pass2.json made at the old place
    correction: Correction


def places(store: Store) -> list[Place]:
    """The latest live place row of every (chapter, event), oldest first."""
    out: dict[tuple[str, str], Place] = {}
    for c in _live_rows(store.history(), PLACE):
        v = c.value if isinstance(c.value, dict) else {}
        try:
            was = v.get("was")
            p = Place(
                c.scene,
                str(v["chapter"]),
                str(v["event"]),
                str(v["kind"]),
                float(v["start"]),
                float(v["end"]),
                (float(was[0]), float(was[1])) if was else None,
                tuple(
                    {
                        "order": int(x["order"]),
                        "t": float(x["t"]),
                        "end": float(x["end"]),
                        "score": float(x["score"]),
                    }
                    for x in v["lines"]
                ),
                v.get("described"),
                c,
            )
        except (KeyError, TypeError, ValueError, IndexError):
            continue  # a malformed row places nothing; History still lists it
        out.pop((p.chapter, p.event), None)
        out[(p.chapter, p.event)] = p
    return list(out.values())


def place_entry(scene: str, event: str, kind: str, start: float, end: float) -> dict:
    """What a placed scene's border confirmations are based on."""
    return {"scene": scene, "event": event, "kind": kind, "start": start, "end": end}


def made_elsewhere(data: Path, store: Store, scene: str) -> bool:
    """The scene's pass2.json was made with its event at another place than it has now (ADR 0153). Every place row
    and its revert holds the hash of the pass2.json there was then, which was made where the event was until then."""
    history = store.history()
    rows = [c for c in history if c.target == PLACE]
    path = data / scene / "pass2.json"
    if not rows or not path.is_file():
        return False
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    by_id = {c.id: c for c in rows}
    live: dict[tuple, dict[int, tuple]] = {}  # (chapter, event) -> {place row id: (start, end)}

    def at(key: tuple) -> tuple | None:  # None: where the machine put it
        return live[key][max(live[key])] if live.get(key) else None

    made = None
    for c in rows:
        try:
            v = by_id[c.supersedes].value if c.kind == "revert" else c.value
            key = (v["chapter"], v["event"])
            if made is None and isinstance(c.value, dict) and c.value.get("described") == sha:
                made = (key, at(key))
            if c.kind == "revert":
                live.get(key, {}).pop(c.supersedes, None)
            else:
                live.setdefault(key, {})[c.id] = (v["start"], v["end"])
        except (KeyError, TypeError):
            continue  # a malformed row places nothing
    return made is not None and at(made[0]) != made[1]


def drops(store: Store) -> dict[str, Drop]:
    """Every scene with a drop row that no revert undid and no later place brought back (ADR 0153). A row restored
    by an Undo counts from when the row it copies was made."""
    history = store.history()
    by_id = {c.id: c for c in history}
    back: dict[str, int] = {}
    for c in _live_rows(history, PLACE):
        back[c.scene] = max(origin(c, by_id), back.get(c.scene, 0))
    out = {}
    for c in _live_rows(history, DROP):
        if origin(c, by_id) < back.get(c.scene, 0):
            continue
        v = c.value if isinstance(c.value, dict) else {}
        try:
            out[c.scene] = Drop(
                c.scene,
                str(v["chapter"]),
                str(v["event"]),
                float(v["start"]),
                float(v["end"]),
                c,
            )
        except (KeyError, TypeError, ValueError):
            continue  # a malformed row drops nothing; History still lists it
    return out


def apply_places(scenes: list["SceneBorders"], store: Store) -> list["SceneBorders"]:
    """`scenes` with every placed event where it was put (ADR 0153): over the machine's borders, so a segmenter
    re-run does not undo it. The scene of its id and event moves, else the scene that holds the event, else the
    event is added under its id."""
    out = list(scenes)
    for p in places(store):
        mine = [i for i, s in enumerate(out) if s.chapter == p.chapter]
        if not mine:
            continue
        at = next((i for i in mine if out[i].scene == p.scene and out[i].event == p.event), None)
        if at is None:
            at = next((i for i in mine if out[i].event == p.event), None)
        if at is None and any(out[i].scene == p.scene for i in mine):
            continue  # its id names another event now
        base = out[mine[0] if at is None else at]
        scene = p.scene if at is None else base.scene
        sha = border_sha(place_entry(scene, p.event, p.kind, p.start, p.end))
        if p.correction.based_on != base.source_sha256:
            sha += "|video-changed"
        moved = replace(
            base, scene=scene, event=p.event, kind=p.kind, start=p.start, end=p.end, sha256=sha,
            confidence="high", reasons=(), cuts=(), events=(), dropped=False,
        )  # fmt: skip
        if at is None:
            out.append(moved)
        else:
            out[at] = moved
    return sorted(out, key=lambda s: (s.chapter, s.start))


def mark_dropped(scenes: list["SceneBorders"], store: Store) -> list["SceneBorders"]:
    """`scenes` as the maintainer decided them: placed ones moved or added (ADR 0153), dropped ones marked. A drop
    holds only while the scene id still names its event, so a segmenter re-run that renumbers does not drop another
    scene."""
    scenes = apply_places(scenes, store)
    gone = drops(store)
    return [
        replace(s, dropped=True) if (d := gone.get(s.scene)) and d.event == s.event else s
        for s in scenes
    ]


def write_moved(folder: Path, store: Store) -> None:
    """<chapter>/lines.moved.json, the mirror of the chapter's place rows, for the readers of lines.json (pass 2's
    among them). lines.json stays the segmenter's: its hash, which boxes.json is matched by, does not change."""
    events = {
        p.event: {"scene": p.scene, "lines": list(p.lines)}
        for p in places(store)
        if p.chapter == folder.name
    }
    path = folder / MOVED
    if not events:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(json.dumps({"events": events}, indent=1).encode("utf-8"))
    files.replace(tmp, path)


def moved_events(folder: Path) -> dict:
    """lines.moved.json's events; {} without one. ValueError when it cannot be read."""
    try:
        doc = json.loads((folder / MOVED).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    events = doc.get("events") if isinstance(doc, dict) else None
    if not isinstance(events, dict) or not all(
        isinstance(m, dict)
        and isinstance(m.get("scene"), str)
        and isinstance(m.get("lines"), list)
        and all(isinstance(x, dict) for x in m["lines"])
        for m in events.values()
    ):
        raise ValueError(f"{MOVED}: events are {{scene, lines}}")
    return events


def _heal_moved(data: Path, store: Store) -> None:
    """A lines.moved.json that cannot be read is written again from the log it mirrors (ADR 0153). One that cannot
    be written either stays, and its readers say so."""
    for path in data.glob(f"*/{MOVED}"):
        try:
            moved_events(path.parent)
        except (OSError, ValueError):
            with contextlib.suppress(OSError):
                write_moved(path.parent, store)


def apply_moved(folder: Path, lines: list[dict]) -> list[dict]:
    """lines.json's entries with every placed event's replaced by those heard at its new place. OSError, ValueError,
    KeyError or TypeError when a file cannot be read."""
    events = moved_events(folder)
    if not events:
        return lines
    doc = json.loads((folder / "borders.json").read_text(encoding="utf-8"))
    event_of = {s["scene"]: s.get("event") for s in doc["scenes"]}
    holder = {s.get("event"): s["scene"] for s in doc["scenes"]}
    out = [x for x in lines if x.get("event") not in events]
    for event, m in events.items():
        if event_of.get(m["scene"]) == event:
            name = m["scene"]
        elif event in holder:
            name = holder[event]
        elif m["scene"] not in event_of:
            name = m["scene"]  # an added scene: it is not in borders.json
        else:
            continue  # its id names another event now
        out += [{**x, "scene": name, "event": event} for x in m["lines"]]
    return out


def _scene(path: Path, doc: dict, raw: dict) -> SceneBorders:
    try:
        s = SceneBorders(
            chapter=doc["chapter"],
            scene=raw["scene"],
            event=raw.get("event", ""),
            kind=raw["kind"],
            start=float(raw["start"]),
            end=float(raw["end"]),
            confidence=raw.get("confidence", "high"),
            reasons=tuple(raw.get("reasons", [])),
            cuts=tuple(float(x) for x in raw.get("cuts", [])),
            events=tuple(raw.get("events", [])),
            sha256=border_sha(raw),
            producer=doc["producer"],
            source=doc["source"],
            source_sha256=doc["source_sha256"],
        )
    except (KeyError, TypeError, ValueError) as e:
        raise SourceError(f"{path}: bad scene entry {raw.get('scene', '?')}: {e}") from e
    if s.kind not in ("evt", "movie"):
        raise SourceError(f"{path}: {s.scene}: kind must be evt or movie")
    if not 0 <= s.start < s.end:
        raise SourceError(f"{path}: {s.scene}: start must be before end")
    return s


def load_scenes(
    data: Path, store: Store | None = None, *, keep_dropped: bool = False
) -> list[SceneBorders]:
    """Every chapter's scenes. With a store, leftovers confirmed as scenes (ADR 0090) are appended and dropped
    scenes (ADR 0150) are left out, or with `keep_dropped` kept and marked."""
    out: list[SceneBorders] = []
    docs: dict[str, dict] = {}
    for path in sorted(data.glob("*/borders.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            scenes = doc["scenes"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise SourceError(f"{path}: cannot read: {e}") from e
        out += [_scene(path, doc, raw) for raw in scenes]
        if isinstance(doc, dict) and {"chapter", "source", "source_sha256"} <= doc.keys():
            docs[str(doc["chapter"])] = doc
    if store is not None:
        _heal_moved(data, store)
        out += _leftover_scenes(docs, {s.scene for s in out}, store)
        out = mark_dropped(out, store)
        if not keep_dropped:
            out = [s for s in out if not s.dropped]
    return sorted(out, key=lambda s: (s.chapter, s.start))


def story_scenes(data: Path, store: Store) -> list[SceneBorders]:
    """What names are written and checked from: every placed scene where it is (ADR 0153), dropped ones still in the
    story (ADR 0150). No leftovers: they hold no event."""
    _heal_moved(data, store)
    return apply_places(load_scenes(data), store)


def _leftover_scenes(docs: dict[str, dict], taken: set[str], store: Store) -> list[SceneBorders]:
    from . import leftovers  # leftovers imports this module

    out = []
    for st in leftovers.stretches(store):
        doc = docs.get(st.chapter)
        if st.as_ != "scene" or doc is None or st.id in taken:
            continue
        entry = {"scene": st.id, "event": "", "kind": "leftover", "start": st.start, "end": st.end}
        sha = border_sha(entry)
        if st.correction.based_on != doc["source_sha256"]:
            sha += "|video-changed"  # R6: the video changed since this leftover was confirmed
        taken.add(st.id)
        out.append(
            SceneBorders(
                st.chapter,
                st.id,
                "",
                "leftover",
                st.start,
                st.end,
                "high",
                (),
                (),
                (),
                sha,
                "fleet-review",
                doc["source"],
                doc["source_sha256"],
            )
        )
    return out


def validate_card(card: Any) -> dict:
    if not isinstance(card, dict):
        raise ValueError("a card is a JSON object")  # noqa: TRY004 (the brief's contract is ValueError)
    extra = set(card) - CARD_KEYS
    if extra:
        raise ValueError(f"unexpected card fields: {sorted(extra)}")
    if card.get("time_of_day") not in TIMES_OF_DAY:
        raise ValueError(f"time_of_day must be one of {TIMES_OF_DAY}")
    for key in ("setting", "lighting"):
        if not isinstance(card.get(key), str) or not card[key].strip():
            raise ValueError(f"{key} must be non-empty text")
    people = card.get("recurring_people", [])
    objects = card.get("recurring_objects", [])
    if not isinstance(people, list) or len(people) > 26:
        raise ValueError("recurring_people must be a list of at most 26")
    if not isinstance(objects, list) or not all(isinstance(o, str) and o.strip() for o in objects):
        raise ValueError("recurring_objects must be a list of non-empty text")
    labelled = []
    for i, p in enumerate(people):  # labels belong to code, not to the model or the form
        if (
            not isinstance(p, dict)
            or not isinstance(p.get("appearance"), str)
            or not p["appearance"].strip()
        ):
            raise ValueError("each recurring person needs an appearance")
        labelled.append({"label": chr(ord("A") + i), "appearance": p["appearance"].strip()})
    return {
        "time_of_day": card["time_of_day"],
        "setting": card["setting"].strip(),
        "lighting": card["lighting"].strip(),
        "recurring_people": labelled,
        "recurring_objects": [o.strip() for o in objects],
    }


@dataclass(frozen=True)
class CardDraft:
    scene: str
    card: dict
    frame_times: tuple[float, ...]
    producer: str
    sha256: str


def load_card_draft(data: Path, scene: str) -> CardDraft | None:
    path = data / scene / "card-draft.json"
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        card = validate_card(doc["card"])
        times = tuple(float(t) for t in doc.get("frame_times", []))
        producer = doc["producer"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SourceError(f"{path}: {e}") from e
    return CardDraft(scene, card, times, producer, canonical_sha(card))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def import_manifests(data: Path, chapter: str, source: str, store: Store | None) -> Path:
    """Write <data>/<chapter>/borders.json from cut-scene manifests; with a store, record each border as confirmed
    (the maintainer confirmed these by eye before the app existed)."""
    scenes = []
    for manifest in sorted(data.glob(f"{chapter}-s[0-9][0-9][0-9]/manifest.tsv")):
        with manifest.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        starts = [float(r["start"]) for r in rows]
        ends = [float(r["start"]) + float(r["length"]) for r in rows]
        note = manifest.parent / "source.txt"
        m = re.search(r"event (\S+)", note.read_text(encoding="utf-8")) if note.exists() else None
        scenes.append(
            {
                "scene": manifest.parent.name,
                "event": m.group(1) if m else "",
                "kind": "evt",
                "start": round(min(starts), 3),
                "end": round(max(ends), 3),
                "confidence": "high",
                "reasons": [],
                "cuts": [round(s, 3) for s in sorted(starts)[1:]],
                "events": [],
            }
        )
    doc = {
        "chapter": chapter,
        "source": source,
        "source_sha256": _sha256_file(data / source),
        "producer": "manifest",
        "scenes": scenes,
    }
    out = data / chapter / "borders.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    if store is not None:
        for s in scenes:
            for target in ("start", "end"):
                store.add(
                    s["scene"],
                    f"border.{target}",
                    "confirm",
                    s[target],
                    based_on=border_sha(s),
                    producer="manifest",
                    reason="confirmed by eye before the review app",
                )
    return out
