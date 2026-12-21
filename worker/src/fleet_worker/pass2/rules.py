"""Pass 2 v2's code-side rules (spec 2026-12-04 sections 4-6; ADR 0067). Pure functions over plain data.

fleet-review keeps a copy in fleet_review/pass2rules.py (ADR 0055: the worker cannot import fleet-review). Both run the
golden files in review/tests/golden/pass2v2/ and v1's review/tests/golden/pass2/join-*.json, the only link between
them. A problem is {path, code, message}: paths and codes are pinned by the golden files, messages are not. A message
never quotes the model's text (it may hold game text)."""

import json
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from importlib import resources
from itertools import pairwise

from .config import caps_of

TYPES = ("orientation", "box", "silent", "choice", "card", "recap")
KIND_TYPES = {
    "evt": frozenset({"orientation", "box", "silent", "choice"}),
    "movie": frozenset({"card", "silent", "recap"}),
}
EXACTLY_ONE = {"evt": ("orientation",), "movie": ("card", "recap")}
PROPOSES = frozenset({"box", "silent"})  # the model proposes importance on these types only
FIXED = {"orientation": "essential", "choice": "essential", "card": "essential", "recap": "detail"}
IMPORTANCE = ("essential", "detail")
ANSWER_FIELDS = frozenset({"id", "brief", "full"})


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


# --- copied verbatim from fleet_review/pass2rules.py (feat/listening-room): key_of, merge_shots, occurrences,
# _r6, join, guarded_names, words, has_run; _runs renamed script_runs, _names_in renamed names_in. Keep them identical. ---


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
    out = {g for g in out if not any(names_in(fb, [g], exact) for fb in stand_ins)}
    return sorted(
        out, key=lambda n: (n.lower(), n)
    )  # ties (a form differing only in case) in a fixed order


def words(text: str) -> list[str]:
    """Lowercase words: the apostrophes (' U+2018 U+2019) are removed so they join their word ("tower's" becomes
    "towers"), any other punctuation separates words, and Unicode letters stay inside their word ("naïve")."""
    flat = text.lower().replace("'", "").replace("‘", "").replace("’", "")
    return re.sub(r"[^\w\s]", " ", flat).split()


def script_runs(script: list[str], n: int) -> set[tuple[str, ...]]:
    """Every n-word run of the script, counted over its whole word stream: a run may span two script lines."""
    stream = [w for line in script for w in words(line)]
    return {tuple(stream[i : i + n]) for i in range(len(stream) - n + 1)}


def has_run(text: str, runs: set[tuple[str, ...]], n: int) -> bool:
    """Whether text holds one of the script's n-word runs: the script-run rule, and pass 2's subtitle filter."""
    w = words(text)
    return any(tuple(w[i : i + n]) in runs for i in range(len(w) - n + 1))


def run_in(text: str, runs: set[tuple[str, ...]], n: int) -> tuple[str, ...] | None:
    """The first of the script's n-word runs that text holds, or None. Worker only (not in the review mirror): the
    pass 2 repair note quotes it to the model and nothing else, never a log or a file (ADR 0096 amendment)."""
    w = words(text)
    return next((r for i in range(len(w) - n + 1) if (r := tuple(w[i : i + n])) in runs), None)


def names_in(text: str, names: list[str], exact: Collection[str] = ()) -> list[str]:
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
    if at is not None and at["scene"] in scene_order and scene in scene_order:
        a, b = scene_order.index(at["scene"]), scene_order.index(scene)
        if a < b or (a == b and at["order"] <= order):
            return sp["speaker"]
    return sp["box"]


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


def _patterns() -> list[tuple[str, re.Pattern]]:
    raw = (
        resources.files("fleet_worker.pass2")
        .joinpath("scaffolding.json")
        .read_text(encoding="utf-8")
    )
    return [
        (p["code"], re.compile(p["pattern"], re.IGNORECASE if "i" in p.get("flags", "") else 0))
        for p in json.loads(raw)["patterns"]
    ]


PATTERNS = _patterns()
ALLOWED_TOKENS: list[str] = json.loads(
    resources.files("fleet_worker.pass2").joinpath("scaffolding.json").read_text(encoding="utf-8")
).get("allowed_tokens", [])
TOKEN_FALLBACKS: dict[str, str] = json.loads(
    resources.files("fleet_worker.pass2").joinpath("scaffolding.json").read_text(encoding="utf-8")
).get("token_fallbacks", {})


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


