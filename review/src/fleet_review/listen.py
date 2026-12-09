"""The listening room's data (ADR 0054): the player model, a scene's lines and entries, hand drafts, pass 2
corrections, the speech rate and the tuned T.

player-model.json is a second copy of the mod's rules; each value cites the mod ADR, issue or file it comes from, so
drift is visible. Undecided values are the page's switches, their value the default.
"""

import csv
import hashlib
import json
import math
import os
import re
import uuid
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from pathlib import Path

from . import pass2rules
from .chapter import Run, load_run
from .media import snap
from .security import inside
from .sources import SceneBorders, SourceError
from .state import SceneView
from .store import Store

MODEL_KEYS = {"value", "decided", "source", "label", "choices"}


class ModelError(ValueError):
    """player-model.json is missing something the page needs; the message names the entry."""


def check_model(doc: dict) -> None:
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(entries, dict) or not entries:
        raise ModelError("player-model.json has no entries")
    for name, e in entries.items():
        if not isinstance(e, dict):
            raise ModelError(f"{name}: not an object")
        extra = set(e) - MODEL_KEYS
        if extra:
            raise ModelError(f"{name}: unknown fields {sorted(extra)}")
        if not isinstance(e.get("source"), str) or not e["source"].strip():
            raise ModelError(f"{name}: no source")
        if not isinstance(e.get("label"), str) or not e["label"].strip():
            raise ModelError(f"{name}: no label")
        if not isinstance(e.get("decided"), bool):
            raise ModelError(f"{name}: decided must be true or false")
        value = e.get("value")
        if value is None or not isinstance(value, bool | int | float | str):
            raise ModelError(f"{name}: needs a value (the default)")
        if isinstance(value, str):
            choices = e.get("choices")
            if not isinstance(choices, list) or value not in choices:
                raise ModelError(f"{name}: a text value needs choices that include it")
        elif "choices" in e:
            raise ModelError(f"{name}: choices are for text values only")


@cache
def player_model() -> dict:
    raw = resources.files("fleet_review").joinpath("player-model.json").read_text(encoding="utf-8")
    doc = json.loads(raw)
    check_model(doc)
    return doc


DRAFT = "pass2-draft.json"
MACHINE = "pass2.json"
MANIFEST = "manifest.tsv"
NAMES = "names.json"
TARGET = "pass2"  # the corrections log's target for edits to pass2.json
NO_TABLE = "(script table not loaded)"
DOC_KEYS = {"scene", "kind", "producer", "snap_t", "flags", "summary", "lines", "firstLineAt"}
# pass 2 also writes producer ("fleet-pass2", in DOC_KEYS) and names_sha256 (pass 2 plan, Deviations 6)
MACHINE_KEYS = DOC_KEYS | {"key", "model", "model_digest", "prompt_version", "names_sha256"}
V2_DOC_KEYS = {
    "schema",
    "scene",
    "kind",
    "producer",
    "migrated_from",
    "snap_t",
    "flags",
    "entries",
    "firstLineAt",
    "started_from",  # the scene editor's draft: model, failed or blank (ADR 0100)
    "checks",  # a draft started from the model carries the model's checks (ADR 0100)
}
V2_MACHINE_KEYS = V2_DOC_KEYS - {"migrated_from", "snap_t"} | {
    "key",
    "model",
    "model_digest",
    "prompt_version",
    "names_sha256",
    "bible_sha256",
    "checks",
    "windows",  # a split scene's window count (ADR 0099)
    "based_on",  # a hand-made pass2.json: the draft's hash (ADR 0100); producer is "hand"
}
MIGRATE_HINT = "run `fleet-review migrate-drafts` to convert it"
ENTRY_KEYS = {"event", "order", "label", "occurrence", "shots", "brief", "full", "at", "gap"}
T_RANGE = (0.0, 3.0)
CUE = re.compile(r"[A-Za-z0-9_-]{1,64}\.(wav|ogg|mp3)")
CUE_TYPES = {".wav": "audio/wav", ".ogg": "audio/ogg", ".mp3": "audio/mpeg"}


