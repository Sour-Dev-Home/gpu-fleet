"""The scene editor's files (ADR 0100): the draft it owns (pass2-draft.json), the failed answer pass 2 kept
(pass2.failed.json, written by fleet_worker.pass2.run) and, from Task 5, the hand-made pass2.json. app.py turns an
EditError into an HTTP answer; every write is atomic and runs under LOCK."""

import dataclasses
import hashlib
import json
import re
import threading
from datetime import datetime
from itertools import count
from pathlib import Path

from . import files, listen, pass2review, pass2rules
from .media import snap
from .sources import SourceError

FAILED = "pass2.failed.json"
FAILED_SCHEMA = "pass2-failed-v1"
# set-aside files (set_aside): <stem>.json, then <stem>-2.json, -3; none is written over with other bytes
BEFORE_STEM = "pass2.before-hand"  # a model's pass2.json that was in place
HAND_STEM = "pass2.hand"  # a hand-made pass2.json that was in place
DRAFT_STEM = "pass2-draft.old"  # the drafts Start again replaced
BEFORE = f"{BEFORE_STEM}.json"
ASIDE = f"{HAND_STEM}.json"
FAILED_ASIDE = "pass2.failed-before-hand.json"  # the failed answer a Use moved aside (not deleted): Undo puts it back
SEEN = "pass2-draft.seen.json"  # ADR 0147: the draft's hash and the scene's state it last saw
CHANGED_SINCE = "the scene changed since this draft: reload the page"
RELOAD = "the scene changed after the page was loaded: reload the page"
UNDO_REFUSED = "the scene changed since: nothing undone"
UNREADABLE = "pass2.json cannot be read: fix or delete it"
UNUSABLE = "pass2.json cannot be opened as a draft: change its texts on its Pass 2 page"
SPLIT = "This scene's entries are not today's: change its texts on its Pass 2 page."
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


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _parse(raw: bytes) -> dict | None:
    """A file's JSON object, None when it is not one."""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _in_place(scene_dir: Path) -> tuple[bytes | None, dict | None]:
    """pass2.json's bytes and object, (None, None) when there is none. One that does not parse is EditError 409: it
    is never written over."""
    path = scene_dir / listen.MACHINE
    if not path.is_file():
        return None, None
    raw = path.read_bytes()
    doc = _parse(raw)
    if doc is None:
        raise EditError(409, UNREADABLE)
    return raw, doc


def _with_page(machine: dict, sha: str, scene: str, store) -> list[dict]:
    """The file's entries as its Pass 2 page shows them: the reviewed texts and importance saved on these very bytes,
    then an unfinished review over them."""
    texts, _ = pass2review.effective_on(store, scene, pass2review.TEXTS, sha)
    confirmed, _ = pass2review.effective_on(store, scene, pass2review.IMPORTANCE_T, sha)
    reviewed = {e["id"]: e for e in (texts.value if texts else {}).get("entries", [])}
    marks = (confirmed.value if confirmed else {}).get("entries", {})
    unfinished = pass2review.draft_entries(store, scene, sha)
    entries = []
    for e in machine["entries"]:
        new = dict(e)
        said, typed = reviewed.get(e["id"], {}), unfinished.get(e["id"], {})
        for k in ("brief", "full"):
            for source in (said, typed):
                if isinstance(source.get(k), str):
                    new[k] = source[k]
        if e["type"] in pass2rules.PROPOSES:
            if said.get("importance") in pass2rules.IMPORTANCE:
                new["importance"] = said["importance"]
            if e["id"] in marks:
                new["importance"] = marks[e["id"]]["confirmed"]
            if "importance" in typed:
                new["importance"] = typed["importance"]
        entries.append(new)
    return entries


def _page(doc: dict, sha: str, scene: str, store) -> str | None:
    """A digest of the texts and importance the file's Pass 2 page shows; None when they are the file's own."""

    def said(entries) -> list:
        return [[e["id"], e.get("brief"), e.get("full"), e.get("importance")] for e in entries]

    try:
        shown = said(_with_page(doc, sha, scene, store))
        if shown == said(doc["entries"]):
            return None
    except (KeyError, TypeError, AttributeError):
        return None  # entries no page can show: nothing was saved on them
    return _sha(json.dumps(shown, ensure_ascii=False).encode("utf-8"))


