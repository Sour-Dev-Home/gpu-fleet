"""Pass 2's code-side rules (ADR 0053), shared with the listening room (ADR 0054, 0055).

Pure functions over plain data: the join (shots to lines), the gap check, the names and the text checks. Pass 2 runs
in the worker package, which cannot import fleet-review: it keeps its own copy of these rules, and both copies are
pinned to the same golden files (review/tests/golden/pass2/join-*.json and validate-*.json, in pass 2's shapes), the
only link between them. The provisional numbers live in pass2-config.json beside this file; pass 2 reads the same file
and keys. A T tuned in the room goes to <data>/review/pass2-config.json as snap_t.
"""

import json
import math
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from importlib import resources
from itertools import pairwise

CONFIG_KEYS = (
    "snap_t", "summary_brief_cap", "summary_full_cap", "line_brief_cap", "line_full_cap", "gap_margin",
    "fallback_cps", "low_score", "near_boundary", "script_run_words", "summary_before_line1",
    "orientation_brief_cap", "orientation_full_cap", "box_brief_cap", "box_full_cap",
    "silent_brief_cap", "silent_full_cap", "choice_brief_cap", "choice_full_cap",
    "card_brief_cap", "card_full_cap", "recap_brief_cap", "recap_full_cap",
    "silent_min", "silent_shot_min", "cue_min_chars", "bible_label_cap", "bible_full_cap", "bible_candidates",
)  # fmt: skip
TUNABLE = ("snap_t",)  # the values the room may write to <data>/review/pass2-config.json
LINE_FIELDS = ("event", "order", "brief", "full")  # a line entry of the room's texts
NO_SCRIPT = "the script-run check needs the script table: start fleet-review with --table"
SCHEMA = "the texts are not {summary: {brief, full}, lines: [{key, brief, full}]}"


def check_config(doc, where: str, partial: bool) -> dict:
    """A pass 2 config object, as pass 2's load_config checks it: only CONFIG_KEYS (a typo must not fall back to a
    default silently), every key unless partial (the data folder's file may hold a subset), numbers of 0 or more,
    and summary_before_line1 true or false."""
    if not isinstance(doc, dict):
        raise ValueError(f"{where} is not a JSON object")  # noqa: TRY004 (callers catch ValueError)
    extra = sorted(set(doc) - set(CONFIG_KEYS))
    if extra:
        raise ValueError(f"{where} has unknown keys: {', '.join(extra)}")
    missing = [k for k in CONFIG_KEYS if k not in doc]
    if missing and not partial:
        raise ValueError(f"{where} has missing keys: {', '.join(missing)}")
    for k, v in doc.items():
        if k == "summary_before_line1":
            if not isinstance(v, bool):
                raise ValueError(f"{where}: {k} must be true or false")
        elif isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{where}: {k} must be a number of 0 or more")
    return doc


def defaults() -> dict:
    raw = resources.files("fleet_review").joinpath("pass2-config.json").read_text(encoding="utf-8")
    return check_config(json.loads(raw), "pass2-config.json", partial=False)


def key_of(event: str, order: int) -> str:
    return f"{event}:{order}"


def merge_shots(rows: list[dict]) -> list[dict]:
    """A shot's pieces go together; its time is its first piece's start."""
    first: dict[int, tuple[int, float]] = {}
    for r in rows:
        shot, piece, start = int(r["shot"]), int(r["piece"]), float(r["start"])
        if shot not in first or piece < first[shot][0]:
            first[shot] = (piece, start)
    return [{"shot": s, "start": first[s][1]} for s in sorted(first)]


def occurrences(lines: list[dict]) -> list[dict]:
    """The lines the recording played (lines.json's matched lines), in table order, each copied with its occurrence:
    1 plus the earlier played lines of the same event with the same label (rule of 2026-12-03, ADR 0055). Table rows
    without a time (unvoiced lines, untaken branches) are not in `lines`, so they never count. No label: None."""
    seen: dict[tuple[str, str], int] = {}
    out = []
    for x in sorted(lines, key=lambda x: (x["event"], x["order"])):
        label, n = x.get("label"), None
        if label is not None:
            n = seen[(x["event"], label)] = seen.get((x["event"], label), 0) + 1
        out.append({**x, "occurrence": n})
    return out


def _r6(x: float) -> float:
    return round(x, 6)