class NotReady(Exception):
    """A draft cannot be made yet; the message says what is missing."""


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def write_json_atomic(path: Path, obj) -> None:
    """A unique temp file, then os.replace: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SourceError(f"{path}: cannot read: {e}") from e


def _config_path(data: Path) -> Path:
    return data / "review" / "pass2-config.json"


def _rate_path(data: Path) -> Path:
    return data / "review" / "speech-rate.json"


def _rate_undo_path(data: Path) -> Path:
    return data / "review" / "speech-rate.prev.json"


class RateChanged(Exception):
    """No speech-rate save to undo, or the file is no longer the one that save wrote (another tab, a hand edit)."""


def load_config(data: Path) -> dict:
    """pass2-config.json's defaults with <data>/review/pass2-config.json laid over them. The data file may hold any
    subset of the same keys (the room writes only snap_t; pass 2 reads the same file); an unknown key is a pipeline
    problem, never ignored."""
    cfg = pass2rules.defaults()
    path = _config_path(data)
    if path.is_file():
        try:
            local = pass2rules.check_config(_read_json(path), str(path), partial=True)
        except ValueError as e:
            raise SourceError(str(e)) from e
        cfg.update(local)
    return cfg


def save_t(data: Path, t) -> dict:
    """Writes snap_t (the T slider's value) into <data>/review/pass2-config.json, keeping the file's other keys."""
    if not _number(t) or not T_RANGE[0] <= t <= T_RANGE[1]:
        raise ValueError(f"snap_t (T) is seconds from {T_RANGE[0]:g} to {T_RANGE[1]:g}")
    path = _config_path(data)
    load_config(data)  # a bad local file raises here and is never written over
    local = _read_json(path) if path.is_file() else {}
    local["snap_t"] = round(float(t), 3)
    write_json_atomic(path, local)
    return load_config(data)


def read_rate(data: Path) -> dict | None:
    path = _rate_path(data)
    if not path.is_file():
        return None
    doc = _read_json(path)
    if not isinstance(doc, dict):
        raise SourceError(f"{path}: not a JSON object")
    return doc


def write_rate(data: Path, body) -> dict:
    if not isinstance(body, dict) or set(body) != {"voice", "rate_setting", "samples"}:
        raise ValueError("the speech rate is {voice, rate_setting, samples}")
    voice, setting, samples = body["voice"], body["rate_setting"], body["samples"]
    if not isinstance(voice, str) or not voice.strip() or len(voice) > 200:
        raise ValueError("voice is the voice's name")
    if not _number(setting) or not 0.1 <= setting <= 10:
        raise ValueError("rate_setting is the speech API's rate, 0.1 to 10")
    if not isinstance(samples, list) or not 1 <= len(samples) <= 500:
        raise ValueError("samples is a list of 1 to 500 utterances")
    chars, seconds = 0, 0.0
    for x in samples:
        ok = (
            isinstance(x, dict)
            and set(x) == {"chars", "seconds"}
            and isinstance(x["chars"], int)
            and not isinstance(x["chars"], bool)
            and x["chars"] > 0
            and _number(x["seconds"])
            and x["seconds"] > 0
        )
        if not ok:
            raise ValueError("a sample is {chars, seconds}, both above 0")
        chars += x["chars"]
        seconds += x["seconds"]
    doc = {
        "voice": voice.strip(),
        "rate_setting": float(setting),
        "chars_per_s": round(chars / seconds, 2),
        "samples": len(samples),
    }
    try:  # what the Undo puts back; an unreadable file is not kept (the Undo then deletes the new one)
        before = read_rate(data)
    except SourceError:
        before = None
    write_json_atomic(_rate_undo_path(data), {"previous": before, "wrote": doc})
    write_json_atomic(_rate_path(data), doc)
    return doc


def undo_rate(data: Path) -> dict | None:
    """Puts back the speech rate the last write_rate replaced (ADR 0093), or deletes the file when there was none.
    Returns what is in effect now (None: no file). One save, one Undo: the record goes with it."""
    record_path = _rate_undo_path(data)
    if not record_path.is_file():
        raise RateChanged("no speech-rate save to undo")
    record = _read_json(record_path)
    if (
        not isinstance(record, dict)
        or set(record) != {"previous", "wrote"}
        or not (record["previous"] is None or isinstance(record["previous"], dict))
    ):
        raise RateChanged(f"{record_path}: not a speech-rate undo record")
    try:
        now = read_rate(data)
    except SourceError:
        now = None
    if now != record["wrote"]:
        raise RateChanged("the speech rate changed since that save: reload the page")
    if record["previous"] is None:
        _rate_path(data).unlink(missing_ok=True)
    else:
        write_json_atomic(_rate_path(data), record["previous"])
    record_path.unlink(missing_ok=True)
    return record["previous"]


def read_shots(scene_dir: Path) -> list[dict] | None:
    """The scene's shots from manifest.tsv (ADR 0052); None when the scene was not cut into shots."""
    path = scene_dir / MANIFEST
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        return pass2rules.merge_shots(rows)
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        csv.Error,
    ) as e:  # csv.Error: e.g. a field over its size limit
        raise SourceError(f"{path}: not a shot manifest: {e}") from e


