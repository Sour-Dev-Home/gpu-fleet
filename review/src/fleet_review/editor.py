"""The scene editor's files (ADR 0100): the draft it owns (pass2-draft.json), the failed answer pass 2 kept
(pass2.failed.json, written by fleet_worker.pass2.run) and, from Task 5, the hand-made pass2.json. app.py turns an
EditError into an HTTP answer; every write is atomic and runs under LOCK."""

import dataclasses
import hashlib
import json
import re
import threading
from pathlib import Path

from . import files, listen, pass2rules
from .media import snap
from .sources import SourceError

FAILED = "pass2.failed.json"
FAILED_SCHEMA = "pass2-failed-v1"
BEFORE = "pass2.before-hand.json"  # the model's pass2.json that a Use replaced
ASIDE = (
    "pass2.hand.json"  # a hand-made pass2.json set aside: Stop using, or replaced by a later Use
)
FAILED_ASIDE = "pass2.failed-before-hand.json"  # the failed answer a Use moved aside (not deleted): Undo puts it back
SHAPE = frozenset({"schema", "extra", "duplicate", "field", "missing"})
SAVE_REFUSES = SHAPE | {
    "importance"
}  # draft=True reports importance only for a value that is not null
SOFT = frozenset({"cap"})  # as pass 2: a text over its cap is flagged, never refused (ADR 0096)
ANSWER_FLAGS = frozenset(
    {
        "pause-needed",
        "gap-overflow",
        "over-cap",
        "no-importance",
        "fragment",
        "setup",
        "cue-sentences",
    }
)  # flags made from the texts, rebuilt on Use
LOCK = threading.Lock()  # one editor write at a time: read, check the hash, write
CHANGED = "the draft changed in another tab: reload"
NO_EDITOR = "the scene editor is for movie and in-engine scenes"


has_editor = pass2rules.has_editor  # the one rule, shared with the queue (pass2review)


V1_DRAFT = f"this scene has a v1 draft, which the scene editor cannot open: {listen.MIGRATE_HINT}"
_AT = re.compile(r"^\$\.entries\[(?:id=([^\]]+)|(\d+))\](?:\.(\w+))?$")


class EditError(Exception):
    """A refusal and its HTTP status. Messages name ids, codes and file names, never text."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def sha_of(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def read_draft(scene_dir: Path) -> tuple[dict | None, str | None]:
    """(the v2 draft, the SHA-256 of the bytes it was read from); (None, None) when there is none. A v1 draft or one
    that does not parse is EditError 409: the editor never overwrites a file it cannot read."""
    path = scene_dir / listen.DRAFT
    if not path.is_file():
        return None, None
    raw = path.read_bytes()
    try:
        doc = json.loads(raw)
    except ValueError as e:
        raise EditError(409, f"{listen.DRAFT} does not parse: fix or delete it") from e
    if not isinstance(doc, dict):
        raise EditError(409, f"{listen.DRAFT} is not a JSON object: fix or delete it")
    if not listen.is_v2(doc):
        raise EditError(409, V1_DRAFT)
    problem = listen._v2_problem(doc, listen.V2_DOC_KEYS)
    if problem:
        raise EditError(409, f"{listen.DRAFT}: {problem}: fix or delete it")
    return doc, hashlib.sha256(raw).hexdigest()


def _left_behind(scene_dir: Path, failed: dict) -> bool:
    """A skipped or cached scene leaves an old failed file behind. The review app cannot recompute pass 2's key (it
    needs the model digest), so: the failed file is old when the scene's model pass2.json has a different key and is
    newer. A failure after that pass2.json is current."""
    try:
        machine = json.loads((scene_dir / listen.MACHINE).read_bytes())
        mine = (scene_dir / FAILED).stat().st_mtime
        theirs = (scene_dir / listen.MACHINE).stat().st_mtime
    except (OSError, ValueError):
        return False
    key = machine.get("key") if isinstance(machine, dict) else None
    return isinstance(key, str) and key != failed.get("key") and mine < theirs


def read_failed(scene_dir: Path) -> dict | None:
    """The failed answer, or None when there is none or a later run has left it behind (stale)."""
    path = scene_dir / FAILED
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_bytes())
    except ValueError as e:
        raise EditError(409, f"{FAILED} does not parse") from e
    ok = (isinstance(doc, dict) and doc.get("schema") == FAILED_SCHEMA and isinstance(doc.get("entries"), list)
          and all(isinstance(e, dict) and isinstance(e.get("id"), str) for e in doc["entries"]))  # fmt: skip
    if not ok:
        raise EditError(409, f"{FAILED} is not a {FAILED_SCHEMA} document")
    return None if _left_behind(scene_dir, doc) else doc


def _machine(scene_dir: Path) -> tuple[dict | None, str | None]:
    loaded = listen.load_machine(
        scene_dir
    )  # SourceError (a 500 naming the file) when malformed, as in the room
    return loaded if loaded is not None else (None, None)


def sources(scene_dir: Path) -> dict:
    """What a draft can start from besides blank: a model's v2 pass2.json, a failed answer."""
    doc, _ = _machine(scene_dir)
    model = doc is not None and listen.is_v2(doc) and not pass2rules.is_hand(doc)
    try:
        failed = read_failed(scene_dir) is not None
    except EditError:
        failed = True  # a file that does not read is still offered: starting from it says why not
    return {"model": model, "failed": failed}


