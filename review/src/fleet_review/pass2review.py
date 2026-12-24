"""Pass 2 v2 in the review queue (spec section 8): the pass 2 page's data, importance confirmation, the agreement
metric that decides when the model's importance is trusted, and the queue reasons. Corrections are logged against the
SHA-256 of pass2.json's bytes; a rerun of pass 2 makes them stale (kept in the log, not shown)."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import pass2rules
from .state import QueueItem
from .store import Store

TEXTS = "pass2"
IMPORTANCE_T = "pass2.importance"
VERDICT_T = "pass2.verdict"
DRAFT_T = "pass2.draft"  # unfinished texts and importance (ADR 0107); the export never reads it
REFERENCE = "reference-scenes.json"
MIN_N, MIN_RECALL, MIN_KAPPA = 60, 0.95, 0.6  # ADR 0067
HAND_STALE = "Your hand-made pass 2 may be out of date."  # ADR 0102


class Unreadable(ValueError):
    """A file this page depends on is there but is not valid JSON of the expected shape."""


def load_v2(scene_dir: Path) -> tuple[dict, str] | None:
    path = scene_dir / "pass2.json"
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        doc = json.loads(raw)
    except (OSError, ValueError) as e:
        raise Unreadable("pass2.json unreadable") from e
    if not isinstance(doc, dict) or doc.get("schema") != "pass2-v2":
        return None  # v1 or a hand draft: not this page's
    return doc, hashlib.sha256(raw).hexdigest()


def reference_scenes(data: Path) -> set[str]:
    path = data / "review" / REFERENCE
    if not path.is_file():
        return set()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        scenes = doc["scenes"] if isinstance(doc, dict) else None
    except (OSError, ValueError, KeyError) as e:
        raise Unreadable(f"{REFERENCE} unreadable") from e
    if not isinstance(scenes, list):
        raise Unreadable(f"{REFERENCE} unreadable")
    return {s for s in scenes if isinstance(s, str)}


@dataclass(frozen=True)
class Agreement:
    n: int
    recall: float | None  # of the entries confirmed essential, the share the model marked essential
    kappa: float | None  # Cohen's kappa over both labels
    trusted: bool


def agreement(pairs: list[tuple[str, str]]) -> Agreement:
    """pairs: (model's importance, confirmed importance) per confirmed entry."""
    n = len(pairs)
    a = sum(m == c == "essential" for m, c in pairs)  # both essential
    b = sum(m == "essential" != c for m, c in pairs)  # model only
    c_ = sum(c == "essential" != m for m, c in pairs)  # confirmed only
    d = n - a - b - c_
    recall = a / (a + c_) if a + c_ else None
    # Cohen's kappa from the 2x2 counts in integers, so a value exactly on the bar is not lost to rounding
    den = (a + b) * (b + d) + (a + c_) * (c_ + d)
    kappa = 2 * (a * d - b * c_) / den if den else None
    trusted = (
        n >= MIN_N
        and recall is not None
        and recall >= MIN_RECALL
        and kappa is not None
        and kappa >= MIN_KAPPA
    )
    return Agreement(n, recall, kappa, trusted)


def _well_formed(v) -> bool:
    return (
        isinstance(v, dict)
        and isinstance(v.get("model"), str)
        and isinstance(v.get("prompt_version"), str)
        and isinstance(v.get("entries"), dict)
        and all(
            isinstance(x, dict)
            and (x.get("model") is None or x.get("model") in pass2rules.IMPORTANCE)
            and x.get("confirmed") in pass2rules.IMPORTANCE
            for x in v["entries"].values()
        )
    )


def agreement_by_model(store: Store, refs: set[str]) -> dict[tuple[str, str], Agreement]:
    """Per (model, prompt version), over the latest live confirmation per reference scene and model: a confirmation
    keeps counting for its model and prompt after pass 2 reruns with another one."""
    latest: dict[tuple[str, str, str], dict] = {}
    for scene in sorted(refs):
        rows = [c for c in store.history(scene) if c.target == IMPORTANCE_T]
        undone = {c.supersedes for c in rows if c.kind == "revert"}
        for c in rows:
            if c.kind != "revert" and c.id not in undone and _well_formed(c.value):
                latest[(c.value["model"], c.value["prompt_version"], scene)] = c.value
    pairs: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for (model, prompt, _), v in latest.items():
        pairs.setdefault((model, prompt), []).extend(
            (x["model"], x["confirmed"]) for x in v["entries"].values() if x["model"] is not None
        )
    return {k: agreement(p) for k, p in pairs.items()}


def effective_on(store: Store, scene: str, target: str, sha: str):
    """(the live correction for target if it was made on this pass2.json else None, whether one is stale)."""
    c = store.effective(scene, target)
    if c is None:
        return None, False
    return (c, False) if c.based_on == sha else (None, True)


def _draft_row(store: Store, scene: str):
    """The draft row in effect, or None. A finished review's clearing row counts while that review's texts row (the
    last one before it) stands, or a newer one replaced it: made before that row was undone, or its History Undo. So
    undoing the review, on the page or in History, brings the draft back, never over newer finished texts."""
    rows = store.history(scene)
    undone = {c.supersedes: c.id for c in rows if c.kind == "revert"}
    live = [c for c in rows if c.kind != "revert" and c.id not in undone]
    texts = [t for t in rows if t.target == TEXTS and t.kind != "revert"]
    for c in reversed([c for c in rows if c.target == DRAFT_T and c.kind != "revert"]):
        own = None
        if isinstance(c.value, dict) and c.value.get("finished"):
            own = next((t.id for t in reversed(texts) if t.id < c.id), None)
        if (
            own in undone
        ):  # the page's Undo reverts this clearing row too: newer texts still keep the draft away
            if any(
                t.id > own and (t.id < undone[own] or (t.reason or "").startswith("undoes revert"))
                for t in live
                if t.target == TEXTS
            ):
                return c
        elif c.id not in undone:
            return c
    return None


def draft_entries(store: Store, scene: str, sha: str) -> dict[str, dict]:
    """The live draft on this pass2.json: entry id -> only the fields that differ from what is in effect; {}
    when there is none."""
    c = _draft_row(store, scene)
    got = c.value.get("entries") if c and c.based_on == sha and isinstance(c.value, dict) else None
    return got if isinstance(got, dict) else {}


def has_draft(store: Store, scene: str) -> bool:
    """An unfinished draft on any pass2.json: a finished review clears it."""
    c = _draft_row(store, scene)
    return bool(c and isinstance(c.value, dict) and c.value.get("entries"))


def draft_is_stale(store: Store, scene: str, sha: str) -> bool:
    """Pass 2 ran again after an unfinished draft was saved: the page says so, the draft is in History."""
    return has_draft(store, scene) and not draft_entries(store, scene, sha)


# ---- verdicts (ADR 0107): each verdict row records the wording it judged ----
def wording(doc: dict, texts: dict | None, draft: dict | None = None) -> dict[str, str]:
    """entry id -> a hash of its brief and full as they read: pass 2's, the reviewed ones over them, then the draft's."""
    by = {e["id"]: e for e in (texts or {}).get("entries", [])}
    out = {}
    for e in doc["entries"]:
        now = {**by.get(e["id"], e), **(draft or {}).get(e["id"], {})}
        said = json.dumps([now.get("brief"), now.get("full")])
        out[e["id"]] = hashlib.sha256(said.encode()).hexdigest()
    return out


def effective_wording(store: Store, scene: str, doc: dict, sha: str) -> dict[str, str]:
    """As the export reads it: no draft."""
    c, _ = effective_on(store, scene, TEXTS, sha)
    return wording(doc, c.value if c else None)


def page_wording(store: Store, scene: str, doc: dict, sha: str) -> dict[str, str]:
    """As the pass 2 page shows it: the draft over it."""
    c, _ = effective_on(store, scene, TEXTS, sha)
    return wording(doc, c.value if c else None, draft_entries(store, scene, sha))


def _verdict_rows(store: Store, scene: str, sha: str) -> list[tuple[dict, dict | None]]:
    """The live verdict rows on this pass2.json, newest first: (entries, the wording each judged or None)."""
    rows = [c for c in store.history(scene) if c.target == VERDICT_T]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    out = []
    for c in reversed(rows):
        if c.kind == "revert" or c.id in undone or c.based_on != sha:
            continue
        v = c.value if isinstance(c.value, dict) else {}
        got, judged = v.get("entries"), v.get("judged")
        out.append(
            (got if isinstance(got, dict) else {}, judged if isinstance(judged, dict) else None)
        )
    return out


def _known(v) -> str | None:
    return v if isinstance(v, str) and v in VERDICTS else None


def _in_effect(rows: list[tuple[dict, dict | None]], words: dict[str, str]) -> dict[str, str]:
    out = {}
    for i, w in words.items():
        for got, judged in rows:
            v = _known(got.get(i))
            if v == "wrong" or judged is None or judged.get(i) == w:
                if v:
                    out[i] = v
                break
    return out


def verdicts_on(store: Store, scene: str, sha: str, words: dict[str, str]) -> dict[str, str]:
    """entry id -> the verdict in effect for this wording. A Wrong stands until a later answer judged the wording in
    use; any other answer counts only for the wording it judged. So a Correct for a fix that is only a draft, or that
    was undone, never releases the old text. A row from before ADR 0107 judged whatever wording there is."""
    return _in_effect(_verdict_rows(store, scene, sha), words)


def _said(store: Store, scene: str, sha: str, doc: dict) -> dict[tuple[str, str], str | None]:
    """(entry id, wording) -> the last answer it had: judged by a verdict row (one that does not record its wording
    judged the texts of its time), or a Wrong that stood when the listening room put this wording in."""
    history = store.history(scene)
    undone = {c.supersedes for c in history if c.kind == "revert"}
    texts, rows, out = [], [], {}
    for c in history:
        if c.target == TEXTS:
            texts = (
                [t for t in texts if t.id != c.supersedes] if c.kind == "revert" else [*texts, c]
            )
        if c.based_on != sha or c.kind == "revert" or (c.target == VERDICT_T and c.id in undone):
            continue
        now = wording(doc, texts[-1].value if texts and texts[-1].based_on == sha else None)
        if c.target == TEXTS:
            standing = _in_effect(rows, now)
            out.update({(i, now[i]): v for i, v in standing.items() if v == "wrong"})
        elif c.target == VERDICT_T and isinstance(c.value, dict):
            got, judged = c.value.get("entries"), c.value.get("judged")
            got, judged = (
                got if isinstance(got, dict) else {},
                judged if isinstance(judged, dict) else None,
            )
            rows.insert(0, (got, judged))
            out.update({(i, w): _known(got.get(i)) for i, w in (judged or now).items()})
    return out


def verdict_value(
    store: Store, scene: str, sha: str, doc: dict, words: dict[str, str], want: dict | None
) -> dict | None:
    """The verdict row of a page's save, or None when it would add nothing. words: the wording being saved; want: the
    page's whole map, None when no answer changed. An answer left as it was moves along with an edited text, but a
    wording that had an answer before takes that one back."""
    said = _said(store, scene, sha, doc)
    before = page_wording(store, scene, doc, sha)
    shown = verdicts_on(store, scene, sha, before)
    want = shown if want is None else want
    out = {}
    for i, w in words.items():
        v = want.get(i)
        if v == shown.get(i) and w != before[i]:
            v = said.get((i, w), v)
        if v:
            out[i] = v
    # a Wrong that only stood over from an older wording is written down for this one: typed back later, it is Wrong
    if out == verdicts_on(store, scene, sha, words) and all(
        said.get((i, words[i])) == v for i, v in out.items()
    ):
        return None
    return {
        "model": doc["model"],
        "prompt_version": doc["prompt_version"],
        "entries": out,
        "judged": words,
    }


def page_base(store: Store, scene: str, sha: str) -> str:
    """What a page was opened on: this pass2.json and the rows in effect. A save sends it back, so a page opened
    before another change cannot write over that change (ADR 0107)."""
    rows = [store.effective(scene, t) for t in (TEXTS, IMPORTANCE_T, VERDICT_T)]
    return "-".join([sha, *(str(c.id if c else 0) for c in [*rows, _draft_row(store, scene)])])


def draft_value(doc: dict, texts, in_texts: dict | None, confirmed: dict[str, str]) -> dict:
    """The draft row's value. texts: every entry as {id, brief, full, importance}, unfinished allowed (over a cap,
    empty, importance null); ValueError when an entry is missing, unknown or of the wrong shape."""
    want = {e["id"]: e for e in doc["entries"]}
    if not isinstance(texts, list) or not all(isinstance(t, dict) for t in texts):
        raise ValueError("texts must be a list of {id, brief, full} objects")
    ids = [t.get("id") for t in texts]
    if not all(isinstance(i, str) for i in ids) or sorted(ids) != sorted(want):
        raise ValueError("texts must hold every entry of this scene once")
    base = {**want, **{e["id"]: e for e in (in_texts or {}).get("entries", [])}}
    out: dict[str, dict] = {}
    for t in texts:
        i, diff = t["id"], {}
        for k in ("brief", "full"):
            if not isinstance(t.get(k), str):
                raise ValueError(f"{i}: {k} must be text")  # noqa: TRY004 (a 400, as the rest)
            if t[k] != base[i][k]:
                diff[k] = t[k]
        if want[i]["type"] in pass2rules.PROPOSES:
            v = t.get("importance")
            if v is not None and v not in pass2rules.IMPORTANCE:
                raise ValueError(f"{i}: importance must be essential, detail or null")
            if v != confirmed.get(i):
                diff["importance"] = v
        if diff:
            out[i] = diff
    return {"model": doc["model"], "prompt_version": doc["prompt_version"], "entries": out}


def takes_importance(doc: dict) -> bool:
    """Whether any text has an importance to confirm. An opening description's is fixed, so a scene with nothing else
    has none, and the review page shows no control for it."""
    return any(e.get("type") in pass2rules.PROPOSES for e in doc["entries"])


def importance_value(doc: dict, confirmed: dict[str, str]) -> dict:
    """The correction value; ValueError unless confirmed covers exactly the box and silent ids with valid values."""
    want = {e["id"]: e for e in doc["entries"] if e["type"] in pass2rules.PROPOSES}
    if set(confirmed) != set(want) or any(
        v not in pass2rules.IMPORTANCE for v in confirmed.values()
    ):
        raise ValueError(
            "confirm essential or detail for every box and silent entry, and only those"
        )
    return {
        "model": doc["model"],
        "prompt_version": doc["prompt_version"],
        "entries": {  # model None: pass 2 proposed nothing (ADR 0105); the reviewer's value is the answer
            i: {
                "model": want[i].get("importance")
                if want[i].get("importance") in pass2rules.IMPORTANCE
                else None,
                "confirmed": confirmed[i],
            }
            for i in sorted(want)
        },
    }


TIMING = ("pause-needed", "gap-overflow")


def too_long(e: dict, brief: str) -> bool:
    """pass2-plan.js tooLong: a quiet moment's brief longer than its room, the rule behind pass 2's own timing flags."""
    fits = e.get("fits_chars")
    return e["type"] == "silent" and isinstance(fits, int) and len(brief) > fits


def flag_names(doc: dict, draft: dict[str, dict]) -> list[str]:
    """The flags that still hold for the texts as drafted: the timing of a quiet moment is judged again, any other
    flag stands as pass 2 wrote it."""
    rooms = [e for e in doc["entries"] if e.get("type") == "silent" and "fits_chars" in e]
    ids = {e["id"] for e in rooms}

    def rechecked(f: dict) -> bool:
        why = f.get("reasons")
        return (f["flag"] in TIMING and isinstance(why, list) and bool(why)
                and all(isinstance(r, str) and r.split(": ")[0] in ids for r in why))  # fmt: skip

    names = [
        f["flag"]
        for f in doc.get("flags", [])
        if isinstance(f, dict) and isinstance(f.get("flag"), str) and not rechecked(f)
    ]
    now = [{**e, **draft.get(e["id"], {})} for e in rooms]
    long = {
        TIMING[e.get("importance") != "essential"] for e in now if too_long(e, e.get("brief") or "")
    }
    return names + [t for t in TIMING if t in long and t not in names]


def queue_items(
    data: Path, scenes, store: Store, stale: Callable[[str, dict], bool] | None = None
) -> list[QueueItem]:
    """stale(scene, doc): a hand-made pass2.json whose inputs changed after Use (ADR 0102); its item comes first, so
    the scene's card opens the editor."""
    from . import editor  # editor imports listen, which imports this module

    out = []
    try:
        refs = reference_scenes(data)
    except Unreadable as e:
        refs = set()
        if scenes:
            out.append(_problem(scenes[0].scene, e))
    trust = agreement_by_model(store, refs)
    for s in scenes:
        try:
            got = load_v2(data / s.scene)
        except Unreadable as e:
            out.append(_problem(s.scene, e))
            continue
        movie = pass2rules.has_editor(s.kind)  # ADR 0136: movie and in-engine scenes
        if got is None:
            if (
                movie
                and not (data / s.scene / "pass2.json").exists()
                and editor.sources(data / s.scene)["failed"]
            ):
                out.append(
                    QueueItem(
                        s.scene,
                        "pass2",
                        5,
                        "Pass 2 could not write this scene.",
                        url=f"/scene/{s.scene}/edit",
                        kind="pass2",
                        editable=True,
                    )
                )
            continue
        doc, sha = got
        url = f"/scene/{s.scene}/pass2"
        if movie and stale is not None and pass2rules.is_hand(doc) and stale(s.scene, doc):
            out.append(QueueItem(s.scene, "pass2", 5, HAND_STALE, url=f"/scene/{s.scene}/edit", kind="pass2",
                                 editable=True))  # fmt: skip

        def item(
            reason: str, scene: str = s.scene, url: str = url, movie: bool = movie
        ) -> QueueItem:
            return QueueItem(scene, "pass2", 5, reason, url=url, kind="pass2", editable=movie)

        texts, stale_t = effective_on(store, s.scene, TEXTS, sha)
        imp, stale_i = effective_on(store, s.scene, IMPORTANCE_T, sha)
        if stale_t or stale_i:
            # a pass 2 rerun or a direct change to the file alike (ADR 0147)
            out.append(
                item("This scene changed after your review. Save it again to keep its card.")
            )
        # a hand-made file's importance was set by a person (ADR 0100): no model to trust
        trusted = (
            pass2rules.is_hand(doc)
            or trust.get((doc["model"], doc["prompt_version"]), agreement([])).trusted
        )
        if imp is None and takes_importance(doc) and (s.scene in refs or not trusted):
            out.append(item("The importance of this scene's lines is not confirmed yet."))
        if texts is None:
            if not stale_t:  # a changed scene already says to save it
                out.append(item("The pass 2 texts are waiting for you."))
            # the review answers the flags; a brief still too long keeps its note on the page
            names = flag_names(doc, draft_entries(store, s.scene, sha))
            if names:  # one sentence for every flag: the card lists reasons, not one per flag
                out.append(item(f"Pass 2 flagged this scene: {', '.join(names)}."))
    return out


def _problem(scene: str, e: Exception) -> QueueItem:
    """A file that cannot be read: a note above the deck (stage 0, ADR 0092), not a card."""
    return QueueItem(scene, "pass2", 0, f"Can't read: {e}", url=f"/scene/{scene}", kind="problem")


def scene_cards(items: list[QueueItem]) -> list[QueueItem]:
    """One Check card per pass 2 scene (maintainer, 2026-12-07): stage_done counts a pass 2 scene once, so the open
    count must count scenes too. The card's reason is every distinct sentence of the scene's items, in order; a file
    problem (stage 0) stays a note of its own."""
    cards: dict[str, QueueItem] = {}
    out: list[QueueItem] = []
    for i in items:
        if i.stage == 0 or i.panel != "pass2":
            out.append(i)
        elif i.scene not in cards:
            cards[i.scene] = i
        elif i.reason not in cards[i.scene].reason:
            cards[i.scene] = replace(cards[i.scene], reason=f"{cards[i.scene].reason} {i.reason}")
    return out + list(cards.values())


# spec section 8: other scenes, a random 10% of entries per chapter, at least 20
RATE, MINIMUM = 0.10, 20
VERDICTS = ("correct", "wrong", "unsure")


def _ids(doc: dict) -> list[str]:
    return [e["id"] for e in doc.get("entries", []) if isinstance(e, dict) and "id" in e]


def chapter_sample(
    chapter: str, docs: list[tuple[str, dict, str]], refs: set[str]
) -> set[tuple[str, str]]:
    """Reference scenes: every entry. Other scenes: 10% of the chapter's entries, at least 20 (all when fewer).
    Entries are ranked by sha256(chapter + scene's pass2 hash + entry id) and the lowest k taken, so a pass 2 rerun
    on one scene redraws that scene's entries and moves the others' only through the shared cutoff."""

    def rank(scene_sha: str, eid: str) -> str:
        return hashlib.sha256(f"{chapter}\0{scene_sha}\0{eid}".encode()).hexdigest()

    every = {(s, i) for s, d, _ in docs if s in refs for i in _ids(d)}
    pool = sorted((rank(sha, i), s, i) for s, d, sha in docs if s not in refs for i in _ids(d))
    percent = round(RATE * 100)  # integer counts, no float rounding at the boundary
    k = min(len(pool), max(MINIMUM, -(-len(pool) * percent // 100)))
    return every | {(s, i) for _, s, i in pool[:k]}


def _chapter_docs(data: Path, scenes, chapter: str) -> list[tuple[str, dict, str]]:
    out = []
    for s in scenes:
        if s.chapter != chapter:
            continue
        try:
            got = load_v2(data / s.scene)
        except Unreadable:
            continue  # queue_items already carries the "unreadable" reason
        if got is not None:
            out.append((s.scene, *got))
    return out


def _refs(data: Path) -> set[str]:
    try:
        return reference_scenes(data)
    except Unreadable:
        return set()  # queue_items carries the reason


def sampled(data: Path, scenes, scene: str) -> set[str]:
    chapter = next(s.chapter for s in scenes if s.scene == scene)
    picked = chapter_sample(chapter, _chapter_docs(data, scenes, chapter), _refs(data))
    return {eid for s, eid in picked if s == scene}


def wrong_elsewhere(data: Path, scenes, store: Store, scene: str) -> bool:
    """Whether a wrong verdict the page cannot see is in effect in this chapter: in another scene, or here on a text
    whose fix is only a draft. Then every entry needs a verdict here too, as in verdict_items."""
    chapter = next(s.chapter for s in scenes if s.scene == scene)
    for name, doc, sha in _chapter_docs(data, scenes, chapter):
        got = verdicts_on(store, name, sha, effective_wording(store, name, doc, sha))
        wrong = {i for i, v in got.items() if v == "wrong"}
        if name == scene:
            page = verdicts_on(store, name, sha, page_wording(store, name, doc, sha))
            wrong -= {i for i, v in page.items() if v == "wrong"}
        if wrong:
            return True
    return False


def verdict_items(data: Path, scenes, store: Store) -> list[QueueItem]:
    refs = _refs(data)
    out = []
    for chapter in sorted({s.chapter for s in scenes}):
        docs = _chapter_docs(data, scenes, chapter)
        picked = chapter_sample(chapter, docs, refs)
        verdicts = {}
        for scene, doc, sha in docs:
            words = effective_wording(store, scene, doc, sha)
            verdicts[scene] = verdicts_on(
                store, scene, sha, words
            )  # unknown values count as missing
        # any current wrong verdict (sampled or not, on a scene whose pass2.json is unchanged) blocks the chapter
        wrong = any(v == "wrong" for vs in verdicts.values() for v in vs.values())
        for scene, doc, _ in docs:
            url = f"/scene/{scene}/pass2"
            if wrong:
                # an entry stays in full review until edited and set to correct (ADR 0046:23-24)
                if any(verdicts[scene].get(i) != "correct" for i in _ids(doc)):
                    reason = "A sampled entry in this chapter was wrong; review every entry here."
                    out.append(QueueItem(scene, "pass2", 5, reason, url=url, kind="pass2"))
                continue
            mine = [eid for s, eid in picked if s == scene]
            need = sum(1 for eid in mine if eid not in verdicts[scene])
            unsure = sum(1 for eid in mine if verdicts[scene].get(eid) == "unsure")
            if need:
                reason = f"{need} sampled entries need a verdict."
                out.append(QueueItem(scene, "pass2", 5, reason, url=url, kind="pass2"))
            if unsure:
                reason = f"{unsure} unsure verdicts need a decision."
                out.append(QueueItem(scene, "pass2", 5, reason, url=url, kind="pass2"))
    return out