def join(
    kind: str, scene_start: float, scene_end: float, lines: list[dict], shots: list[dict], cfg: dict
) -> dict:
    """In-engine scenes snap forward: a shot belongs to the last line (in time) whose time minus T (snap_t) is at or
    before the shot's start; before every such line, it goes to the summary. Movies use T = 0: the line before the
    gap. Groups are the lines with at least one shot, in table order. Time wins over the table: a line heard before
    an earlier table row is flagged join-low ("out of time order"). A line's occurrence is an input (occurrences()),
    copied as it is."""
    snap = cfg["snap_t"] if kind == "evt" else 0.0
    by_table = sorted(lines, key=lambda x: x["order"])
    by_time = sorted(lines, key=lambda x: (x["t"], x["order"]))
    bounds = [(_r6(x["t"] - snap), x) for x in by_time]
    owned: dict[str, list[int]] = {key_of(x["event"], x["order"]): [] for x in by_table}
    summary: list[int] = []
    near: list[str] = []
    for s in sorted(shots, key=lambda s: s["shot"]):
        at = _r6(s["start"])
        owner = None
        for b, x in bounds:
            if b <= at:
                owner = x
        if owner is None:
            summary.append(s["shot"])
        else:
            owned[key_of(owner["event"], owner["order"])].append(s["shot"])
        close = [
            (d, i)
            for i, (b, _) in enumerate(bounds)
            if (d := _r6(abs(at - b))) <= cfg["near_boundary"]
        ]
        if close:
            d, i = min(close)
            x = bounds[i][1]
            key = key_of(x["event"], x["order"])
            near.append(f"shot {s['shot']} starts {d:.2f} s from line {key}'s boundary")
    time_index = {key_of(x["event"], x["order"]): i for i, x in enumerate(by_time)}
    groups: list[dict] = []
    low: list[str] = []
    for x in by_table:
        key = key_of(x["event"], x["order"])
        if not owned[key]:
            continue
        g = {
            "event": x["event"],
            "order": x["order"],
            "label": x.get("label"),
            "occurrence": x.get("occurrence"),
            "shots": owned[key],
        }
        if kind == "movie":
            i = time_index[key]
            nxt = by_time[i + 1]["t"] if i + 1 < len(by_time) else scene_end
            g["at"] = round(x["end"] - scene_start, 3)
            g["gap"] = round(max(0.0, nxt - x["end"]), 3)
        groups.append(g)
        if x["score"] < cfg["low_score"]:
            low.append(f"line {key} scores {x['score']:.2f}, under {cfg['low_score']:g}")
    unordered = [
        f"line {key_of(b['event'], b['order'])} is out of time order: it is heard before line "
        f"{key_of(a['event'], a['order'])}, which comes earlier in the table"
        for a, b in pairwise(by_table)
        if b["t"] < a["t"]
    ]
    reasons = low + near + unordered
    out: dict = {
        "summary": {"shots": summary},
        "lines": groups,
        "flags": [{"flag": "join-low", "reasons": reasons}] if reasons else [],
    }
    if kind == "movie" and by_time:
        out["firstLineAt"] = round(by_time[0]["t"] - scene_start, 3)
    return out


def expect_of(result: dict) -> dict:
    """A join result in the golden files' `expect` shape (pass 2's): group keys and shots, at and gap (None for an
    in-engine scene), firstLineAt (None unless a movie with lines) and the flag kinds, sorted."""
    return {
        "summary": result["summary"]["shots"],
        "groups": [
            {
                "key": key_of(g["event"], g["order"]),
                "shots": g["shots"],
                "at": g.get("at"),
                "gap": g.get("gap"),
            }
            for g in result["lines"]
        ],
        "firstLineAt": result.get("firstLineAt"),
        "flags": sorted({f["flag"] for f in result["flags"]}),
    }


def overflows(brief: str, gap: float, cps: float, margin: float) -> bool:
    return len(brief) / cps > gap - margin


def gap_flags(lines: list[dict], cps: float, margin: float) -> list[dict]:
    reasons = [
        f"line {key_of(e['event'], e['order'])}: the brief needs {len(e['brief']) / cps:.1f} s; "
        f"the gap is {e['gap']:.1f} s less a {margin:g} s margin"
        for e in lines
        if "gap" in e and e.get("brief") and overflows(e["brief"], e["gap"], cps, margin)
    ]
    return [{"flag": "gap-overflow", "reasons": reasons}] if reasons else []


def speech_cps(rate: dict | None, cfg: dict) -> float:
    """The measured rate from speech-rate.json, or the provisional one."""
    v = (rate or {}).get("chars_per_s")
    if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v > 0:
        return float(v)
    return float(cfg["fallback_cps"])


def guarded_names(
    table_speakers: list[str], names: list[dict] | None, roles: Iterable[str] = ()
) -> list[str]:
    # A role (ADR 0070) is what the box shows from line 1: not a secret. It frees exactly the speaker it names (an
    # exact match, as the sets below are exact) and only when that speaker is shown from somewhere; a form of another
    # speaker, or a table spelling that differs, stays guarded.
    free = {
        sp["speaker"]
        for sp in names or []
        if sp["speaker"] in set(roles) and sp.get("shown_from") is not None
    }
    out = {n.strip() for n in table_speakers if isinstance(n, str) and n.strip()} - free
    for sp in names or []:
        # a freed speaker's own forms are freed too ("Mysterious Voice", whose form is its own name: ADR 0099
        # amendment 2026-12-09); a form another, guarded speaker also has is added by that speaker
        if sp["speaker"] not in free:
            out.add(sp["speaker"])
            out.update(f for f in sp.get("forms", []) if f.strip())
    # ADR 0085 amendment (2026-12-08): a word inside a token speaker's stand-in label leaves the guard. ch1's id
    # "Protagonist" is in "the protagonist", the label the bible requires; the secret is the typed name (the token and
    # its forms), which stays guarded, as does a default name on the row ("Wren" is not in the stand-in).
    stand_ins = [
        fb
        for sp in names or []
        if (
            fb := TOKEN_FALLBACKS.get(sp["speaker"])
            or TOKEN_FALLBACKS.get((sp.get("box") or "").strip())
        )
    ]
    exact = exact_case_forms(names)
    out = {g for g in out if not any(_names_in(fb, [g], exact) for fb in stand_ins)}
    return sorted(
        out, key=lambda n: (n.lower(), n)
    )  # ties (a form differing only in case) in a fixed order