def _blank(ctx: listen.Context, cfg: dict, cps: float) -> dict:
    try:
        return listen.blank_draft_v2(ctx, cfg, cps)
    except listen.NotReady as e:
        raise EditError(409, str(e)) from e


def draft_from_model(ctx: listen.Context, cfg: dict) -> dict:
    m, _ = _machine(ctx.scene_dir)
    if m is None or not listen.is_v2(m) or pass2rules.is_hand(m):
        raise EditError(409, "no pass 2 answer to start from")
    doc = {"schema": "pass2-v2", "scene": m["scene"], "kind": m["kind"], "producer": "hand",
           "started_from": "model", "snap_t": cfg["snap_t"],
           "flags": [f for f in m.get("flags", []) if isinstance(f, dict) and f.get("flag") not in ANSWER_FLAGS],
           "entries": [dict(e) for e in m["entries"]]}  # fmt: skip
    if isinstance(m.get("checks"), dict):
        doc["checks"] = m["checks"]  # the checks pass 2 used: a hand edit is held to the same ones
    if "firstLineAt" in m:
        doc["firstLineAt"] = m["firstLineAt"]
    return doc


def draft_from_failed(ctx: listen.Context, cfg: dict, cps: float) -> dict:
    """The failed answer's texts on today's skeleton (its flags and firstLineAt come from the skeleton; the failed
    file has none). Refused when the skeleton's entries are not the failed answer's."""
    failed = read_failed(ctx.scene_dir)
    if failed is None:
        raise EditError(409, "no failed answer to start from")
    doc = _blank(ctx, cfg, cps)
    if [e["id"] for e in failed["entries"]] != [e["id"] for e in doc["entries"]]:
        raise EditError(
            409, f"{FAILED} was made on other entries than the scene has now: start blank"
        )
    by = {e["id"]: e for e in failed["entries"]}
    entries = []
    for e in doc["entries"]:
        f = by[e["id"]]
        new = {**e, **{k: f[k] if isinstance(f.get(k), str) else "" for k in ("brief", "full")}}
        if e["type"] in pass2rules.PROPOSES:
            new["importance"] = (
                f.get("importance") if f.get("importance") in pass2rules.IMPORTANCE else None
            )
        entries.append(new)
    return {**doc, "started_from": "failed", "entries": entries}


def create(ctx: listen.Context, cfg: dict, cps: float, origin) -> None:
    if origin not in ("model", "failed", "blank"):
        raise EditError(400, "from must be model, failed or blank")
    if (ctx.scene_dir / listen.DRAFT).exists():
        raise EditError(409, "this scene already has a draft")
    if origin == "model":
        doc = draft_from_model(ctx, cfg)
    elif origin == "failed":
        doc = draft_from_failed(ctx, cfg, cps)
    else:
        doc = {**_blank(ctx, cfg, cps), "started_from": "blank"}
    listen.write_json_atomic(ctx.scene_dir / listen.DRAFT, doc)


def skeleton_of(doc: dict) -> list[dict]:
    """The draft's skeleton: its entries without texts, and without importance where the type proposes one."""
    return [{k: v for k, v in e.items() if k not in ("brief", "full")
             and not (k == "importance" and e["type"] in pass2rules.PROPOSES)} for e in doc["entries"]]  # fmt: skip