def table_rows(table: Path | None, events: set[str]) -> list[dict] | None:
    """The script table's rows for these events (local only); None without --table."""
    if table is None:
        return None
    path = table / "script-table.jsonl"
    if not path.is_file():
        return None
    out = []
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError as e:
                raise SourceError(f"{path} line {n} is not JSON") from e
            if (
                isinstance(row, dict)
                and row.get("scene") in events
                and isinstance(row.get("order"), int)
            ):
                out.append(row)
    return out


SPEAKER_KEYS = {"speaker", "box", "forms", "shown_from"}


def read_names(folder: Path) -> list[dict] | None:
    """<chapter>/names.json in pass 2's shape, {chapter, speakers: [{speaker, box, forms, shown_from: {scene, order}
    | null}]}. Pass 2's names page writes it; the room only reads it. None: no names confirmed, so nobody is named."""
    return read_names_and_roles(folder)[0]


def read_names_and_roles(folder: Path) -> tuple[list[dict] | None, list[str]]:
    """read_names and read_roles from one parse of names.json."""
    path = folder / NAMES
    if not path.is_file():
        return None, []
    doc = _read_json(path)
    shape_ok = isinstance(doc, dict) and set(doc) in (
        {"chapter", "speakers"},
        {"chapter", "speakers", "roles"},
    )
    speakers = doc["speakers"] if shape_ok else None
    if not isinstance(speakers, list):
        raise SourceError(f"{path}: names.json is {{chapter, speakers}}")
    for sp in speakers:
        at = sp.get("shown_from") if isinstance(sp, dict) else None
        ok = (
            isinstance(sp, dict)
            # exact_case (ADR 0086) is written only when true
            and (set(sp) == SPEAKER_KEYS or (set(sp) == SPEAKER_KEYS | {"exact_case"} and sp["exact_case"] is True))
            and isinstance(sp["speaker"], str)
            and sp["speaker"].strip() != ""  # an empty guarded name would match every text
            and isinstance(sp["box"], str)
            and isinstance(sp["forms"], list)
            and all(isinstance(f, str) and f.strip() != "" for f in sp["forms"])
            and (at is None or (isinstance(at, dict) and set(at) == {"scene", "order"}
                                and isinstance(at["scene"], str) and isinstance(at["order"], int)))
        )  # fmt: skip
        if not ok:
            raise SourceError(
                f"{path}: a speaker is {{speaker, box, forms, shown_from: {{scene, order}} or null}}"
            )
    roles = doc.get("roles", [])
    if not (
        isinstance(roles, list)
        and all(isinstance(r, str) and any(r == sp["speaker"] for sp in speakers) for r in roles)
    ):
        raise SourceError(f"{path}: roles must be speakers of names.json")
    return speakers, list(roles)