def shown_names(
    names: list[dict] | None,
    scene_order: list[str],
    scene: str,
    first_order: int | None,
    keys: list[tuple[str, int]],
    before_line1: bool,
) -> dict[str, list[str]]:
    """Per group ("summary" or "event:order"): every name first shown in an earlier scene of the chapter, plus names
    first shown in this scene up to the anchor line (names.json's shown_from). No names file: {} (nobody is shown)."""
    if names is None:
        return {}
    here = scene_order.index(scene)

    def by(order: int | None, strict: bool) -> list[str]:
        out: set[str] = set()
        for sp in names:
            at = sp.get("shown_from")
            if not at or at["scene"] not in scene_order:
                continue
            pos = scene_order.index(at["scene"])
            same = pos == here and order is not None
            if pos < here or (same and (at["order"] < order if strict else at["order"] <= order)):
                out.add(sp["speaker"])
                out.update(sp.get("forms", []))
        return sorted(out, key=str.lower)

    shown = {"summary": by(first_order, before_line1)}
    for event, order in keys:
        shown[key_of(event, order)] = by(order, False)
    return shown


def words(text: str) -> list[str]:
    """Lowercase words: the apostrophes (' U+2018 U+2019) are removed so they join their word ("tower's" becomes
    "towers"), any other punctuation separates words, and Unicode letters stay inside their word ("naïve")."""
    flat = text.lower().replace("'", "").replace("‘", "").replace("’", "")
    return re.sub(r"[^\w\s]", " ", flat).split()


def _runs(script: list[str], n: int) -> set[tuple[str, ...]]:
    """Every n-word run of the script, counted over its whole word stream: a run may span two script lines."""
    stream = [w for line in script for w in words(line)]
    return {tuple(stream[i : i + n]) for i in range(len(stream) - n + 1)}


def has_run(text: str, runs: set[tuple[str, ...]], n: int) -> bool:
    """Whether text holds one of the script's n-word runs: the script-run rule, and pass 2's subtitle filter."""
    w = words(text)
    return any(tuple(w[i : i + n]) in runs for i in range(len(w) - n + 1))


def _names_in(text: str, names: list[str], exact: Collection[str] = ()) -> list[str]:
    """The names said in text, whole word. A name in `exact` (ADR 0086: also an ordinary word, "More") counts only in
    its exact spelling; every other name in any case."""
    return [
        n
        for n in names
        if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, 0 if n in exact else re.IGNORECASE)
    ]


def exact_case_forms(names: list[dict] | None) -> list[str]:
    """ADR 0086: the speaker and every form of each names row (record or chapter view) marked exact_case, sorted."""
    return sorted(
        {
            f
            for sp in names or []
            if sp.get("exact_case") is True
            for f in [sp["speaker"], *sp["forms"]]
        }
    )


def _entry_ok(e) -> bool:
    return (
        isinstance(e, dict)
        and set(e) == set(LINE_FIELDS)
        and isinstance(e["event"], str)
        and isinstance(e["order"], int)
        and not isinstance(e["order"], bool)
        and isinstance(e["brief"], str)
        and isinstance(e["full"], str)
    )


def texts_problem(texts) -> str | None:
    """The room's texts are {summary: {brief, full}, lines: [{event, order, brief, full}]}; a sentence when not."""
    if not isinstance(texts, dict) or set(texts) != {"summary", "lines"}:
        return "the texts are {summary, lines}"
    if not _strings(texts["summary"], ("brief", "full")):
        return "summary is {brief, full}, both text"
    if not isinstance(texts["lines"], list):
        return "lines is a list of entries"
    for e in texts["lines"]:
        if not _entry_ok(e):
            extra = sorted(set(e) - set(LINE_FIELDS)) if isinstance(e, dict) else []
            return "a line entry is {event, order, brief, full}" + (
                f"; unknown: {', '.join(extra)}" if extra else ""
            )
    return None


def as_doc(texts: dict) -> dict:
    """The room's texts (checked by texts_problem) in pass 2's answer shape, the shape validate takes."""
    return {
        "summary": dict(texts["summary"]),
        "lines": [
            {"key": key_of(e["event"], e["order"]), "brief": e["brief"], "full": e["full"]}
            for e in texts["lines"]
        ],
    }


def _strings(x, keys: tuple[str, ...]) -> bool:
    return isinstance(x, dict) and set(x) == set(keys) and all(isinstance(x[k], str) for k in keys)


def _shape_ok(doc) -> bool:
    return (
        isinstance(doc, dict)
        and set(doc) == {"summary", "lines"}
        and _strings(doc["summary"], ("brief", "full"))
        and isinstance(doc["lines"], list)
        and all(_strings(x, ("key", "brief", "full")) for x in doc["lines"])
    )


