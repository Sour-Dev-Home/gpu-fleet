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
from importlib import resources
from itertools import pairwise

CONFIG_KEYS = (
    "snap_t", "summary_brief_cap", "summary_full_cap", "line_brief_cap", "line_full_cap", "gap_margin",
    "fallback_cps", "low_score", "near_boundary", "script_run_words", "summary_before_line1",
    "orientation_brief_cap", "orientation_full_cap", "box_brief_cap", "box_full_cap",
    "silent_brief_cap", "silent_full_cap", "choice_brief_cap", "choice_full_cap",
    "card_brief_cap", "card_full_cap", "recap_brief_cap", "recap_full_cap",
    "silent_min", "silent_shot_min", "bible_label_cap", "bible_full_cap",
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


def guarded_names(table_speakers: list[str], names: list[dict] | None) -> list[str]:
    out = {n.strip() for n in table_speakers if isinstance(n, str) and n.strip()}
    for sp in names or []:
        out.add(sp["speaker"])
        out.update(f for f in sp.get("forms", []) if f.strip())
    return sorted(out, key=str.lower)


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


def _names_in(text: str, names: list[str]) -> list[str]:
    return [n for n in names if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.IGNORECASE)]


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
        hidden = [x for x in _names_in(text, guarded) if x.casefold() not in allowed]
        if hidden:
            said = f"{where} names {', '.join(hidden)}, whom the game has not shown yet"
            out.append(_problem(path, "name", said))
        w = words(text)
        if any(tuple(w[i : i + n]) in runs for i in range(len(w) - n + 1)):
            said = f"{where} repeats {n} or more words of the script in a row"
            out.append(_problem(path, "script-run", said))
    if script is None:
        out.append(_problem("$", "no-script", NO_SCRIPT))  # room-only: pass 2 always has the script
    return out