def read_roles(folder: Path) -> list[str]:
    """names.json's roles (ADR 0070): speakers whose box shows a role from line 1, so they are not guarded."""
    return read_names_and_roles(folder)[1]


def box_text(
    names: list[dict] | None, scene_order: list[str], scene: str, speaker: str | None, order: int
) -> str | None:
    """What a line's box shows, from names.json only (never the table: the game can show another name than the
    table's speakerName): the name from its shown_from line on, earlier scenes of the chapter included; the box's own
    text before that. None without names.json, a speakerName or an entry for it."""
    if names is None or speaker is None:
        return None
    sp = next((x for x in names if x["speaker"] == speaker), None)
    if sp is None:
        return None
    at = sp["shown_from"]
    shown = sp["box"]
    if at is not None and at["scene"] in scene_order and scene in scene_order:
        a, b = scene_order.index(at["scene"]), scene_order.index(scene)
        if a < b or (a == b and at["order"] <= order):
            shown = sp["speaker"]
    # the mod swaps an allowed token for the player's name, or its fallback word when none was typed; the room
    # says the fallback, never the raw token. A speaker's box opens the utterance, so it is sentence-cased.
    fallback = pass2rules.TOKEN_FALLBACKS.get(shown)
    return fallback[:1].upper() + fallback[1:] if fallback else shown


def _doc_problem(doc, allowed: set[str]) -> str | None:
    if not isinstance(doc, dict):
        return "not a JSON object"
    extra = sorted(set(doc) - allowed)
    if extra:
        return f"unknown keys: {', '.join(extra)}"
    if doc.get("kind") not in ("evt", "movie"):
        return "kind must be evt or movie"
    s = doc.get("summary")
    if not (
        isinstance(s, dict)
        and set(s) == {"brief", "full"}
        and all(isinstance(v, str) for v in s.values())
    ):
        return "summary is {brief, full}"
    if not isinstance(doc.get("lines"), list):
        return "lines is a list"
    for e in doc["lines"]:
        if not isinstance(e, dict):
            return "a line entry is an object"
        extra = sorted(set(e) - ENTRY_KEYS)
        if extra:
            return f"a line entry has unknown keys: {', '.join(extra)}"
        if not (isinstance(e.get("event"), str) and isinstance(e.get("order"), int)
                and isinstance(e.get("brief"), str) and isinstance(e.get("full"), str)):  # fmt: skip
            return "a line entry needs event, order, brief and full"
    return None


def is_v2(doc) -> bool:
    return isinstance(doc, dict) and doc.get("schema") == "pass2-v2"


def _v2_problem(doc: dict, allowed: set[str]) -> str | None:
    extra = sorted(set(doc) - allowed)
    if extra:
        return f"unknown keys: {', '.join(extra)}"
    if doc.get("kind") not in ("evt", "movie") or not isinstance(doc.get("entries"), list):
        return "a pass2-v2 document is {kind, entries: [...]}"
    for e in doc["entries"]:
        if not (isinstance(e, dict) and isinstance(e.get("id"), str) and e.get("type") in pass2rules.TYPES
                and isinstance(e.get("brief"), str) and isinstance(e.get("full"), str)):  # fmt: skip
            return "an entry needs id, a known type, brief and full"
    return None


def _problem_of(doc, machine: bool) -> str | None:
    if is_v2(doc):
        return _v2_problem(doc, V2_MACHINE_KEYS if machine else V2_DOC_KEYS)
    return _doc_problem(doc, MACHINE_KEYS if machine else DOC_KEYS)


