"""One-shot converter of the listening room's v1 hand drafts to pass2-v2 (spec 2026-12-04 section 11). The v1 file is
kept as pass2-draft.v1.json (never deleted); corrections made on the v1 hash stay in the log and are not shown
(ADR 0055 item 7). Messages name the scene and the key, never draft text."""

import json
from pathlib import Path

# _doc_problem is shared on purpose: the converter must accept exactly the drafts the room itself loads, so the two
# cannot drift apart on what a valid v1 draft is.
from . import files
from .listen import DOC_KEYS, DRAFT, _doc_problem, write_json_atomic
from .pass2rules import FIXED, key_of

V1_COPY = "pass2-draft.v1.json"


class MigrateError(ValueError):
    """A v1 draft that cannot be converted; the message names the scene and the problem, never the text."""


def _fixed(id_: str, type_: str, brief: str, full: str) -> dict:
    return {
        "id": id_,
        "type": type_,
        "importance": FIXED[type_],
        "shots": [],
        "brief": brief,
        "full": full,
    }


def convert(v1: dict) -> dict:
    s = v1["summary"]
    entries: list[dict] = []
    if v1["kind"] == "evt":
        entries.append(_fixed("orientation", "orientation", s["brief"], s["full"]))
        for e in sorted(v1["lines"], key=lambda e: e["order"]):
            k = key_of(e["event"], e["order"])
            entries.append({"id": f"box:{k}", "type": "box", "event": e["event"], "order": e["order"],
                            "label": e.get("label"), "occurrence": e.get("occurrence"), "shots": e.get("shots", []),
                            "importance": None, "brief": e["brief"], "full": e["full"]})  # fmt: skip
    else:
        entries.append(_fixed("card", "card", s["brief"], s["full"]))
        for n, e in enumerate(sorted(v1["lines"], key=lambda e: e.get("at", 0.0)), 1):
            entries.append({"id": f"silent:{n}", "type": "silent", "shots": e.get("shots", []),
                            "after": key_of(e["event"], e["order"]), "at": e.get("at"), "gap": e.get("gap"),
                            "room": e.get("gap"), "importance": None, "brief": e["brief"], "full": e["full"]})  # fmt: skip
        entries.append(_fixed("recap", "recap", "", ""))
    for seq, e in enumerate(entries, 1):
        e["seq"] = seq
    out = {
        "schema": "pass2-v2",
        "scene": v1["scene"],
        "kind": v1["kind"],
        "producer": "hand",
        "migrated_from": V1_COPY,
        "snap_t": v1.get("snap_t"),
        "flags": v1.get("flags", []),
        "entries": entries,
    }
    if "firstLineAt" in v1:
        out["firstLineAt"] = v1["firstLineAt"]
    return out


def _num(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _problem(doc) -> str | None:
    """What stops a v1 draft from converting, in words that quote no draft text."""
    p = _doc_problem(doc, DOC_KEYS)
    if p:
        return p
    if not isinstance(doc.get("scene"), str):
        return "scene is missing or not text"
    for key in ("snap_t", "firstLineAt"):
        if key in doc and doc[key] is not None and not _num(doc[key]):
            return f"{key} is not a number"
    if not isinstance(doc.get("flags", []), list):
        return "flags is not a list"
    for e in doc["lines"]:
        for key in ("at", "gap"):
            if key in e and not _num(
                e[key]
            ):  # null is malformed too: it would sort as no time at all
                return f"a line's {key} is not a number"
        if not isinstance(e.get("shots", []), list):
            return "a line's shots is not a list"
    return None


def migrate_scene(scene_dir: Path) -> str:
    """ "converted", "already v2" or "no draft". MigrateError for a corrupt or unexpected v1 file (left untouched)."""
    path = scene_dir / DRAFT
    name = scene_dir.name
    if not path.is_file():
        return "no draft"
    try:
        raw = path.read_bytes()
        doc = json.loads(raw)
    except OSError as e:
        raise MigrateError(f"{name}: {DRAFT} cannot be read ({type(e).__name__})") from e
    except (
        ValueError
    ) as e:  # includes bad UTF-8; the parser's message can quote text, so it is not passed on
        raise MigrateError(f"{name}: {DRAFT} is not valid JSON") from e
    if isinstance(doc, dict) and doc.get("schema") == "pass2-v2":
        return "already v2"
    if isinstance(doc, dict) and "schema" in doc:
        raise MigrateError(f"{name}: {DRAFT} has an unknown schema (key: schema)")
    problem = _problem(doc)
    if problem:
        raise MigrateError(f"{name}: {DRAFT}: {problem}")
    copy = scene_dir / V1_COPY
    if copy.exists() and copy.read_bytes() != raw:
        raise MigrateError(
            f"{name}: {V1_COPY} already exists with other content; move it aside first"
        )
    tmp = copy.with_name(f".{copy.name}.tmp")
    try:
        tmp.write_bytes(raw)
        files.replace(tmp, copy)
    finally:
        tmp.unlink(missing_ok=True)
    write_json_atomic(path, convert(doc))
    return "converted"