# ---- what the draft has seen (ADR 0147) ----
def state_of(scene_dir: Path, scene: str, store) -> dict:
    """Everything about the scene that a Use could lose or silently undo."""
    path = scene_dir / listen.MACHINE
    raw = path.read_bytes() if path.is_file() else None
    return {
        "file": None if raw is None else _sha(raw),
        **_said_on(raw, scene, store),
        "aside": _aside(scene_dir),
    }


def _said_on(raw: bytes | None, scene: str, store) -> dict:
    """What the log holds on a file of these bytes: its page's texts where they differ, and whether a model's file is
    reviewed."""
    doc = None if raw is None else _parse(raw)
    if doc is None:
        return {"page": None, "reviewed": False}
    sha = _sha(raw)
    reviewed = not pass2rules.is_hand(doc) and any(
        pass2review.effective_on(store, scene, t, sha)[0]
        for t in (pass2review.TEXTS, pass2review.IMPORTANCE_T)
    )
    return {"page": _page(doc, sha, scene, store), "reviewed": reviewed}


def _aside(scene_dir: Path) -> list[str]:
    return sorted(_sha(p.read_bytes()) for p in _kept(scene_dir, HAND_STEM))


def token(state: dict) -> str:
    return _sha(json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _record(scene_dir: Path) -> dict | None:
    """The seen file, only when it is about the draft that is there: another draft in its place (renamed back,
    restored, written by a script) has seen nothing."""
    try:
        seen = json.loads((scene_dir / SEEN).read_bytes())
    except (OSError, ValueError, RecursionError):
        return None
    sha = sha_of(scene_dir / listen.DRAFT)
    return seen if isinstance(seen, dict) and sha and seen.get("draft") == sha else None


def must_ask(scene_dir: Path, now: dict) -> bool:
    """Whether a Use needs a yes: the scene is not as the draft saw it. A missing or damaged record of that asks."""
    if now["file"] is None and not now["aside"]:
        return False  # nothing there to lose
    seen = _record(scene_dir)
    return seen is None or {k: v for k, v in seen.items() if k != "draft"} != now


def _forget(scene_dir: Path) -> None:
    """Before anything is moved or a draft replaced, so that a failure half way leaves Use asking."""
    path = scene_dir / SEEN
    if path.is_file():
        path.unlink()


def _saw(scene_dir: Path, state: dict) -> None:
    """Records that the draft now there has seen this state. The draft is always written first."""
    listen.write_json_atomic(scene_dir / SEEN, {**state, "draft": sha_of(scene_dir / listen.DRAFT)})


# ---- set-aside files ----
def _is_name(stem: str, name) -> bool:
    """A set-aside file's name, as set_aside makes them: no path, nothing else (it can come from the client)."""
    return isinstance(name, str) and bool(re.fullmatch(re.escape(stem) + r"(-[0-9]+)?\.json", name))


def _kept(scene_dir: Path, stem: str) -> list[Path]:
    return sorted(p for p in scene_dir.glob(f"{stem}*.json") if _is_name(stem, p.name))


def set_aside(scene_dir: Path, stem: str, raw: bytes, disposable=None) -> str:
    """The one way a file is set aside: the name it is kept under, <stem>.json or the first numbered one free. A file
    with other bytes is never written over, unless disposable(its bytes) says nothing would be lost."""
    for n in count(1):
        name = f"{stem}{f'-{n}' if n > 1 else ''}.json"
        path = scene_dir / name
        if path.exists():
            held = path.read_bytes()
            if held == raw:
                return name
            if disposable is None or not disposable(held):
                continue
        _write_bytes(path, raw)
        return name


def _unused_model(raw: bytes, scene: str, store) -> bool:
    """A model's file with nothing saved on it: a pass 2 run makes one again, so it need not be kept."""
    doc = _parse(raw)
    if doc is None or pass2rules.is_hand(doc):
        return False
    return not any(c.based_on == _sha(raw) for c in store.history(scene))


def swap(scene_dir: Path, scene: str, store, new: bytes | None) -> str | None:
    """The one way pass2.json changes (Use, Stop using, Put back and their Undos): what is in place is set aside, then
    new is written, or the file removed (None). Kept files are copied from, never moved. Returns the name the old file
    is kept under."""
    old, doc = _in_place(scene_dir)
    _forget(scene_dir)
    kept = None
    if old is not None and pass2rules.is_hand(doc):
        kept = set_aside(scene_dir, HAND_STEM, old)
    elif old is not None:
        kept = set_aside(
            scene_dir, BEFORE_STEM, old, lambda held: _unused_model(held, scene, store)
        )
    if new is not None:
        _write_bytes(scene_dir / listen.MACHINE, new)
    elif old is not None:
        (scene_dir / listen.MACHINE).unlink()
    return kept


def draft_from_pass2(machine: dict, sha: str, scene: str, store, cfg: dict) -> dict:
    """A draft of a pass2.json with what its Pass 2 page saved on it."""
    doc = {"schema": "pass2-v2", "scene": machine["scene"], "kind": machine["kind"], "producer": "hand",
           "started_from": "pass2", "snap_t": cfg["snap_t"],
           "flags": [f for f in machine.get("flags", []) if isinstance(f, dict) and f.get("flag") not in ANSWER_FLAGS],
           "entries": _with_page(machine, sha, scene, store)}  # fmt: skip
    if isinstance(machine.get("checks"), dict):
        doc["checks"] = machine["checks"]  # the checks pass 2 used: a hand edit is held to the same
    if "firstLineAt" in machine:
        doc["firstLineAt"] = machine["firstLineAt"]
    return doc


def draft_from_model(ctx: listen.Context, cfg: dict, store) -> dict:
    m, sha = _machine(ctx.scene_dir)
    if m is None or not listen.is_v2(m) or pass2rules.is_hand(m):
        raise EditError(409, "no pass 2 answer to start from")
    doc = draft_from_pass2(m, sha, ctx.view.borders.scene, store, cfg)
    return {**doc, "started_from": "model"}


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


def _new_draft(ctx: listen.Context, doc: dict, seen: dict, *, from_file: bool) -> None:
    """Writes a draft, and records the state as seen only when the draft holds all the work there is: it was made
    from the hand-made file in place, or no set-aside hand file exists and it was made from the file in place or
    there is nothing made or saved by hand. Otherwise Use asks. seen is read before the draft is built, so a change
    meanwhile asks too."""
    try:
        hand = pass2rules.is_hand(_in_place(ctx.scene_dir)[1])
    except EditError:
        hand = True  # unreadable: nobody can say what is in it
    if from_file:
        holds = hand or not seen["aside"]
    else:
        holds = not (hand or seen["page"] or seen["reviewed"] or seen["aside"])
    _forget(ctx.scene_dir)
    listen.write_json_atomic(ctx.scene_dir / listen.DRAFT, doc)
    if holds:
        _saw(ctx.scene_dir, seen)


def create(ctx: listen.Context, cfg: dict, cps: float, origin, store) -> None:
    if origin not in ("model", "failed", "blank"):
        raise EditError(400, "from must be model, failed or blank")
    if (ctx.scene_dir / listen.DRAFT).exists():
        raise EditError(409, "this scene already has a draft")
    seen = state_of(ctx.scene_dir, ctx.view.borders.scene, store)
    if origin == "model":
        doc = draft_from_model(ctx, cfg, store)
    elif origin == "failed":
        doc = draft_from_failed(ctx, cfg, cps)
    else:
        doc = {**_blank(ctx, cfg, cps), "started_from": "blank"}
    _new_draft(ctx, doc, seen, from_file=origin == "model")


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
    seen = _record(ctx.scene_dir)  # for the draft being saved over: only its own record moves on
    listen.write_json_atomic(ctx.scene_dir / listen.DRAFT, listen.apply_entries(doc, entries))
    if seen is not None:
        try:
            _saw(ctx.scene_dir, seen)
        except OSError:
            pass  # the text is saved, so this is no failed Save; the old record is another draft's now, so Use asks
    return found


def payload(ctx: listen.Context, cfg: dict, cps: float, store) -> dict:
    s, v = ctx.view.borders, ctx.view
    now = state_of(
        ctx.scene_dir, s.scene, store
    )  # first: the token never covers more than is shown
    try:
        draft, sha = read_draft(ctx.scene_dir)
        error = None
    except EditError as e:
        draft, sha, error = None, None, str(e)
    machine, _ = _machine(ctx.scene_dir)
    hand = pass2rules.is_hand(machine)
    checks = listen.checks_v2(ctx, draft, cfg) if draft is not None else None
    changed = draft is not None and must_ask(ctx.scene_dir, now)
    again = None  # no draft, no file, or it would only make this draft: nothing to start again from
    if draft is not None and machine is not None:
        try:
            if not _same_draft(_from_file(ctx, cfg, cps, store), draft):
                again = {"why": None}
        except EditError as e:
            again = {"why": str(e)}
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
        "in_use": bool(
            hand and draft is not None and machine.get("based_on") == sha and not changed
        ),
        "changed": changed,
        "seen_draft": _record(ctx.scene_dir) is not None,  # whether "changed since" can be said
        "state": token(now),
        "file": machine is not None,
        "again": again,
        "versions": versions(ctx.scene_dir, s.scene, store),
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


def _same_draft(new: dict, draft: dict) -> bool:
    """Whether starting again would change nothing the person works with. A draft with no checks of its own (blank or
    failed) uses today's; Use wrote those into the file, so there they are no difference."""
    keys = ["entries", "firstLineAt"] + (["checks"] if "checks" in draft else [])
    return all(new.get(k) == draft.get(k) for k in keys)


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


def use(ctx: listen.Context, cfg: dict, cps: float, base, anyway, store) -> dict:
    """The saved draft becomes pass2.json. When the scene is not as the draft saw it, only with anyway: the state the
    page was showing, so a yes covers what the person saw. The failed answer moves to FAILED_ASIDE (the scene is
    written; Undo brings it back)."""
    doc, sha = read_draft(ctx.scene_dir)
    if doc is None:
        raise EditError(404, "no draft for this scene")
    if base != sha:
        raise EditError(409, CHANGED)
    old = _in_place(ctx.scene_dir)[0]  # an unreadable file is refused whatever the answer
    scene = ctx.view.borders.scene
    now = state_of(ctx.scene_dir, scene, store)
    if anyway is not None and anyway != token(now):
        raise EditError(409, RELOAD)
    if anyway is None and must_ask(ctx.scene_dir, now):
        raise EditError(409, CHANGED_SINCE)
    new = hand_doc(ctx, doc, sha, cfg, cps)
    out = (json.dumps(new, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    kept = swap(ctx.scene_dir, scene, store, out)
    failed, aside = ctx.scene_dir / FAILED, ctx.scene_dir / FAILED_ASIDE
    if failed.is_file():
        files.replace(failed, aside)  # moved, not deleted: Undo brings it back exactly
    else:
        aside.unlink(missing_ok=True)  # one left by a Use that was never undone is not this Use's
    # from what was written, never re-read from the log: a page Save landing meanwhile is not vouched for
    seen = {"file": _sha(out), "page": None, "reviewed": False, "aside": _aside(ctx.scene_dir)}
    # one that landed on the replaced file after it was read: nothing is recorded, so the next Use asks
    if _said_on(old, scene, store) == {k: now[k] for k in ("page", "reviewed")}:
        _saw(ctx.scene_dir, seen)
    return {"state": token(seen), **_kept_as(ctx.scene_dir, kept)}


def _same_state(ctx: listen.Context, store, shown, status: str) -> None:
    now = state_of(ctx.scene_dir, ctx.view.borders.scene, store)
    if not isinstance(shown, str) or shown != token(now):
        raise EditError(409, status)


def _kept_bytes(scene_dir: Path, name: str) -> bytes:
    if not (scene_dir / name).is_file():
        raise EditError(409, f"{name} is gone: nothing changed")
    return (scene_dir / name).read_bytes()


def _kept_as(scene_dir: Path, name: str | None) -> dict:
    """What an Undo sends back to get a kept file: its name and hash. A numbered name can be written over later."""
    return {"kept": name, "kept_sha": None if name is None else sha_of(scene_dir / name)}


def _same_kept(scene_dir: Path, name: str, sha) -> None:
    if sha_of(scene_dir / name) != sha or sha is None:
        raise EditError(409, f"{name} changed since: nothing undone")


def undo_swap(ctx: listen.Context, store, action: str, shown, kept, kept_sha) -> None:
    """Undo of Use, Stop using or Put back: kept (None: no file) comes back and what is in place is set aside."""
    named = _is_name(HAND_STEM, kept) or (action != "undo-stop" and _is_name(BEFORE_STEM, kept))
    if not (named or (kept is None and action != "undo-stop")):
        raise EditError(400, "kept must name a file the action set aside")
    _same_state(ctx, store, shown, UNDO_REFUSED)
    raw = None
    if kept is not None:
        raw = _kept_bytes(ctx.scene_dir, kept)
        _same_kept(ctx.scene_dir, kept, kept_sha)
    swap(ctx.scene_dir, ctx.view.borders.scene, store, raw)
    if action != "undo-use":
        return
    failed, aside = ctx.scene_dir / FAILED, ctx.scene_dir / FAILED_ASIDE
    if aside.is_file():
        if failed.exists():  # pass 2 failed again since: its answer is newer than the one set aside
            aside.unlink()
        else:
            files.replace(aside, failed)


def stop(scene_dir: Path, scene: str, store) -> dict:
    """The hand-made pass2.json is set aside, so the next pass 2 run makes the scene again."""
    _, doc = _in_place(scene_dir)
    if doc is None or not pass2rules.is_hand(doc):
        raise EditError(409, "pass2.json is not hand-made")
    return _kept_as(scene_dir, swap(scene_dir, scene, store, None))


def _readable(doc: dict | None) -> bool:
    """Whether a kept file can be put back."""
    return doc is not None and not listen._problem_of(doc, True)


def put_back(ctx: listen.Context, store, name, shown) -> dict:
    """A kept version goes in place. The draft stays, and has not seen it."""
    if not (_is_name(HAND_STEM, name) or _is_name(BEFORE_STEM, name)):
        raise EditError(400, "name must be a kept version")
    _same_state(ctx, store, shown, RELOAD)
    raw = _kept_bytes(ctx.scene_dir, name)
    if not _readable(_parse(raw)):
        raise EditError(409, f"{name} cannot be read: nothing changed")
    if _in_place(ctx.scene_dir)[0] == raw:
        raise EditError(409, f"{name} is already the scene's pass 2")
    return _kept_as(ctx.scene_dir, swap(ctx.scene_dir, ctx.view.borders.scene, store, raw))


def _from_file(ctx: listen.Context, cfg: dict, cps: float, store) -> dict:
    """The draft Start again would make of the file in place, or EditError with the reason it cannot: no dead ends."""
    raw, doc = _in_place(ctx.scene_dir)
    if doc is None:
        raise EditError(409, "there is no pass 2 to start from")
    try:
        if not listen.is_v2(doc) or listen._problem_of(doc, True):
            raise EditError(409, UNUSABLE)
        skeleton = _blank(ctx, cfg, cps)["entries"]
        if [e["id"] for e in doc["entries"]] != [e["id"] for e in skeleton]:
            raise EditError(409, SPLIT)
        new = draft_from_pass2(doc, _sha(raw), ctx.view.borders.scene, store, cfg)
        problems_of(ctx, new, answer_of(new), cfg, draft=False)
    except (pass2rules.SkeletonError, KeyError, TypeError, ValueError, AttributeError) as e:
        raise EditError(409, UNUSABLE) from e
    return new


def start_again(ctx: listen.Context, cfg: dict, cps: float, base, store) -> dict:
    """A new draft from the file in place with its page corrections; the old one is kept beside it."""
    doc, sha = read_draft(ctx.scene_dir)
    if doc is None:
        raise EditError(404, "no draft for this scene")
    if base != sha:
        raise EditError(409, CHANGED)
    seen = state_of(ctx.scene_dir, ctx.view.borders.scene, store)
    new = _from_file(ctx, cfg, cps, store)
    path = ctx.scene_dir / listen.DRAFT
    _forget(ctx.scene_dir)
    kept = set_aside(ctx.scene_dir, DRAFT_STEM, path.read_bytes())
    _new_draft(ctx, new, seen, from_file=True)
    return {"sha": sha_of(path), **_kept_as(ctx.scene_dir, kept)}


def undo_again(ctx: listen.Context, store, shown, sha, kept, kept_sha) -> None:
    """The kept draft comes back, with no record of what it has seen. Refused once the new one was used or changed."""
    if not _is_name(DRAFT_STEM, kept):
        raise EditError(400, "kept must name a kept draft")
    _same_state(ctx, store, shown, UNDO_REFUSED)
    path = ctx.scene_dir / listen.DRAFT
    if not isinstance(sha, str) or sha_of(path) != sha or not (ctx.scene_dir / kept).is_file():
        raise EditError(409, "the draft changed since: nothing undone")
    _same_kept(ctx.scene_dir, kept, kept_sha)
    _forget(ctx.scene_dir)
    files.replace(ctx.scene_dir / kept, path)


def _hidden(rows: list, sha: str) -> bool:
    """Whether corrections saved on this file are behind a later save on another one (the log keeps one row in effect
    per target), so only History shows them."""
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    for target in (pass2review.TEXTS, pass2review.IMPORTANCE_T, pass2review.DRAFT_T):
        live = [c for c in rows if c.target == target and c.kind != "revert" and c.id not in undone]
        if (
            live
            and live[-1].based_on != sha
            and any(
                c.based_on == sha and c.kind == "set" and c.value.get("entries") for c in live[:-1]
            )
        ):
            return True
    return False


def versions(scene_dir: Path, scene: str, store) -> list[dict]:
    """The kept pass2.json versions that are not the one in place. The date is for display: nothing decides on it."""
    path = scene_dir / listen.MACHINE
    current = path.read_bytes() if path.is_file() else None
    rows = store.history(scene)
    out = []
    for p in _kept(scene_dir, HAND_STEM) + _kept(scene_dir, BEFORE_STEM):
        raw = p.read_bytes()
        if raw != current:
            made = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            doc = _parse(raw)
            out.append(
                {
                    "name": p.name,
                    "readable": _readable(doc),
                    "hand": pass2rules.is_hand(doc),
                    "date": made,
                    "hidden": _hidden(rows, _sha(raw)),
                }
            )
    return sorted(out, key=lambda v: (v["date"], v["name"]), reverse=True)


ACTIONS = {
    "start": {"action", "from"},
    "save": {"action", "base", "entries"},
    "use": {"action", "base", "anyway"},
    "undo-use": {"action", "state", "kept", "kept_sha"},
    "stop": {"action"},
    "undo-stop": {"action", "state", "kept", "kept_sha"},
    "put-back": {"action", "name", "state"},
    "undo-put-back": {"action", "state", "kept", "kept_sha"},
    "again": {"action", "base"},
    "undo-again": {"action", "state", "sha", "kept", "kept_sha"},
}


def act(ctx: listen.Context, cfg: dict, cps: float, body: dict, store) -> dict:
    """One POST: the action, then the editor's state as GET gives it, with the action's result (what its Undo
    needs)."""
    action = body.get("action")
    if action not in ACTIONS:
        raise EditError(400, "action must be one of: " + ", ".join(ACTIONS))
    extra = sorted(set(body) - ACTIONS[action])
    if extra:
        raise EditError(400, f"unknown keys: {', '.join(extra)}")
    result: dict = {}
    scene = ctx.view.borders.scene
    with LOCK:
        if action == "start":
            create(ctx, cfg, cps, body.get("from"), store)
        elif action == "save":
            save(ctx, cfg, body.get("base"), body.get("entries"))
        elif action == "use":
            result = use(ctx, cfg, cps, body.get("base"), body.get("anyway"), store)
        elif action == "stop":
            result = stop(ctx.scene_dir, scene, store)
        elif action == "put-back":
            result = put_back(ctx, store, body.get("name"), body.get("state"))
        elif action == "again":
            result = start_again(ctx, cfg, cps, body.get("base"), store)
        elif action == "undo-again":
            state, sha = body.get("state"), body.get("sha")
            undo_again(ctx, store, state, sha, body.get("kept"), body.get("kept_sha"))
        else:
            state, kept = body.get("state"), body.get("kept")
            undo_swap(ctx, store, action, state, kept, body.get("kept_sha"))
        if action in ("stop", "put-back", "again"):  # what the Undo sends back; use made its own
            result["state"] = token(state_of(ctx.scene_dir, scene, store))
        try:
            return {**payload(ctx, cfg, cps, store), "result": result}
        except SourceError as e:
            # the action is done and committed: answer success with the state degraded to empty (the page shows
            # the reason and offers a reload), never a 500 after a write
            return {"draft": None, "draft_sha": None, "draft_error": str(e), "sources": {}, "hand": False,
                    "in_use": False, "changed": False, "seen_draft": False, "state": None, "file": False, "again": None, "versions": [],
                    "checks": None, "problems": [], "result": result}  # fmt: skip