def load_doc(path: Path, machine: bool) -> dict | None:
    """A hand draft (machine=False) or pass 2's output; None when absent; SourceError when malformed."""
    if not path.is_file():
        return None
    doc = _read_json(path)
    problem = _problem_of(doc, machine)
    if problem:
        raise SourceError(f"{path}: {problem}")
    return doc


def load_machine(scene_dir: Path) -> tuple[dict, str] | None:
    """pass2.json and the SHA-256 of the bytes it was read from: corrections are based on the file as written (not
    canonical JSON), and one read means the hash is of the document that was checked. None when absent."""
    path = scene_dir / MACHINE
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        doc = json.loads(raw)
    except (OSError, ValueError) as e:
        raise SourceError(f"{path}: cannot read: {e}") from e
    problem = _problem_of(doc, True)
    if problem:
        raise SourceError(f"{path}: {problem}")
    return doc, hashlib.sha256(raw).hexdigest()


def scene_lines(
    run_lines: list[dict] | None,
    scene: str,
    event: str,
    rows: list[dict] | None,
    names: list[dict] | None = None,
    scene_order: list[str] | tuple = (),
) -> tuple[list[dict], list[dict]]:
    """(placed, unplaced). Placed: the scene's lines.json entries (heard, so voiced: the lines the recording played),
    with the table's label, the occurrence counted among them (pass2rules.occurrences) and the speaker the box shows
    (box_text, names.json only). Unplaced: the table's lines for the scene's event that lines.json lacks (unvoiced
    lines, untaken branches), with no occurrence; without the table, the orders missing between the placed ones,
    text unknown."""
    by = {(r["scene"], r["order"]): r for r in rows or []}
    order = list(scene_order)

    def who(r: dict, o: int) -> str | None:
        return box_text(names, order, scene, r.get("speakerName"), o)

    mine = sorted((x for x in run_lines or [] if x["scene"] == scene), key=lambda x: x["order"])
    placed = []
    for x in mine:
        r = by.get((x["event"], x["order"]), {})
        placed.append({**x, "label": r.get("label"), "speaker": who(r, x["order"]), "voiced": True})
    placed = pass2rules.occurrences(placed)
    have = {(x["event"], x["order"]) for x in placed}
    if rows is not None:
        mine = sorted((r for r in rows if r["scene"] == event), key=lambda r: r["order"])
        unplaced = [
            {
                "event": r["scene"],
                "order": r["order"],
                "label": r.get("label"),
                "speaker": who(r, r["order"]),
                "voiced": bool(r.get("voice")) if r.get("source") == "evt" else None,
                "text": r["text"] if isinstance(r.get("text"), str) else None,
            }
            for r in mine
            if (r["scene"], r["order"]) not in have
        ]
        return placed, unplaced
    orders = sorted(x["order"] for x in placed if x["event"] == event)
    unplaced = [
        {"event": event, "order": o, "label": None, "speaker": None, "voiced": None, "text": None}
        for o in range(orders[0] + 1, orders[-1])
        if (event, o) not in have
    ] if orders else []  # fmt: skip
    return placed, unplaced


@dataclass(frozen=True)
class Context:
    """What the room needs about one scene; built per request (files are re-read, as everywhere in the app)."""

    view: SceneView
    scene_dir: Path
    run: Run
    rows: (
        list[dict] | None
    )  # the script table's rows for the chapter's events; None without --table
    names: list[dict] | None  # <chapter>/names.json; None: nobody is named
    order: list[str]  # the chapter's scenes in time order
    roles: list[str] = field(default_factory=list)  # names.json's roles: not guarded (ADR 0070)


def context(
    data: Path, scenes: list[SceneBorders], view: SceneView, folder: Path, table: Path | None
) -> Context:
    s = view.borders
    mine = sorted((x for x in scenes if x.chapter == s.chapter), key=lambda x: x.start)
    names, roles = read_names_and_roles(folder)
    return Context(
        view=view,
        scene_dir=inside(data, data / s.scene),  # PermissionError if a scene id escapes --data
        run=load_run(folder, s.source_sha256),
        rows=table_rows(table, {x.event for x in mine}),
        names=names,
        order=[x.scene for x in mine],
        roles=roles,
    )