def _problem(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


def validate(
    doc,
    groups: list[str],
    shown: dict[str, list[str]],
    guarded: list[str],
    script: list[str] | None,
    cfg: dict,
    *,
    allow_empty: bool = False,
    exact: Collection[str] = (),
) -> list[dict]:
    """Everything wrong with texts in pass 2's answer shape ({summary: {brief, full}, lines: [{key, brief, full}]});
    [] when they may be written. groups: the line keys asked for; shown: the names shown per key and under "summary";
    script: the scene's script lines, None without the table. Paths and codes are pass 2's (the golden files pin
    them); messages are the room's sentences. allow_empty: a hand draft may keep a text empty (not written yet)."""
    if not _shape_ok(doc):
        return [_problem("$", "schema", SCHEMA)]
    out: list[dict] = []
    s = doc["summary"]
    items = [
        ("$.summary.brief", "summary brief", s["brief"], "summary", cfg["summary_brief_cap"]),
        ("$.summary.full", "summary full", s["full"], "summary", cfg["summary_full_cap"]),
    ]
    wanted, seen = set(groups), set()
    for i, e in enumerate(doc["lines"]):
        key = e["key"]
        if key not in wanted:
            out.append(_problem(f"$.lines[{i}]", "extra", f"unexpected entry: {key}"))
            continue
        if key in seen:
            out.append(_problem(f"$.lines[{i}]", "duplicate", f"entry given twice: {key}"))
            continue
        seen.add(key)
        items += [
            (f"$.lines[{i}].brief", f"line {key} brief", e["brief"], key, cfg["line_brief_cap"]),
            (f"$.lines[{i}].full", f"line {key} full", e["full"], key, cfg["line_full_cap"]),
        ]
    for k in groups:
        if k not in seen:
            out.append(_problem(f"$.lines[key={k}]", "missing", f"missing entry: {k}"))
    n = cfg["script_run_words"]
    runs = _runs(script, n) if script is not None else set()
    for path, where, raw, key, cap in items:
        text = raw.strip()
        if not text:
            if not allow_empty:
                out.append(_problem(path, "empty", f"{where} is empty"))
            continue
        if len(text) > cap:
            said = f"{where} is {len(text)} characters; the cap is {cap}"
            out.append(_problem(path, "cap", said))
        allowed = {x.casefold() for x in shown.get(key, [])}
        hidden = [x for x in _names_in(text, guarded, exact) if x.casefold() not in allowed]
        if hidden:
            said = f"{where} names {', '.join(hidden)}, whom the game has not shown yet"
            out.append(_problem(path, "name", said))
        if has_run(text, runs, n):
            said = f"{where} repeats {n} or more words of the script in a row"
            out.append(_problem(path, "script-run", said))
    if script is None:
        out.append(_problem("$", "no-script", NO_SCRIPT))  # room-only: pass 2 always has the script
    return out


# --- pass 2 v2 (ADR 0067; spec 2026-12-04 sections 3-6). A copy of fleet_worker/pass2/rules.py, skeleton.py and
# bible.bible_problems: keep the bodies identical; review/tests/golden/pass2v2/ pins both copies. ---

TYPES = ("orientation", "box", "silent", "choice", "card", "recap")
KIND_TYPES = {
    "evt": frozenset({"orientation", "box", "silent", "choice"}),
    "movie": frozenset({"card", "silent", "recap"}),
}
EXACTLY_ONE = {"evt": ("orientation",), "movie": ("card", "recap")}
PROPOSES = frozenset({"box", "silent"})  # the model proposes importance on these types only
FIXED = {"orientation": "essential", "choice": "essential", "card": "essential", "recap": "detail"}
IMPORTANCE = ("essential", "detail")


def is_hand(doc) -> bool:
    """A pass2.json made in the scene editor (ADR 0100): no model made it, so no model trust applies."""
    return isinstance(doc, dict) and doc.get("producer") == "hand"


def answer_flags(entries: list[dict], cps: float, margin: float) -> list[dict]:
    """The worker's run.answer_flags, for the scene editor's hand-made pass2.json (ADR 0100): pause-needed for an
    essential silent brief longer than its room less the margin, gap-overflow for the same in detail. Rank, never
    block."""
    pause, over = [], []
    for e in entries:
        if e["type"] != "silent" or not e.get("brief") or "room" not in e:
            continue  # a movie cue has no room since ADR 0115: the movie pauses for it
        need = len(e["brief"]) / cps
        if need > e["room"] - margin:
            (pause if e.get("importance") == "essential" else over).append(
                f"{e['id']}: the brief needs {need:.1f} s; the room is {e['room']:.1f} s less a {margin:g} s margin"
            )
    return ([{"flag": "pause-needed", "reasons": pause}] if pause else []) + (
        [{"flag": "gap-overflow", "reasons": over}] if over else [])  # fmt: skip


ANSWER_FIELDS = frozenset({"id", "brief", "full"})


def caps_of(type_: str, cfg: dict) -> tuple[int, int]:
    return int(cfg[f"{type_}_brief_cap"]), int(cfg[f"{type_}_full_cap"])


@dataclass(frozen=True)
class Checks:
    guarded: list[str]  # names that may appear only after their reveal (guarded_names)
    shown: dict[
        str, list[str]
    ]  # entry id -> the names shown by its anchor (shown_by over anchor_of)
    script: list[str]  # every dialogue text of the scene, placed and unplaced
    literals: list[
        str
    ]  # ids and keys of this scene that must never be spoken (entry ids with a non-letter, keys)
    marks: list[str] = field(
        default_factory=list
    )  # placeholder marks the boxes themselves show ("???")
    exact: list[str] = field(
        default_factory=list
    )  # names matched only in their exact spelling (ADR 0086, exact_case_forms); sorted


class SkeletonError(Exception):
    """A code bug, not a model error: the skeleton breaks section 5's types or counts (rule 6.8)."""


def check_skeleton(kind: str, skeleton: list[dict], partial: bool = False) -> None:
    """partial: one window of a split scene (ADR 0099): ids and types are still checked, the whole-scene
    counts and seq order are not."""
    ids = [e["id"] for e in skeleton]
    if len(set(ids)) != len(ids):
        raise SkeletonError("entry ids repeat")
    bad = sorted({e["type"] for e in skeleton} - KIND_TYPES[kind])
    if bad:
        raise SkeletonError(f"a {kind} scene cannot hold {', '.join(bad)} entries")
    if partial:
        return
    for t in EXACTLY_ONE[kind]:
        n = sum(e["type"] == t for e in skeleton)
        if n != 1:
            raise SkeletonError(f"a {kind} scene holds exactly one {t}, not {n}")
    if [e["seq"] for e in skeleton] != list(range(1, len(skeleton) + 1)):
        raise SkeletonError("seq is not 1..n in list order")


def shown_by(names: list[dict] | None, scene_order: list[str], scene: str, order: int | None,
             strict: bool) -> list[str]:  # fmt: skip
    """Every name first shown in an earlier scene of the chapter, plus names first shown in this scene before
    (strict) or up to the anchor line order. order None: only earlier scenes. No names file: [] (nobody is shown).
    The inner `by` of pass2rules.shown_names, lifted out."""
    if names is None:
        return []
    here = scene_order.index(scene)
    out: set[str] = set()
    for sp in names:
        at = sp.get("shown_from")
        if not at or at["scene"] not in scene_order:
            continue
        pos = scene_order.index(at["scene"])
        same = pos == here and order is not None
        if pos < here or (same and (at["order"] < order if strict else at["order"] <= order)):
            out.add(sp["speaker"])
            out.update(sp.get("forms", []))
    return sorted(out, key=str.lower)


def anchor_of(
    entry: dict, first_order: int | None, last_order: int | None
) -> tuple[int | None, bool]:
    """Rule 7: (order, strict) for shown_by. orientation and card: before line 1; box and choice: up to and including
    their line; silent: up to `after` (before line 1 when after is null); recap: up to the scene's end."""
    t = entry["type"]
    if t in ("orientation", "card"):
        return first_order, True
    if t in ("box", "choice"):
        return entry["order"], False
    if t == "silent":
        after = entry.get("after")
        return (int(after.rsplit(":", 1)[1]), False) if after else (first_order, True)
    return last_order, False


SCAFFOLDING_RAW = json.loads(
    resources.files("fleet_review").joinpath("scaffolding.json").read_text(encoding="utf-8")
)


def _patterns() -> list[tuple[str, re.Pattern]]:
    raw = resources.files("fleet_review").joinpath("scaffolding.json").read_text(encoding="utf-8")
    return [
        (p["code"], re.compile(p["pattern"], re.IGNORECASE if "i" in p.get("flags", "") else 0))
        for p in json.loads(raw)["patterns"]
    ]


PATTERNS = _patterns()
ALLOWED_TOKENS: list[str] = SCAFFOLDING_RAW.get("allowed_tokens", [])
# what the mod says for an allowed token when the player typed no name (the room says the same)
TOKEN_FALLBACKS: dict[str, str] = SCAFFOLDING_RAW.get("token_fallbacks", {})


def scaffold_hits(text: str, literals: list[str], marks: list[str]) -> list[str]:
    """The scaffolding codes found in text (rule 6.6): a literal id or key of this scene (whole token, any case), or
    a pattern of scaffolding.json. A placeholder mark the boxes themselves show (marks) is allowed, and so is each
    exact allowed token of scaffolding.json (stripped before the patterns apply)."""
    hits = set()
    for tok in ALLOWED_TOKENS:
        text = text.replace(tok, " ")
    low = text.casefold()
    for lit in literals:
        if lit and re.search(rf"(?<![\w-]){re.escape(lit.casefold())}(?![\w-])", low):
            hits.add("literal")
    for code, rx in PATTERNS:
        if any(not (code == "placeholder" and m.group(0) in marks) for m in rx.finditer(text)):
            hits.add(code)
    return sorted(hits)


FRAGMENT = "must be full sentences: each at least 4 words, ending with . ! or ?"  # ADR 0114
END_MARK = re.compile("[.!?…][\"'”’»)\\]}]*$")  # a closing quote or bracket may follow the mark


def is_sentence(text: str) -> bool:
    """A movie cue's brief (ADR 0114): at least 4 words, ending with . ! ? or an ellipsis, then any closing quotes or
    brackets. Keep identical to fleet_worker.pass2.rules.is_sentence and the editor's JS copy."""
    return len(words(text)) >= 4 and END_MARK.search(text.rstrip()) is not None


SETUP_MAX = 2  # ADR 0115: a card's or an orientation's `full` is the setup only, at most this many sentences
SENTENCE_END = re.compile(r"(?<![.!?\u2026])([.!?\u2026]+)[\"'\u201d\u2019\u00bb)\]}]*(?=\s)")
TITLE_DOT = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St)$")  # "Mr." and the like end no sentence