def answer_of(doc: dict) -> list[dict]:
    return [{"id": e["id"], "brief": e["brief"], "full": e["full"]}
            | ({"importance": e.get("importance")} if e["type"] in pass2rules.PROPOSES else {})
            for e in doc["entries"]]  # fmt: skip


def located(found: list[dict], entries) -> list[dict]:
    """validate_answer's problems with the entry id and field they belong to (None for the whole answer)."""
    out = []
    for p in found:
        m = _AT.match(p["path"])
        eid = field = None
        if m:
            if m.group(1) is not None:
                eid = m.group(1)
            else:
                i = int(m.group(2))
                e = entries[i] if isinstance(entries, list) and i < len(entries) else None
                eid = e.get("id") if isinstance(e, dict) and isinstance(e.get("id"), str) else None
            field = m.group(3)
        out.append({"id": eid, "code": p["code"], "field": field, "message": p["message"]})
    return out


def problems_of(ctx: listen.Context, doc: dict, entries, cfg: dict, *, draft: bool) -> list[dict]:
    found = pass2rules.validate_answer({"entries": entries}, doc["kind"], skeleton_of(doc),
                                       listen.checks_v2(ctx, doc, cfg), cfg, draft=draft)  # fmt: skip
    return located(found, entries)


def save(ctx: listen.Context, cfg: dict, base, entries) -> list[dict]:
    """New texts on the draft's own entries, made on the draft the page loaded (base: its hash). Hard problems are
    kept (the page shows them); only an answer that does not fit the skeleton is refused."""
    doc, sha = read_draft(ctx.scene_dir)
    if doc is None:
        raise EditError(404, "no draft for this scene")
    if base != sha:
        raise EditError(409, CHANGED)
    found = problems_of(ctx, doc, entries, cfg, draft=True)
    refused = [p for p in found if p["code"] in SAVE_REFUSES]
    if refused:
        raise EditError(400, "; ".join(p["message"] for p in refused))
    listen.write_json_atomic(ctx.scene_dir / listen.DRAFT, listen.apply_entries(doc, entries))
    return found


def payload(ctx: listen.Context, cfg: dict, cps: float) -> dict:
    s, v = ctx.view.borders, ctx.view
    try:
        draft, sha = read_draft(ctx.scene_dir)
        error = None
    except EditError as e:
        draft, sha, error = None, None, str(e)
    machine, _ = _machine(ctx.scene_dir)
    hand = pass2rules.is_hand(machine)
    checks = listen.checks_v2(ctx, draft, cfg) if draft is not None else None
    return {
        "scene": {
            "id": s.scene,
            "chapter": s.chapter,
            "kind": s.kind,
            "start": v.start.value,
            "end": v.end.value,
            "clip_start": snap(v.start.value),
        },
        "draft": draft,
        "draft_sha": sha,
        "draft_error": error,
        "sources": sources(ctx.scene_dir),
        "hand": hand,
        "in_use": bool(hand and draft is not None and machine.get("based_on") == sha),
        "checks": dataclasses.asdict(checks) if checks is not None else None,
        "problems": problems_of(ctx, draft, answer_of(draft), cfg, draft=False)
        if draft is not None
        else [],
        "config": cfg,
        "cps": cps,
        "scaffolding": {
            "patterns": pass2rules.SCAFFOLDING_RAW["patterns"],
            "allowed": pass2rules.ALLOWED_TOKENS,
        },
        "no_script": draft is not None and _no_script(ctx, draft),
        # the page blocks Save on exactly these, and flags without refusing the soft ones (editor-plan.js)
        "save_refuses": sorted(SAVE_REFUSES),
        "soft": sorted(SOFT),
    }


def _no_script(ctx: listen.Context, doc: dict) -> bool:
    """Without the script table a draft with no checks of its own gets an empty script: its script-run check would
    pass on nothing. A draft started from the model carries the checks pass 2 used."""
    return ctx.rows is None and not isinstance(doc.get("checks"), dict)