def blank_draft(ctx: Context, cfg: dict) -> dict:
    """The join of the scene's shots to its placed lines at the current T, with empty texts."""
    s = ctx.view.borders
    if ctx.run.lines is None:
        raise NotReady("a draft needs lines.json: no segmenter run yet")
    shots = read_shots(ctx.scene_dir)
    if shots is None:
        raise NotReady("a draft needs the scene's shots: run fleet-segment shots (manifest.tsv)")
    placed, _ = scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    j = pass2rules.join(s.kind, ctx.view.start.value, ctx.view.end.value, placed, shots, cfg)
    doc = {
        "scene": s.scene,
        "kind": s.kind,
        "producer": "hand",
        "snap_t": cfg["snap_t"],
        "flags": j["flags"],
        "summary": {"brief": "", "full": ""},
        "lines": [{**g, "brief": "", "full": ""} for g in j["lines"]],
    }
    if "firstLineAt" in j:
        doc["firstLineAt"] = j["firstLineAt"]
    return doc


def check(ctx: Context, doc: dict, texts: dict, cfg: dict, allow_empty: bool) -> list[str]:
    """Pass 2's checks on texts meant for doc: exactly its groups, the caps, the names, the script runs. The room's
    texts are checked for shape, put in pass 2's answer shape and validated; the problems' messages are returned."""
    problem = pass2rules.texts_problem(texts)
    if problem:
        return [problem]
    s = ctx.view.borders
    rows = ctx.rows
    keys = [(e["event"], e["order"]) for e in doc["lines"]]
    scene_rows = [r for r in rows or [] if r["scene"] == s.event]
    orders = [r["order"] for r in scene_rows] or [
        x["order"] for x in ctx.run.lines or [] if x["scene"] == s.scene
    ]
    speakers = [r["speakerName"] for r in rows or [] if isinstance(r.get("speakerName"), str)]
    found = pass2rules.validate(
        pass2rules.as_doc(texts),
        [pass2rules.key_of(e, o) for e, o in keys],
        pass2rules.shown_names(
            ctx.names, ctx.order, s.scene, min(orders) if orders else None, keys,
            cfg["summary_before_line1"],
        ),
        pass2rules.guarded_names(speakers, ctx.names, ctx.roles),
        [r["text"] for r in scene_rows if isinstance(r.get("text"), str)] if rows is not None else None,
        cfg,
        allow_empty=allow_empty,
        exact=pass2rules.exact_case_forms(ctx.names),
    )  # fmt: skip
    return [p["message"] for p in found]


def texts_of(doc: dict) -> dict:
    return {
        "summary": dict(doc["summary"]),
        "lines": [{k: e[k] for k in pass2rules.LINE_FIELDS} for e in doc["lines"]],
    }


def same_texts(a: dict, b: dict) -> bool:
    def norm(t: dict):
        return t["summary"], sorted(
            (e["event"], e["order"], e["brief"], e["full"]) for e in t["lines"]
        )

    return norm(a) == norm(b)


def apply_texts(doc: dict, texts: dict, cfg: dict, cps: float) -> dict:
    """New texts on the draft's own groups (code owns keys and shots); movie gap flags recomputed."""
    by = {pass2rules.key_of(e["event"], e["order"]): e for e in texts["lines"]}
    lines = []
    for e in doc["lines"]:
        t = by[pass2rules.key_of(e["event"], e["order"])]
        lines.append({**e, "brief": t["brief"], "full": t["full"]})
    flags = [f for f in doc.get("flags", []) if f.get("flag") != "gap-overflow"]
    if doc["kind"] == "movie":
        flags += pass2rules.gap_flags(lines, cps, cfg["gap_margin"])
    return {**doc, "summary": dict(texts["summary"]), "lines": lines, "flags": flags}