def sentences(text: str) -> list[str]:
    """ADR 0115: the sentences of a text: a run of . ! ? (or an ellipsis character) plus any closing quotes or brackets,
    followed by whitespace, ends one, and a mark at the very end does not start another. Not counted: an ellipsis (three
    dots or ...) before a lowercase word, and the dot of Mr, Mrs, Ms, Dr or St. Keep identical to fleet_worker.pass2.rules.sentences and the editor's JS copy."""
    text = text.strip()
    out: list[str] = []
    start = 0
    for m in SENTENCE_END.finditer(text):
        run = m.group(1)
        if set(run) == {"\u2026"} or (set(run) == {"."} and len(run) >= 3):
            if text[m.end() :].lstrip()[:1].islower():
                continue
        elif run == "." and TITLE_DOT.search(text[: m.start()]):
            continue
        out.append(text[start : m.end()].strip())
        start = m.end()
    out.append(text[start:].strip())
    return out


def sentence_count(text: str) -> int:
    return len(sentences(text))


CUE_MAX = 2  # ADR 0115: a movie cue's brief is one or two short sentences


def validate_answer(answer, kind: str, skeleton: list[dict], checks: Checks, cfg: dict, *,
                    draft: bool = False, partial: bool = False) -> list[dict]:  # fmt: skip
    """Everything wrong with an answer ({entries: [{id, brief, full, importance?}]}) for this skeleton; [] when it
    may be merged. draft: a hand draft may keep a text empty and importance unset (the export refuses both).
    partial: the skeleton is one window of a split scene (ADR 0099): every rule but the whole-scene
    structure check, which runs on the joined answer."""
    check_skeleton(kind, skeleton, partial)
    if not (
        isinstance(answer, dict)
        and set(answer) == {"entries"}
        and isinstance(answer["entries"], list)
    ):
        return [_problem("$", "schema", "the answer is {entries: [...]}")]
    types = {e["id"]: e["type"] for e in skeleton}
    out: list[dict] = []
    seen: set[str] = set()
    items: list[tuple[str, str, str, dict]] = []
    for i, e in enumerate(answer["entries"]):
        at = f"$.entries[{i}]"
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            out.append(_problem(at, "schema", "an entry is an object with a text id"))
            continue
        eid = e["id"]
        if eid not in types:
            out.append(_problem(at, "extra", "an id the skeleton does not hold"))
            continue
        if eid in seen:
            out.append(_problem(at, "duplicate", f"{eid} is given twice"))
            continue
        seen.add(eid)
        t = types[eid]
        allowed = ANSWER_FIELDS | ({"importance"} if t in PROPOSES else set())
        if (
            set(e) - allowed
            or not ANSWER_FIELDS <= set(e)
            or not all(isinstance(e[k], str) for k in ("brief", "full"))
        ):
            wanted = "id, brief, full" + (", importance" if t in PROPOSES else "")
            out.append(_problem(at, "field", f"{eid}: the fields are {wanted}"))
            continue
        if (
            t in PROPOSES
            and e.get("importance") not in IMPORTANCE
            and not (draft and e.get("importance") is None)
        ):
            out.append(
                _problem(
                    f"{at}.importance", "importance", f"{eid}: importance is essential or detail"
                )
            )
        items.append((at, eid, t, e))
    for eid in types:
        if eid not in seen:
            out.append(_problem(f"$.entries[id={eid}]", "missing", f"{eid} has no text"))
    n = int(cfg["script_run_words"])
    runs = _runs(checks.script, n)
    for at, eid, t, e in items:
        caps = dict(zip(("brief", "full"), caps_of(t, cfg), strict=True))
        texts = {k: e[k].strip() for k in ("brief", "full")}
        for k, text in texts.items():
            path = f"{at}.{k}"
            if not text:
                if not draft:
                    out.append(_problem(path, "empty", f"{eid} {k} is empty"))
                continue
            if kind == "movie" and t == "silent" and k == "brief":
                if not all(is_sentence(x) for x in sentences(text)):
                    out.append(_problem(path, "fragment", f"{eid} brief {FRAGMENT}"))
                if sentence_count(text) > CUE_MAX:
                    out.append(
                        _problem(
                            path,
                            "cue-sentences",
                            f"{eid} brief is {sentence_count(text)} sentences; at most {CUE_MAX}",
                        )
                    )
            if t in ("card", "orientation") and k == "full" and sentence_count(text) > SETUP_MAX:
                out.append(
                    _problem(
                        path,
                        "setup",
                        f"{eid} full is {sentence_count(text)} sentences; at most {SETUP_MAX}",
                    )
                )
            if len(text) > caps[k]:
                out.append(
                    _problem(
                        path, "cap", f"{eid} {k} is {len(text)} characters; the cap is {caps[k]}"
                    )
                )
            allowed_names = {x.casefold() for x in checks.shown.get(eid, [])}
            bad = [
                x
                for x in _names_in(text, checks.guarded, checks.exact)
                if x.casefold() not in allowed_names
            ]
            if bad:
                # the names themselves, so a repair knows what to drop (character names may be shown: ADR 0081)
                out.append(
                    _problem(
                        path,
                        "name",
                        f"{eid} {k} names {', '.join(sorted(set(bad)))}, who the game has not shown yet",
                    )
                )
            if has_run(text, runs, n):
                out.append(
                    _problem(
                        path, "script-run", f"{eid} {k} repeats {n} or more script words in a row"
                    )
                )
            if scaffold_hits(text, checks.literals, checks.marks):
                out.append(_problem(path, "scaffold", f"{eid} {k} holds scaffolding"))
        if texts["brief"] and texts["full"] and len(texts["brief"]) > len(texts["full"]):
            out.append(_problem(f"{at}.brief", "brief-longer", f"{eid}: brief is longer than full"))
    return out