def _p(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


FRAGMENT = "must be full sentences: each at least 4 words, ending with . ! or ?"  # ADR 0114
END_MARK = re.compile("[.!?…][\"'”’»)\\]}]*$")  # a closing quote or bracket may follow the mark


def is_sentence(text: str) -> bool:
    """A movie cue's brief (ADR 0114): at least 4 words, ending with . ! ? or an ellipsis, then any closing quotes or
    brackets. Keep identical to fleet_review.pass2rules.is_sentence and the editor's JS copy."""
    return len(words(text)) >= 4 and END_MARK.search(text.rstrip()) is not None


SETUP_MAX = 2  # ADR 0115: a card's or an orientation's `full` is the setup only, at most this many sentences
SENTENCE_END = re.compile(r"(?<![.!?\u2026])([.!?\u2026]+)[\"'\u201d\u2019\u00bb)\]}]*(?=\s)")
TITLE_DOT = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St)$")  # "Mr." and the like end no sentence


def sentences(text: str) -> list[str]:
    """ADR 0115: the sentences of a text: a run of . ! ? (or an ellipsis character) plus any closing quotes or brackets,
    followed by whitespace, ends one, and a mark at the very end does not start another. Not counted: an ellipsis (three
    dots or ...) before a lowercase word, and the dot of Mr, Mrs, Ms, Dr or St. Keep identical to fleet_review.pass2rules.sentences and the editor's JS copy."""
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


def cue_has_fragment(text: str) -> bool:
    """A movie cue's brief: every sentence must be a sentence. The writer and the reference scorer share this."""
    return not all(is_sentence(x) for x in sentences(text))


def cue_too_long(text: str) -> bool:
    return sentence_count(text) > CUE_MAX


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
        return [_p("$", "schema", "the answer is {entries: [...]}")]
    types = {e["id"]: e["type"] for e in skeleton}
    out: list[dict] = []
    seen: set[str] = set()
    items: list[tuple[str, str, str, dict]] = []
    for i, e in enumerate(answer["entries"]):
        at = f"$.entries[{i}]"
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            out.append(_p(at, "schema", "an entry is an object with a text id"))
            continue
        eid = e["id"]
        if eid not in types:
            out.append(_p(at, "extra", "an id the skeleton does not hold"))
            continue
        if eid in seen:
            out.append(_p(at, "duplicate", f"{eid} is given twice"))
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
            out.append(_p(at, "field", f"{eid}: the fields are {wanted}"))
            continue
        if (
            t in PROPOSES
            and e.get("importance") not in IMPORTANCE
            and not (draft and e.get("importance") is None)
        ):
            out.append(
                _p(f"{at}.importance", "importance", f"{eid}: importance is essential or detail")
            )
        items.append((at, eid, t, e))
    for eid in types:
        if eid not in seen:
            out.append(_p(f"$.entries[id={eid}]", "missing", f"{eid} has no text"))
    n = int(cfg["script_run_words"])
    runs = script_runs(checks.script, n)
    for at, eid, t, e in items:
        caps = dict(zip(("brief", "full"), caps_of(t, cfg), strict=True))
        texts = {k: e[k].strip() for k in ("brief", "full")}
        for k, text in texts.items():
            path = f"{at}.{k}"
            if not text:
                if not draft:
                    out.append(_p(path, "empty", f"{eid} {k} is empty"))
                continue
            if kind == "movie" and t == "silent" and k == "brief":
                if cue_has_fragment(text):
                    out.append(_p(path, "fragment", f"{eid} brief {FRAGMENT}"))
                if cue_too_long(text):
                    out.append(
                        _p(
                            path,
                            "cue-sentences",
                            f"{eid} brief is {sentence_count(text)} sentences; at most {CUE_MAX}",
                        )
                    )
            if t in ("card", "orientation") and k == "full" and sentence_count(text) > SETUP_MAX:
                out.append(
                    _p(
                        path,
                        "setup",
                        f"{eid} full is {sentence_count(text)} sentences; at most {SETUP_MAX}",
                    )
                )
            if len(text) > caps[k]:
                out.append(
                    _p(path, "cap", f"{eid} {k} is {len(text)} characters; the cap is {caps[k]}")
                )
            allowed_names = {x.casefold() for x in checks.shown.get(eid, [])}
            bad = [
                x
                for x in names_in(text, checks.guarded, checks.exact)
                if x.casefold() not in allowed_names
            ]
            if bad:
                # the names themselves, so a repair knows what to drop (character names may be shown: ADR 0081)
                out.append(
                    _p(
                        path,
                        "name",
                        f"{eid} {k} names {', '.join(sorted(set(bad)))}, who the game has not shown yet",
                    )
                )
            if has_run(text, runs, n):
                out.append(
                    _p(path, "script-run", f"{eid} {k} repeats {n} or more script words in a row")
                )
            if scaffold_hits(text, checks.literals, checks.marks):
                out.append(_p(path, "scaffold", f"{eid} {k} holds scaffolding"))
        if texts["brief"] and texts["full"] and len(texts["brief"]) > len(texts["full"]):
            out.append(_p(f"{at}.brief", "brief-longer", f"{eid}: brief is longer than full"))
    return out