defaults = pass2rules.defaults


def checks_v2(ctx: Context, doc: dict, cfg: dict) -> pass2rules.Checks:
    """pass2.json carries the checks pass 2 used; a hand draft gets the same checks built from the room's context."""
    if isinstance(doc.get("checks"), dict):
        return pass2rules.Checks(**doc["checks"])
    s = ctx.view.borders
    rows = [r for r in ctx.rows or [] if r["scene"] == s.event]
    orders = [r["order"] for r in rows] or [
        x["order"] for x in ctx.run.lines or [] if x["scene"] == s.scene
    ]
    first, last = (min(orders), max(orders)) if orders else (None, None)
    shown = {e["id"]: pass2rules.shown_by(ctx.names, ctx.order, s.scene, *pass2rules.anchor_of(e, first, last))
             for e in doc["entries"]}  # fmt: skip
    script = [r["text"] for r in rows if isinstance(r.get("text"), str)]
    keys = [pass2rules.key_of(s.event, o) for o in orders]
    marks = ["???"] if any("???" in t for t in script) else []
    speakers = [r["speakerName"] for r in ctx.rows or [] if isinstance(r.get("speakerName"), str)]
    return pass2rules.Checks(pass2rules.guarded_names(speakers, ctx.names, ctx.roles), shown, script,
                             [e["id"] for e in doc["entries"] if not e["id"].isalpha()] + keys + [s.event, s.scene],
                             marks, pass2rules.exact_case_forms(ctx.names))  # fmt: skip


def check_v2(ctx: Context, doc: dict, entries, cfg: dict, allow_empty: bool) -> list[str]:
    """Pass 2's v2 rules on an answer for doc's skeleton; the problems' messages (they name entries, never text)."""
    skeleton = [{k: v for k, v in e.items() if k not in ("brief", "full")
                 and not (k == "importance" and e["type"] in pass2rules.PROPOSES)} for e in doc["entries"]]  # fmt: skip
    found = pass2rules.validate_answer({"entries": entries}, doc["kind"], skeleton, checks_v2(ctx, doc, cfg), cfg,
                                       draft=allow_empty)  # fmt: skip
    if ctx.rows is None:
        found.append({"path": "$", "code": "no-script", "message": pass2rules.NO_SCRIPT})
    return [p["message"] for p in found]


def blank_draft_v2(ctx: Context, cfg: dict, cps: float) -> dict:
    s = ctx.view.borders
    if ctx.run.lines is None:
        raise NotReady("a draft needs lines.json: no segmenter run yet")
    shots = read_shots(ctx.scene_dir)
    if shots is None:
        raise NotReady("a draft needs the scene's shots: run fleet-segment shots (manifest.tsv)")
    placed, unplaced = scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    sk = pass2rules.build_skeleton(s.kind, ctx.view.start.value, ctx.view.end.value, placed,
                                   [u for u in unplaced if u["text"] is not None], shots, cfg, cps)  # fmt: skip
    entries = [{**e, "brief": "", "full": ""} | ({"importance": None} if e["type"] in pass2rules.PROPOSES else {})
               for e in sk["entries"]]  # fmt: skip
    doc = {"schema": "pass2-v2", "scene": s.scene, "kind": s.kind, "producer": "hand", "snap_t": cfg["snap_t"],
           "flags": sk["flags"], "entries": entries}  # fmt: skip
    if sk["firstLineAt"] is not None:
        doc["firstLineAt"] = sk["firstLineAt"]
    return doc


def apply_entries(doc: dict, entries: list[dict]) -> dict:
    """New texts (and importance, where the type proposes one) on the draft's own entries: code owns ids, anchors,
    shots and order, as apply_texts does for a v1 draft. entries has been through check_v2."""
    by = {e["id"]: e for e in entries}
    out = []
    for e in doc["entries"]:
        t = by[e["id"]]
        new = {**e, "brief": t["brief"], "full": t["full"]}
        if e["type"] in pass2rules.PROPOSES and "importance" in t:
            new["importance"] = t["importance"]
        out.append(new)
    return {**doc, "entries": out}