RANK = {"orientation": 0, "card": 0, "box": 1, "choice": 1, "silent": 2, "recap": 3}


def silent_runs(shots: list[int], starts: dict[int, float], lo: float, hi: float, shot_min: float,
                running: bool) -> list[dict]:  # fmt: skip
    """The shots shown in [lo, hi), one run per shot; a run shorter than shot_min joins the run before (the first
    joins the next). A shot lasts until the scene's next shot starts or hi. running: a shot that began before lo
    counts from lo (movies, openings); otherwise only shots starting at or after lo (in-engine: the box entry already
    describes the shot on screen at the voice's end)."""
    later = sorted(starts.values())
    segs = []
    for s in sorted(shots, key=lambda s: (starts[s], s)):
        if not running and starts[s] < lo:
            continue
        a = max(lo, starts[s])
        b = min([hi] + [t for t in later if t > starts[s]])
        if b > a:
            segs.append({"shots": [s], "from": a, "to": b})
    runs: list[dict] = []
    for g in segs:
        if runs and round(g["to"] - g["from"], 6) < shot_min:
            runs[-1] = {
                "shots": runs[-1]["shots"] + g["shots"],
                "from": runs[-1]["from"],
                "to": g["to"],
            }
        else:
            runs.append(g)
    if len(runs) > 1 and round(runs[0]["to"] - runs[0]["from"], 6) < shot_min:
        first = runs.pop(0)
        runs[0] = {
            "shots": first["shots"] + runs[0]["shots"],
            "from": first["from"],
            "to": runs[0]["to"],
        }
    return runs