def _write_bytes(path: Path, raw: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(raw)
        files.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def hand_doc(ctx: listen.Context, doc: dict, sha: str, cfg: dict, cps: float) -> dict:
    """The draft as pass2.json (spec section 2), or EditError 400 naming the hard problems' codes only. A draft
    started from the model was never checked against today's skeleton, so its ids must be the scene's now."""
    if [e["id"] for e in doc["entries"]] != [e["id"] for e in _blank(ctx, cfg, cps)["entries"]]:
        raise EditError(400, "the draft still has problems: skeleton")
    if _no_script(ctx, doc):  # as the room and the bible: no table, no script-run check, no write
        raise EditError(400, pass2rules.NO_SCRIPT)
    checks = listen.checks_v2(ctx, doc, cfg)
    found = pass2rules.validate_answer(
        {"entries": answer_of(doc)}, doc["kind"], skeleton_of(doc), checks, cfg
    )
    hard = sorted({p["code"] for p in found if p["code"] not in SOFT})
    if hard:
        raise EditError(400, "the draft still has problems: " + ", ".join(hard))
    entries = [
        {**e, "brief": e["brief"].strip(), "full": e["full"].strip()} for e in doc["entries"]
    ]
    over = [p["message"] for p in found if p["code"] == "cap"]
    flags = [
        f for f in doc.get("flags", []) if isinstance(f, dict) and f.get("flag") not in ANSWER_FLAGS
    ]
    flags += pass2rules.answer_flags(entries, cps, cfg["gap_margin"])
    flags += [{"flag": "over-cap", "reasons": over}] if over else []
    out = {"schema": "pass2-v2", "scene": doc["scene"], "kind": doc["kind"], "producer": "hand", "key": None,
           "model": None, "model_digest": None, "prompt_version": None, "based_on": sha,
           "started_from": doc.get("started_from", "blank"), "checks": dataclasses.asdict(checks),
           "flags": flags, "entries": entries}  # fmt: skip
    if "firstLineAt" in doc:
        out["firstLineAt"] = doc["firstLineAt"]
    out["inputs_sha256"] = (
        inputs_sha256(ctx, cfg, cps) if ctx.rows is not None else None
    )  # ADR 0102
    return out


RATE_FIELDS = frozenset(
    {"fits_chars"}
)  # derived from the speech rate: a new rate is not a new scene (ADR 0102)


def inputs_sha256(ctx: listen.Context, cfg: dict, cps: float) -> str:
    """ADR 0102: SHA-256 of the scene's inputs as the review app sees them: today's skeleton (entries, shots and rooms
    from the borders, the shots and the placed lines) less the rate-derived fields, and the checks (script lines and
    names) a blank draft gets. The borders count through the skeleton: its rooms and shots are measured from them.
    Not pass 2's cache key: that needs the model digest and the bible slice. EditError when the skeleton cannot be
    built."""
    # ADR 0114: the key holds today's merged cue layout, so a rate or cue_min_chars that changes which cues exist is a
    # change (fits_chars itself stays out: a rate that leaves the layout alone is still not a new scene)
    blank = _blank(ctx, cfg, cps)
    skeleton = [{k: v for k, v in e.items() if k not in RATE_FIELDS} for e in skeleton_of(blank)]
    checks = dataclasses.asdict(listen.checks_v2(ctx, blank, cfg))
    doc = {"skeleton": skeleton, "firstLineAt": blank.get("firstLineAt"), "checks": checks}
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_stale(ctx: listen.Context, cfg: dict, cps: float, doc: dict) -> bool:
    """A hand-made pass2.json whose recorded inputs are not today's (ADR 0102). False when it cannot tell: a file
    made before the record, no script table now, or a skeleton that cannot be built."""
    made = doc.get("inputs_sha256")
    if not pass2rules.is_hand(doc) or not isinstance(made, str) or ctx.rows is None:
        return False
    try:
        return inputs_sha256(ctx, cfg, cps) != made
    except EditError:
        return False


def use(ctx: listen.Context, cfg: dict, cps: float, base) -> dict:
    """The saved draft becomes pass2.json. The file it replaces is kept: a model's in BEFORE, a hand-made one in
    ASIDE, so Undo restores exactly what was there. The failed answer moves to FAILED_ASIDE (the scene is written; Undo
    brings it back)."""
    doc, sha = read_draft(ctx.scene_dir)
    if doc is None:
        raise EditError(404, "no draft for this scene")
    if base != sha:
        raise EditError(409, CHANGED)
    new = hand_doc(ctx, doc, sha, cfg, cps)
    path = ctx.scene_dir / listen.MACHINE
    replaced = "none"
    if path.is_file():
        raw = path.read_bytes()
        try:
            old = json.loads(raw)
        except ValueError:
            old = None
        replaced = "hand" if pass2rules.is_hand(old) else "model"
        _write_bytes(ctx.scene_dir / (ASIDE if replaced == "hand" else BEFORE), raw)
    listen.write_json_atomic(path, new)
    failed, aside = ctx.scene_dir / FAILED, ctx.scene_dir / FAILED_ASIDE
    if failed.is_file():
        files.replace(failed, aside)  # moved, not deleted: Undo brings it back exactly
    else:
        aside.unlink(missing_ok=True)  # one left by a Use that was never undone is not this Use's
    return {"sha": sha_of(path), "replaced": replaced}


def undo_use(scene_dir: Path, sha, replaced) -> None:
    if replaced not in ("none", "model", "hand"):
        raise EditError(400, "replaced must be none, model or hand")
    path = scene_dir / listen.MACHINE
    if not isinstance(sha, str) or sha_of(path) != sha:
        raise EditError(409, "pass2.json changed since: nothing undone")
    keep = scene_dir / (BEFORE if replaced == "model" else ASIDE)
    if replaced != "none" and not keep.is_file():
        raise EditError(409, f"{keep.name} is gone: nothing undone")
    if replaced == "none":
        path.unlink()
    else:
        files.replace(keep, path)
    failed, aside = scene_dir / FAILED, scene_dir / FAILED_ASIDE
    if aside.is_file():
        if failed.exists():  # pass 2 failed again since: its answer is newer than the one set aside
            aside.unlink()
        else:
            files.replace(aside, failed)


def stop(scene_dir: Path) -> dict:
    """The hand-made pass2.json moves aside to ASIDE, so the next pass 2 run makes the scene again. The model
    file a Use kept (BEFORE) is not restored."""
    doc, sha = _machine(scene_dir)
    if doc is None or not pass2rules.is_hand(doc):
        raise EditError(409, "pass2.json is not hand-made")
    files.replace(scene_dir / listen.MACHINE, scene_dir / ASIDE)
    return {"sha": sha}


def undo_stop(scene_dir: Path, sha) -> None:
    path, aside = scene_dir / listen.MACHINE, scene_dir / ASIDE
    if path.exists():
        raise EditError(409, "pass 2 wrote this scene again since: nothing undone")
    if not isinstance(sha, str) or sha_of(aside) != sha:
        raise EditError(409, f"{ASIDE} changed since: nothing undone")
    files.replace(aside, path)


ACTIONS = {
    "start": {"action", "from"},
    "save": {"action", "base", "entries"},
    "use": {"action", "base"},
    "undo-use": {"action", "sha", "replaced"},
    "stop": {"action"},
    "undo-stop": {"action", "sha"},
}


def act(ctx: listen.Context, cfg: dict, cps: float, body: dict) -> dict:
    """One POST: the action, then the editor's state as GET gives it, with the action's result (what its Undo
    needs)."""
    action = body.get("action")
    if action not in ACTIONS:
        raise EditError(400, "action must be one of: " + ", ".join(ACTIONS))
    extra = sorted(set(body) - ACTIONS[action])
    if extra:
        raise EditError(400, f"unknown keys: {', '.join(extra)}")
    result: dict = {}
    with LOCK:
        if action == "start":
            create(ctx, cfg, cps, body.get("from"))
        elif action == "save":
            save(ctx, cfg, body.get("base"), body.get("entries"))
        elif action == "use":
            result = use(ctx, cfg, cps, body.get("base"))
        elif action == "undo-use":
            undo_use(ctx.scene_dir, body.get("sha"), body.get("replaced"))
        elif action == "stop":
            result = stop(ctx.scene_dir)
        else:
            undo_stop(ctx.scene_dir, body.get("sha"))
        try:
            return {**payload(ctx, cfg, cps), "result": result}
        except SourceError as e:
            # the action is done and committed: answer success with the state degraded to empty (the page shows
            # the reason and offers a reload), never a 500 after a write
            return {"draft": None, "draft_sha": None, "draft_error": str(e), "sources": {}, "hand": False,
                    "in_use": False, "checks": None, "problems": [], "result": result}  # fmt: skip
