"""The chapter story bible's review (spec section 3). fleet-pass2 bible writes <chapter>/bible.draft.json; the
maintainer's edits, merges and splits are corrections (scene: the chapter id, target "bible", value: the whole entity
list) against the draft's SHA-256; Confirm checks them and writes <chapter>/bible.json atomically. bible.json holds the
draft's hash (of the draft file's raw bytes, as the worker checks it), so a new draft makes the bible unconfirmed and
pass 2 stale (its bundle holds the bible slice)."""

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import pass2rules
from .listen import write_json_atomic
from .state import QueueItem
from .store import Store

DRAFT = "bible.draft.json"
CONFIRMED = "bible.json"
TARGET = "bible"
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

    @property
    def skipped(self) -> list[dict]:
        return self.draft.get("skipped") or []


def bible_state(folder: Path, chapter: str, store: Store) -> BibleState | None:
    path = folder / DRAFT
    if not path.is_file():
        return None
    raw = path.read_bytes()
    doc, sha = json.loads(raw), hashlib.sha256(raw).hexdigest()
    rows = [c for c in store.history(chapter) if c.target == TARGET and c.based_on == sha]
    c = store.effective(chapter, TARGET)
    edited = c is not None and c.based_on == sha and c.kind in _EDITS
    entities = c.value if edited else doc["entities"]
    seen = {e["id"] for e in doc["entities"]}
    for r in rows:
        if r.kind in _EDITS:
            seen |= {e["id"] for e in r.value}
    conf = folder / CONFIRMED
    done = json.loads(conf.read_text(encoding="utf-8")) if conf.is_file() else {}
    # an edit made after Confirm leaves bible.json behind, so the bible is unconfirmed again
    same_draft = done.get("draft_sha256") == sha
    confirmed = same_draft and done.get("entities") == entities
    return BibleState(
        doc, sha, entities, edited, confirmed, frozenset(seen), same_draft and not confirmed
    )


def _pos(scene_order: list[str], first: dict) -> tuple[int, int]:
    return scene_order.index(first["scene"]), first["shot"]


def edit(entities: list[dict], id_: str, label: str, full: str, speaker: str | None) -> list[dict]:
    out = copy.deepcopy(entities)
    e = next(x for x in out if x["id"] == id_)
    e["label"], e["full"], e["speaker"] = label.strip(), full.strip(), speaker
    return out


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
    return [x for x in out if x["id"] != drop]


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
    out.append({**copy.deepcopy(e), "id": f"{prefix}-{n:02d}", "label": f"{e['label']} ({n})", "appearances": moved,
                "first": {"scene": moved[0]["scene"], "shot": min(moved[0]["shots"])}})  # fmt: skip
    return sorted(out, key=lambda x: _pos(scene_order, x["first"]))


def problems(entities: list[dict], names: list[dict] | None, rows: list[dict], script: list[str],
             cfg: dict) -> list[str]:  # fmt: skip
    """Task 6's checks (the same as fleet-pass2 bible's) plus: a speaker link is a names.json speaker or empty."""
    guarded = pass2rules.guarded_names(
        [r["speakerName"] for r in rows if isinstance(r.get("speakerName"), str)], names
    )
    literals = [e["id"] for e in entities]
    out = [
        p["message"] for p in pass2rules.bible_problems(entities, guarded, script, literals, cfg)
    ]
    allowed = {sp["speaker"] for sp in names or []}
    out += [f"{e['id']}: speaker must be one of names.json's speakers" for e in entities
            if e["speaker"] is not None and e["speaker"] not in allowed]  # fmt: skip
    return out


def confirm(folder: Path, st: BibleState, entities: list[dict]) -> Path:
    """bible.json's draft_sha256 is the SHA-256 of bible.draft.json's raw bytes (st.draft_sha), never of re-serialised
    JSON: the worker compares it with the hash of the file it reads."""
    path = folder / CONFIRMED
    write_json_atomic(path, {"schema": "bible-v1", "chapter": st.draft["chapter"], "draft_sha256": st.draft_sha,
                             "model": st.draft["model"], "model_digest": st.draft["model_digest"],
                             "entities": entities})  # fmt: skip
    return path


def queue_items(
    folders: dict[str, Path], first_scene: dict[str, str], store: Store
) -> list[QueueItem]:
    out = []
    for chapter, folder in folders.items():
        st = bible_state(folder, chapter, store)
        if st is not None and not st.confirmed:
            out.append(QueueItem(first_scene[chapter], "bible", 5, "bible not confirmed",
                                 url=f"/chapter/{chapter}/bible"))  # fmt: skip
    return out