def _line_entry(x: dict, key: str, type_: str, shots: list[int], when: float) -> dict:
    return {"id": f"{type_}:{key}", "type": type_, "event": x["event"], "order": x["order"], "label": x.get("label"),
            "occurrence": x.get("occurrence"), "shots": shots, "_when": when}  # fmt: skip


def cue_time(
    t: float, spans: list[tuple[float, float]], end: float, limit: float | None = None
) -> tuple[float, float, bool]:
    """ADR 0115: where a movie cue sits and how long the quiet after it lasts, both in the movie's own seconds, and
    whether it had to sit over speech. t is the start of the cue's first shot; spans are the spoken lines as (start,
    end); limit is the start of the shot after the cue's last shot (None: no later shot). The cue sits at t when t is
    in silence, else at the end of the speech playing at t (the first silence at or after t; overlapping lines are one
    stretch), never mid-line. The silence lasts to the start of the next spoken line, or to `end` when none follows.
    When that first silence comes after `limit` the cue would land in a later shot: it sits at the end of the line
    playing at t instead (never past limit), has no silence after it, and the third value is True.
    Keep identical to fleet_worker.pass2.skeleton.cue_time."""
    at = t
    moved = True
    while moved:
        moved = False
        for a, b in spans:
            if round(a, 6) <= round(at, 6) < round(b, 6):
                at, moved = b, True
    if limit is not None and round(at, 6) > round(limit, 6):
        ends = [b for a, b in spans if round(a, 6) <= round(t, 6) < round(b, 6)]
        return min(min(ends, default=limit), limit), 0.0, True
    after = min((a for a, _ in spans if round(a, 6) >= round(at, 6)), default=end)
    return at, max(0.0, after - at), False


def _fits_of(e: dict) -> float:
    return (
        e["fits_chars"] if "fits_chars" in e else e["_fits"]
    )  # a movie cue keeps its gap's size privately (ADR 0115)


def merge_small_cues(entries: list[dict], starts: dict[int, float], min_chars: float) -> list[dict]:
    """ADR 0114: a movie cue whose gap holds fewer than min_chars characters gives its shots to the nearest movie cue
    that has room (by _when; a tie goes to the later one, so a cue never describes ahead of the picture), and is
    removed. The receiver keeps its own timing and lists the removed cues' `at` in merged_from. With no cue that has
    room the shots go to the recap. ADR 0115 turned it off (cue_min_chars 0); a non-zero value still works.
    Keep identical to fleet_worker.pass2.skeleton.merge_small_cues."""
    silents = [e for e in entries if e["type"] == "silent"]
    roomy = [e for e in silents if _fits_of(e) >= min_chars]
    small = sorted((e for e in silents if _fits_of(e) < min_chars), key=lambda e: e["_when"])
    if not small:
        return entries
    recap = next(e for e in entries if e["type"] == "recap")
    for s in small:
        to = max(
            roomy,
            key=lambda r: (-round(abs(r["_when"] - s["_when"]), 6), r["_when"]),
            default=recap,
        )
        to["shots"] = sorted([*to["shots"], *s["shots"]], key=lambda n: (starts[n], n))
        if to is not recap:
            to.setdefault("merged_from", []).append(s["at"])
    gone = {id(s) for s in small}
    return [e for e in entries if id(e) not in gone]


