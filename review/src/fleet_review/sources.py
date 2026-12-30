"""Pipeline outputs the app reads, each with the sha256 a correction is based on (spec section 2, adapters).

- `<data>/<chapter>/borders.json`: the segmenter's (or the manifest import's) scene borders; spec "borders.json
  contract". A scene's hash covers its own entry only, so re-running one scene does not make its neighbours stale.
- `<data>/<scene>/card-draft.json`: a card job's draft, `{"producer", "frame_times", "card"}`.
"""

import csv
import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .store import Correction, Store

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


def drops(store: Store) -> dict[str, Drop]:
    """Every scene with a drop row that no revert undid."""
    rows = [c for c in store.history() if c.target == DROP]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    out = {}
    for c in rows:
        if c.kind == "revert" or c.id in undone:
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


def mark_dropped(scenes: list["SceneBorders"], store: Store) -> list["SceneBorders"]:
    """`scenes` with the dropped ones marked. A drop holds only while the scene id still names its event, so a
    segmenter re-run that renumbers does not drop another scene."""
    gone = drops(store)
    return [
        replace(s, dropped=True) if (d := gone.get(s.scene)) and d.event == s.event else s
        for s in scenes
    ]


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
        out += _leftover_scenes(docs, {s.scene for s in out}, store)
        out = mark_dropped(out, store)
        if not keep_dropped:
            out = [s for s in out if not s.dropped]
    return sorted(out, key=lambda s: (s.chapter, s.start))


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