def same_entries(machine: dict, entries: list[dict]) -> bool:
    """True when the answer is the document's own texts and importance (a confirm, not an edit)."""
    by = {e["id"]: e for e in entries}
    for e in machine["entries"]:
        m = by[e["id"]]
        if m["brief"] != e["brief"] or m["full"] != e["full"]:
            return False
        if e["type"] in pass2rules.PROPOSES and m.get("importance") != e.get("importance"):
            return False
    return True


def machine_state(store: Store, scene: str, machine_sha: str | None) -> tuple[dict | None, bool]:
    """(the corrected texts in effect, stale): a correction counts only against the pass2.json file it was made on
    (machine_sha: the SHA-256 of that file's bytes, from load_machine)."""
    c = store.effective(scene, TARGET)
    if c is None or machine_sha is None:
        return None, False
    if c.based_on != machine_sha:
        return None, True
    return c.value, False


def cue_files(folder: Path | None) -> dict[str, Path]:
    """The cue folder's sound files by name: an allow-list, so a request's name is only ever looked up."""
    if folder is None or not folder.is_dir():
        return {}
    return {p.name: p for p in sorted(folder.iterdir()) if p.is_file() and CUE.fullmatch(p.name)}


def payload(ctx: Context, data: Path, store: Store, cues: list[str]) -> dict:
    """GET /api/scene/{scene}/listen. Carries speaker names and unvoiced lines from the table: served to the local
    page only, never cached (Cache-Control: no-store)."""
    v, s = ctx.view, ctx.view.borders
    cfg = load_config(data)
    rate = read_rate(data)
    placed, unplaced = scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    shots = read_shots(ctx.scene_dir)
    scene_rows = [r for r in ctx.rows or [] if r["scene"] == s.event]
    draft = machine = machine_sha = draft_error = machine_error = None
    try:
        draft = load_doc(ctx.scene_dir / DRAFT, machine=False)
    except SourceError as e:
        draft_error = str(e)
    try:
        got = load_machine(ctx.scene_dir)
        if got is not None:
            machine, machine_sha = got
    except SourceError as e:
        machine_error = str(e)
    corrected, stale = machine_state(store, s.scene, machine_sha)
    notes = list(ctx.run.notes)
    if ctx.rows is None:
        notes.append("start fleet-review with --table to hear speaker names and unvoiced lines")
    if ctx.names is None:
        notes.append(
            "no names.json for this chapter yet: no speaker names are said, and a text may name nobody"
        )
    if shots is None:
        notes.append("no manifest.tsv for this scene: a draft and the T preview need its shots")
    if stale:
        notes.append(
            "pass 2 ran again since your last edit; the edit is kept in the log but not shown"
        )
    return {
        "scene": s.scene,
        "event": s.event,
        "kind": s.kind,
        "chapter": s.chapter,
        "start": v.start.value,
        "clip_start": snap(v.start.value),
        "end": v.end.value,
        "table": ctx.rows is not None,
        "lines": placed,
        "unplaced": unplaced,
        "shots": shots,
        "draft": draft,
        "draft_error": draft_error,
        "machine": machine,
        "machine_error": machine_error,
        "corrected": corrected,
        "config": cfg,
        "cps": pass2rules.speech_cps(rate, cfg),
        "rate": rate,
        "model": player_model()["entries"],
        "pass2_built": False,
        "scaffolding": pass2rules.SCAFFOLDING_RAW["patterns"],
        "allowed_tokens": pass2rules.ALLOWED_TOKENS,
        "token_fallbacks": pass2rules.TOKEN_FALLBACKS,
        "marks": ["???"] if any("???" in (r.get("text") or "") for r in scene_rows) else [],
        "cues": cues,
        "notes": notes,
    }