def build_skeleton(kind: str, start: float, end: float, lines: list[dict], unplaced: list[dict], shots: list[dict],
                   cfg: dict, cps: float, *, choices: frozenset = frozenset(),
                   boxes: dict | None = None) -> dict:  # fmt: skip
    j = join(kind, start, end, lines, shots, cfg)
    starts = {s["shot"]: s["start"] for s in shots}
    by_time = sorted(lines, key=lambda x: (x["t"], x["order"]))
    groups = {key_of(g["event"], g["order"]): g for g in j["lines"]}
    smin, shmin, margin = cfg["silent_min"], cfg["silent_shot_min"], cfg["gap_margin"]
    entries: list[dict] = []
    unsure: dict[str, list[int]] = {}

    def fits(room: float) -> int:
        return max(0, math.floor((room - margin) * cps))

    spans = [(x["t"], x["end"]) for x in by_time]

    def cue(shots_: list[int], room: float) -> dict:
        """ADR 0115: a movie cue's timing, from the shot it describes. _fits is private: only a non-zero cue_min_chars reads it."""
        shot_t = max(start, min(starts[s] for s in shots_))
        later = [
            v for v in starts.values() if round(v, 6) > round(max(starts[s] for s in shots_), 6)
        ]
        at, after_s, over = cue_time(shot_t, spans, end, min(later, default=end))
        return {"shot_at": round(shot_t - start, 2), "at": round(at - start, 3), "silence_after": round(after_s, 2),
                "_fits": fits(room), "_when": at, "_over": over}  # fmt: skip

    def silent(run: dict, after: str | None, base: float, estimated: bool) -> dict:
        room = round(run["to"] - run["from"], 3)
        e = {"type": "silent", "shots": run["shots"], "after": after}
        if kind == "evt":
            e.update(room=room, fits_chars=fits(room), _when=run["from"],
                     offset=round(run["from"] - base, 3), estimated=estimated)  # fmt: skip
        else:
            e.update(cue(run["shots"], room))
        return e

    first_onset = by_time[0]["t"] if by_time else end
    if kind == "evt":
        room = round(first_onset - start, 3)
        entries.append({"id": "orientation", "type": "orientation", "shots": j["summary"]["shots"], "room": room,
                        "fits_chars": fits(room), "_when": -math.inf})  # fmt: skip
    else:
        entries.append({"id": "card", "type": "card", "shots": [], "_when": -math.inf})
        entries.append({"id": "recap", "type": "recap", "shots": [], "_when": math.inf})
    if round(first_onset - start, 6) >= smin:
        for run in silent_runs(
            j["summary"]["shots"], starts, start, first_onset, shmin, running=True
        ):
            entries.append(silent(run, None, start, False))
    for i, x in enumerate(by_time):
        k = key_of(x["event"], x["order"])
        owned = groups[k]["shots"] if k in groups else []
        nxt = by_time[i + 1] if i + 1 < len(by_time) else None
        nk = key_of(nxt["event"], nxt["order"]) if nxt else None
        if kind == "evt" and boxes is not None and k in boxes:
            lo = boxes[k][1]
            hi = boxes[nk][0] if nk in boxes else (nxt["t"] if nxt else end)
            estimated = False
        else:
            lo, hi = x["end"], (nxt["t"] if nxt else end)
            estimated = kind == "evt"
        long = round(hi - lo, 6) >= smin
        if kind == "evt":
            stays = [s for s in owned if not long or starts[s] < lo]
            if stays or k in choices:
                entries.append(
                    _line_entry(x, k, "choice" if k in choices else "box", stays, x["t"])
                )
            if long:
                for run in silent_runs(owned, starts, lo, hi, shmin, running=False):
                    entries.append(silent(run, k, lo, estimated))
                    if estimated:
                        unsure.setdefault(k, []).append(len(entries) - 1)
        elif owned:
            if long:
                for run in silent_runs(owned, starts, lo, hi, shmin, running=True):
                    entries.append(silent(run, k, lo, False))
            else:
                g = groups[k]
                entries.append(
                    {"type": "silent", "shots": owned, "after": k, **cue(owned, g["gap"])}
                )
    for u in sorted(unplaced, key=lambda u: u["order"]):
        k = key_of(u["event"], u["order"])
        if k in choices:
            before = max((x["t"] for x in by_time if x["order"] < u["order"]), default=start)
            entries.append(_line_entry({**u, "occurrence": None}, k, "choice", [], before + 1e-6))
    if kind == "movie":
        entries = merge_small_cues(entries, starts, cfg["cue_min_chars"])
    unsure_ids = {id(entries[i]) for idx in unsure.values() for i in idx}
    entries.sort(key=lambda e: (e["_when"], RANK[e["type"]]))
    n = 0
    for seq, e in enumerate(entries, 1):
        if e["type"] == "silent":
            n += 1
            e["id"] = f"silent:{n}"
        e["seq"] = seq
        if e["type"] in FIXED:
            e["importance"] = FIXED[e["type"]]
    reasons = []
    for k in unsure:
        ids = [e["id"] for e in entries if id(e) in unsure_ids and e["after"] == k]
        reasons.append(f"{', '.join(ids)} follow line {k}: the gap may include the recorder's wait at the open box "
                       "(no boxes.json)")  # fmt: skip
    flags = list(j["flags"]) + ([{"flag": "silent-unsure", "reasons": reasons}] if reasons else [])
    over = [e["id"] for e in entries if e.get("_over")]
    if over:  # ADR 0115: a soft flag, only for the reviewer
        flags.append({"flag": "cue-over-speech", "reasons": [
            f"{i} sits at the end of the line speaking over its shot, not in a silence" for i in over]})  # fmt: skip
    out = [{k: v for k, v in e.items() if not k.startswith("_")} for e in entries]
    return {"entries": out, "flags": flags, "firstLineAt": j.get("firstLineAt")}


def bible_problems(entities: list[dict], guarded: list[str], script: list[str], literals: list[str],
                   cfg: dict, exact: Collection[str] = ()) -> list[dict]:  # fmt: skip
    """Spec section 3's text rules: label and full non-empty and within caps, no guarded name (names attach only
    through speaker), no script run of script_run_words words, no scaffolding, labels unique (case-folded)."""
    out, labels = [], set()
    n = int(cfg["script_run_words"])
    runs = _runs(script, n)
    for i, e in enumerate(entities):
        for k, cap in (("label", cfg["bible_label_cap"]), ("full", cfg["bible_full_cap"])):
            path, text = f"$.entities[{i}].{k}", e[k].strip()
            if not text:
                out.append(_problem(path, "empty", f"{e['id']} {k} is empty"))
                continue
            if len(text) > cap:
                out.append(
                    _problem(
                        path, "cap", f"{e['id']} {k} is {len(text)} characters; the cap is {cap}"
                    )
                )
            if _names_in(text, guarded, exact):
                out.append(_problem(path, "name", f"{e['id']} {k} holds a name"))
            w = words(text)
            if any(tuple(w[j : j + n]) in runs for j in range(len(w) - n + 1)):
                out.append(_problem(path, "script-run", f"{e['id']} {k} repeats script words"))
            if scaffold_hits(text, literals, []):
                out.append(_problem(path, "scaffold", f"{e['id']} {k} holds scaffolding"))
        label = e["label"].strip().casefold()
        if label and label in labels:
            out.append(
                _problem(
                    f"$.entities[{i}].label",
                    "label-twice",
                    f"{e['id']}: another entity has this label",
                )
            )
        labels.add(label)
    return out


def shotless_ids(entities: list[dict]) -> list[str]:
    """The ids of the bible entities with no shot at all: the one source of the warning and of the page's To do rows."""
    return [
        e["id"] for e in entities if not any(a.get("shots") for a in e.get("appearances") or [])
    ]


def has_editor(kind: str) -> bool:
    """The scene editor's one rule (ADR 0100, amended by 0136): a scene of a kind pass 2 writes (movie, evt) has an
    editor; a leftover gets a 404. The reference set (ADR 0134) may hold either, so either must be approvable."""
    return kind in KIND_TYPES
