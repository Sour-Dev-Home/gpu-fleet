"""Candidate moments for the names page (ADR 0070): the whole script table in game order, "someone says the name"
and "their first line" (two kinds, permanently: the box label is chosen at run time by the game, so the table
cannot carry it). Pure over the table, the borders and the log; never logs a line.

Matching: `candidates` matches whole words, case-insensitively, so "Wren's" (straight or curly apostrophe: neither
is a word character) matches the name "Wren" and "Wrenfield" does not. `propose_role` is stricter: exact case, so a
role is freed only by its exact speaker."""

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import quote

from . import bible, names, pass2rules
from .leftovers import clock as mmss
from .state import QueueItem
from .store import Store

FAR = 10**9


@dataclass(frozen=True)
class Line:
    key: tuple
    chapter: str | None
    event: str
    order: int
    speaker: str | None
    text: str
    scene: str | None
    t: float | None
    end: float | None
    approximate: bool


def game_lines(rows, chapters, captured) -> list[Line]:
    out = []
    for r in rows:
        ev, o = r["scene"], r["order"]
        ch = names.chapter_of_event(ev, captured)
        rank = names.chapter_rank(ch)
        cs = chapters.get(ch) if ch else None
        scene = cs.scene_for(ev, o) if cs else None
        if ch is None:
            key = (1, FAR, 1, ev, o)
        elif scene is not None:
            key = (0, rank if rank is not None else FAR, 0, cs.order.index(scene), o)
        else:
            key = (0, rank if rank is not None else FAR, 1, ev, o)
        t, end = cs.times.get((ev, o), (None, None)) if cs else (None, None)
        who = r.get("speakerName") if isinstance(r.get("speakerName"), str) else None
        text = r["text"] if isinstance(r.get("text"), str) else ""
        out.append(Line(key, ch, ev, o, who, text, scene, t, end, scene is None))
    return sorted(out, key=lambda x: x.key)


def _own(row) -> list[str]:
    return [row["speaker"], *row["forms"]]


def _cand(kind, lines, i, index, own, exact=()) -> dict:
    ln = lines[i]
    ctx = [x for x in lines[max(0, i - 2) : i] if x.event == ln.event]
    return {"kind": kind, "index": index, "event": ln.event, "order": ln.order, "chapter": ln.chapter,
            "scene": ln.scene, "t": ln.t, "end": ln.end, "speaker": ln.speaker, "text": ln.text,
            "context": [{"speaker": x.speaker, "text": x.text} for x in ctx], "approximate": ln.approximate,
            "hits": pass2rules._names_in(ln.text, own, exact)}  # fmt: skip


_WORD = re.compile(r"\w+")


def _plain(s: str) -> bool:
    """True when casefold() and the matcher's re.IGNORECASE agree on every character of s: ASCII, or a character
    with no case at all (its own lower, upper and casefold; curly quotes, dashes, CJK). Anything cased beyond ASCII
    (é, Greek, Turkish İ and ı, U+0345, the Kelvin sign) is left to the matcher (re-review N1)."""
    return s.isascii() or all(
        c.isascii() or c == c.lower() == c.upper() == c.casefold() for c in set(s)
    )


class SaidIndex:
    """One game-wide pass over the lines for the names page (Task 6 review I2): each word, casefolded, to the lines
    that hold it, and each speaker's first line. A whole-word match of a name puts every word of the name on a word
    boundary of the line, so only the lines holding the name's rarest word are checked, with the guards' own matcher
    (pass2rules._names_in): the answers are the full scan's. That holds only where casefold() and re.IGNORECASE fold
    alike (_plain), so a line that is not plain is always checked, and a name with a character that is not plain, or
    with no word character, is checked against every line."""

    def __init__(self, lines: list[Line]):
        self.lines = lines
        self.by_word: dict[str, list[int]] = {}
        self.first: dict[str, int] = {}
        # lines whose words casefold() may split or join unlike the matcher
        self.always: list[int] = []
        self._said: dict[tuple[str, ...], list[int]] = {}
        for i, x in enumerate(lines):
            if not _plain(x.text):
                self.always.append(i)
            for w in set(_WORD.findall(x.text.casefold())):
                self.by_word.setdefault(w, []).append(i)
            if x.speaker is not None:
                self.first.setdefault(x.speaker, i)

    def said(self, own: list[str], exact: list[str] | tuple[str, ...] = ()) -> list[int]:
        """The lines that say one of own; a name in exact (ADR 0086) only in its exact spelling. The casefolded
        word index still finds its lines (a superset); the matcher drops the ones with another spelling."""
        key = (tuple(own), tuple(sorted(exact)))
        if key not in self._said:
            look: set[int] | None = set(self.always)
            for f in own:
                words = _WORD.findall(f.casefold())
                if not words or not _plain(f):
                    # nothing to look up, or casefold() may not find it: check every line
                    look = None
                    break
                look |= set(min((self.by_word.get(w, []) for w in words), key=len))
            where = range(len(self.lines)) if look is None else sorted(look)
            self._said[key] = [
                i for i in where if pass2rules._names_in(self.lines[i].text, own, exact)
            ]
        return self._said[key]


def said_lines(row: dict, lines: list[Line], index: SaidIndex | None = None) -> list[int]:
    """The lines that say the name as the finder counts them, in game order: the guards' matcher, and for a marked
    name (ADR 0087) only where it is said as a name."""
    own, exact = _own(row), pass2rules.exact_case_forms([row])
    if index is not None:
        said = index.said(own, exact)
    else:
        said = [i for i, x in enumerate(lines) if pass2rules._names_in(x.text, own, exact)]
    if exact:  # a marked name (ADR 0087): a reveal moment says it as a name, not as a sentence's first word
        said = [i for i in said if any(_said_as_name(lines[i].text, f) for f in exact)]
    return said


def said_count(row: dict, lines: list[Line], index: SaidIndex | None = None) -> int:
    """ADR 0088: what `waiting.said` stores, and what a waiting name's return is measured against."""
    return len(said_lines(row, lines, index))


def candidates(row: dict, lines: list[Line], per: int = 5, index: SaidIndex | None = None) -> dict:
    own, exact = _own(row), pass2rules.exact_case_forms([row])
    said = said_lines(row, lines, index)
    if index is not None:
        first = index.first.get(row["speaker"])
    else:
        first = next((i for i, x in enumerate(lines) if x.speaker == row["speaker"]), None)
    return {
        "said": [_cand("said", lines, i, n, own, exact) for n, i in enumerate(said[:per])],
        "said_more": max(0, len(said) - per),
        "first": [] if first is None else [_cand("first", lines, first, 0, own, exact)],
    }


def default_pick(c: dict) -> dict | None:
    return (c["said"] or c["first"] or [None])[0]


def _said_as_name(text: str, word: str) -> bool:
    """Case-sensitive, whole word. At a sentence start (where any word is capitalised) it counts only when called
    out: followed by a comma, "!" or "?" ("Wren, wait.")."""
    for m in re.finditer(rf"(?<!\w){re.escape(word)}(?!\w)", text):
        before = text[: m.start()].rstrip()
        if not before or before[-1] in '.!?"“':
            if text[m.end() : m.end() + 1] in (",", "!", "?"):
                return True
        else:
            return True
    return False


def propose_role(row: dict, lines: list[Line], index: SaidIndex | None = None) -> bool:
    # The exact-case rule is deliberate and differs from candidate matching (case-insensitive): a role is freed
    # only by its exact speaker (ADR 0070, Task 3).
    if row["kind"] != "name" or (
        row["decided_by"] == "maintainer" and row["known_from"] != names.UNSET
    ):
        return False
    if (
        bible.token_fallback(row) is not None
        or row["box"].strip().casefold() != row["speaker"].casefold()
    ):
        return False
    if (
        index is not None
    ):  # the exact-case lines are among the case-insensitive ones the index holds
        if row["speaker"] not in index.first:
            return False
        return not any(
            _said_as_name(lines[i].text, row["speaker"]) for i in index.said([row["speaker"]])
        )
    if not any(x.speaker == row["speaker"] for x in lines):
        return False  # no first line to start the box from (spec decision 7)
    return not any(_said_as_name(x.text, row["speaker"]) for x in lines)


def shared_forms(rows: list[dict]) -> dict[str, list[str]]:
    by: dict[str, set[str]] = {}
    for r in rows:
        for f in {r["speaker"], *r["forms"]}:
            by.setdefault(f.casefold(), set()).add(r["speaker"])
    return {f: sorted(s, key=str.lower) for f, s in by.items() if len(s) > 1}


def last_picks(store: Store) -> dict[str, dict]:
    rows = [c for c in store.history(names.SCOPE) if c.target == names.TARGET]
    undone = {c.supersedes for c in rows if c.kind == "revert"}
    out: dict[str, dict] = {}
    for c in rows:
        ch = c.value.get("change", {}) if c.kind != "revert" and c.id not in undone else {}
        if ch.get("action") in (
            "decide",
            "undecide",
        ):  # ADR 0088: back to undecided drops the pick too
            if ch.get("pick"):
                out[ch["speaker"]] = ch["pick"]
            else:
                out.pop(ch["speaker"], None)
    return out


def pick_ok(pick) -> bool:
    """The shape of a logged pick; the one rule for reading it back (check_reason) and for accepting it."""
    return isinstance(pick, dict) and (
        isinstance(pick.get("kind"), str)
        and isinstance(pick.get("index"), int)
        and not isinstance(pick.get("index"), bool)
        and isinstance(pick.get("event"), str)
        and isinstance(pick.get("order"), int)
        and not isinstance(pick.get("order"), bool)
    )


def check_reason(row: dict, pick: dict | None, c: dict) -> str | None:
    if row["decided_by"] == "migrated":
        return "moment moved"
    if pick is None:
        return None
    if not pick_ok(pick):
        return "malformed pick in the log"
    if not pick.get("approximate"):
        return None
    now = c.get(pick["kind"], [])
    at = now[pick["index"]] if 0 <= pick["index"] < len(now) else None
    if at is not None and at["approximate"]:
        return None  # its chapter is still not captured
    if at is None or (at["event"], at["order"]) != (pick["event"], pick["order"]):
        return "its chapter was captured and that moment moved"
    return None


GROUPS = (
    "card",
    "waiting",
    "check",
    "decided",
)  # ADR 0088: a proposed role is step 1's reason, not a group


def row_id(speaker: str) -> str:
    """A row's element id: stable, and safe in a URL fragment whatever the speaker's name holds."""
    return "sp-" + hashlib.sha256(speaker.encode("utf-8")).hexdigest()[:10]


def clock(t: float) -> str:
    s = int(t)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def where(chapter: str | None, scene: str | None, event: str, order: int) -> str:
    """A moment in one line: `ch1 · ch1-s003 · 5` once captured, else `ch4 · e04_012 · 34`."""
    return f"{chapter or 'no chapter'} · {scene or event} · {order}"


def at_label(chapter: str | None, scene: str | None, event: str, t: float | None) -> str:
    """A moment as a person reads it (ADR 0093 Names 6): `d1-s001 at 0:03` once captured and timed, else the scene
    alone, else the chapter and event (`ch4 · e04_012_001`). No line numbers."""
    if scene and t is not None:
        return f"{scene} at {mmss(t)}"
    if scene:
        return scene
    return f"{chapter or 'no chapter'} · {event}"


def _when(row: dict, at: dict[tuple[str, int], Line]) -> str:
    """Usable from for a decided name: `_reveal` in at_label's words (the bible card keeps `reveal`)."""
    k = row["known_from"]
    ln = at.get((k["event"], k["order"]))
    if ln is None:
        return at_label(names.chapter_of_event(k["event"], {}), None, k["event"], None)
    return at_label(ln.chapter, ln.scene, ln.event, ln.t) + (
        " (approximate)" if ln.approximate else ""
    )


def _reveal(row: dict, at: dict[tuple[str, int], Line]) -> str:
    if row["kind"] == "role":
        return "not guarded"
    k = row["known_from"]
    if k == names.UNSET:
        return "undecided"
    if k is None:
        return "never in the game"
    ln = at.get((k["event"], k["order"]))
    if ln is None:  # a migrated "from line 1" (order 0), or a line a new export dropped
        return where(names.chapter_of_event(k["event"], {}), None, k["event"], k["order"])
    out = where(ln.chapter, ln.scene, ln.event, ln.order)
    if ln.t is not None:
        out += f" · {clock(ln.t)}"
    return out + (" (approximate)" if ln.approximate else "")


def _around(text: str, m: re.Match, words: int = 3) -> str:
    """A few words either side of a match, with "…" where the line goes on: step 2's example (ADR 0088)."""
    pre = re.search(rf"(?:\S+\s+){{0,{words}}}$", text[: m.start()]).group(0)
    post = re.match(rf"\S*(?:\s+\S+){{0,{words}}}", text[m.end() :]).group(0)
    lead = "…" if len(pre) < m.start() else ""
    tail = "…" if m.end() + len(post) < len(text) else ""
    return f"{lead}{pre}{m.group(0)}{post}{tail}"


def lowercase(row: dict, lines: list[Line], index: SaidIndex | None = None) -> dict:
    """Step 2's evidence (ADR 0088): the lines where the speaker or a form occurs, whole word, in a spelling other than
    its own (a case-insensitive match minus the exact one), counted once per line, with the first such spelling and a
    few words around it. For the page only: never logged or written."""
    own = _own(row)
    if index is not None:
        where = index.said(own)
    else:
        where = [i for i, x in enumerate(lines) if pass2rules._names_in(x.text, own)]
    forms = sorted(set(own), key=len, reverse=True)  # "Wren Halloway" before "Wren"
    pat = re.compile("|".join(rf"(?<!\w){re.escape(f)}(?!\w)" for f in forms), re.IGNORECASE)
    hits = []
    for i in where:
        m = next((m for m in pat.finditer(lines[i].text) if m.group(0) not in own), None)
        if m is not None:
            hits.append((i, m))
    if not hits:
        return {"count": 0, "word": "", "example": ""}
    i, m = hits[0]
    return {"count": len(hits), "word": m.group(0), "example": _around(lines[i].text, m)}


def _usable(row: dict, group: str, at: dict[tuple[str, int], Line]) -> str:
    """The table's "Usable from" (ADR 0088): a result, not a state name."""
    if row["kind"] == "role":
        return "from the start"
    if row["known_from"] == names.UNSET:
        return "waiting for later lines" if group == "waiting" else "to decide"
    if row["known_from"] is None:
        return "never"
    return _when(row, at)


def card_rows(rows: list[dict]) -> list[dict]:
    """ADR 0088: the names the card asks about, next first: by the first line that speaks or says the name; a row the
    table no longer has (no line speaks or says it, so no `next_key`) comes last. Not `not_in_table`: a name only
    said, never speaking, has no first line yet belongs where its first mention falls."""
    return sorted(
        (r for r in rows if r["group"] == "card"), key=lambda r: r["next_key"] or (1, FAR)
    )


def page_rows(record: dict, lines: list[Line], picks: dict[str, dict],
              captured_chapters: list[str]) -> list[dict]:  # fmt: skip
    """One row per speaker for the names page (ADR 0070, ADR 0088), sorted card, waiting, check, decided, then by
    first line in game order; rows the table no longer has come last (kept, never deleted). `affects` is the captured
    chapters whose view lists the speaker (names.chapter_view: who talks there, whose name is said there, and every
    migrated row), so the page can say which chapter files a change rewrites. ADR 0088 adds `waiting` (the record's
    field on an undecided name), `returned` (the finder now has more said-as-name lines than when it was set to wait:
    back on the card), `proposed_role` (step 1's reason), `lowercase` (step 2's evidence), `usable` (the table's
    "Usable from") and `next_key` (the card's order: the first line that speaks or says the name)."""
    every = with_table_speakers(record, lines)
    shared = shared_forms(every)
    marked = {f.casefold() for f in record["shared_forms"]}
    at: dict[tuple[str, int], Line] = {}
    for x in lines:
        at.setdefault((x.event, x.order), x)
    first: dict[str, Line] = {}
    talks: dict[str, set[str]] = {}
    for x in lines:
        if x.speaker:
            first.setdefault(x.speaker, x)
            if x.chapter:
                talks.setdefault(x.speaker, set()).add(x.chapter)
    pos: dict[tuple[str, int], int] = {}
    for i, x in enumerate(lines):
        pos.setdefault((x.event, x.order), i)
    index = SaidIndex(lines)
    shown = display_names(every)
    out = []
    for r in every:
        said_idx = said_lines(r, lines, index)
        c = candidates(r, lines, index=index)
        own = _own(r)
        said_in = {
            lines[i].chapter
            for i in index.said(own, pass2rules.exact_case_forms([r]))
            if lines[i].chapter
        }
        token = bible.token_fallback(r) is not None
        check = check_reason(r, picks.get(r["speaker"]), c)
        unset = r["kind"] == "name" and r["known_from"] == names.UNSET
        waiting = r.get("waiting") if unset else None
        returned = waiting is not None and len(said_idx) > waiting["said"]
        if unset:
            group = "waiting" if waiting is not None and not returned else "card"
        elif check:
            group = "check"
        else:
            group = "decided"
        reveal = _reveal(r, at)
        mine = talks.get(r["speaker"], set())
        cap = set(captured_chapters)
        affects = cap if r["decided_by"] == "migrated" else cap & (mine | said_in)
        sh = [
            f for f in dict.fromkeys(own) if f.casefold() in shared and f.casefold() not in marked
        ]
        sh_ok = [f for f in dict.fromkeys(own) if f.casefold() in shared and f.casefold() in marked]
        # the page shows these, so by display name: "the protagonist", never the default name (re-review N2)
        others = {
            f: [shown[s] for s in shared[f.casefold()] if s != r["speaker"]] for f in sh + sh_ok
        }
        fl = first.get(r["speaker"])
        firsts = [
            k
            for k in (fl.key if fl else None, lines[said_idx[0]].key if said_idx else None)
            if k is not None
        ]
        out.append({
            "speaker": r["speaker"], "id": row_id(r["speaker"]), "box": r["box"], "forms": list(r["forms"]),
            "kind": r["kind"], "known_from": r["known_from"], "decided_by": r["decided_by"], "group": group,
            "check": check, "token": token, "not_in_table": fl is None,
            "chapters": sorted(mine, key=chapter_order), "first_key": fl.key if fl else None,
            "first": where(fl.chapter, fl.scene, fl.event, fl.order) if fl else None,
            "cands": c, "pick": _picked(r, c), "shared": sh, "shared_ok": sh_ok, "shared_with": others,
            "reveal": reveal, "affects": sorted(affects, key=chapter_order),
            "name": shown[r["speaker"]], "moments": _moments(c, pos, shown),
            "reveal_chapter": _reveal_chapter(r, at), "unset": unset,
            "said_in": sorted(said_in, key=chapter_order), "exact_case": r.get("exact_case") is True,
            "waiting": waiting, "returned": returned,
            "proposed_role": r["kind"] == "name" and propose_role(r, lines, index),
            "lowercase": lowercase(r, lines, index), "usable": _usable(r, group, at),
            "next_key": min(firsts) if firsts else None,
        })  # fmt: skip
    far = (1, FAR)
    out.sort(key=lambda x: (x["not_in_table"], GROUPS.index(x["group"]), x["first_key"] or far))
    return out


class _Shown(dict):
    """speaker -> how the page shows them; a speaker with no row (a token id in a line) is still never its token."""

    def __missing__(self, speaker):
        return bible.display_name({"speaker": speaker, "box": ""}) if speaker else speaker


def display_names(rows: list[dict]) -> dict:
    """How the page shows each speaker (bible.display_name): the protagonist as its stand-in, never the default name
    (Task 6 review M1). For visible text only; data-* attributes keep the speaker id."""
    return _Shown({r["speaker"]: bible.display_name(r) for r in rows})


REWRITE_ANCHOR = "names-problem"  # the names page's banner with the Rewrite button


def queue_items(views: dict[str, "names.View"], first_scene: dict[str, str],
                shown: dict | None = None) -> list[QueueItem]:  # fmt: skip
    """One queue item per captured chapter whose view is withheld (ADR 0070): the undecided count (the names page's
    `?filter=undecided&chapter=` rows: no reveal decided, a proposed role included) or, for a gap, why. `shown` maps a
    speaker to the name the page shows, so a gap reason never says the protagonist's default name."""
    shown = shown or {}
    out = []
    for ch, v in views.items():
        if ch not in first_scene:
            continue
        # the file could name a character too early (review I2): a Check card with Rewrite
        if not v.on_disk:
            out.append(QueueItem(first_scene[ch], "names", 5, f"names.json for {ch} is out of date; rewrite it.",
                                 url=f"/names#{REWRITE_ANCHOR}", kind="names"))  # fmt: skip
        if v.doc is not None:
            continue
        if v.waiting:
            out.append(QueueItem(first_scene[ch], "names", 5,
                                 f"{len(v.waiting)} speakers in {ch} have no name decided yet.",
                                 url=f"/names?filter=undecided&chapter={quote(ch)}", kind="names"))  # fmt: skip
            continue
        parts = []
        for part in v.why.split("; "):
            for sp, name in shown.items():
                if name != sp and part.startswith(f"{sp}: "):
                    part = f"{name}: {part[len(sp) + 2 :]}"
            parts.append(part)
        out.append(QueueItem(first_scene[ch], "names", 5, f"Names for {ch} are held back: {'; '.join(parts)}.",
                             url="/names", kind="names"))  # fmt: skip
    return out


def _reveal_chapter(row: dict, at: dict[tuple[str, int], Line]) -> str | None:
    """The chapter a name is revealed in, for the "Revealed in chN" filter (spec 5); None when there is no moment."""
    k = row["known_from"]
    if row["kind"] == "role" or not isinstance(k, dict):
        return None
    ln = at.get((k["event"], k["order"]))
    return ln.chapter if ln else names.chapter_of_event(k["event"], {})


def chapter_order(ch: str) -> tuple:
    rank = names.chapter_rank(ch)
    return (rank is None, rank or 0, ch)


def _moments(c: dict, pos: dict[tuple[str, int], int], shown: dict) -> list[dict]:
    """The candidates as the page lists them: in game order, a first line that is also where the name is said shown
    once (as the said candidate, which is what the default pick is). `who` and `context_who` are the speakers as
    the page shows them."""
    fc = c["first"][0] if c["first"] else None
    at = (fc["event"], fc["order"]) if fc else None
    out = [{"cand": s, "also_first": (s["event"], s["order"]) == at} for s in c["said"]]
    if fc is not None and not any(m["also_first"] for m in out):
        out.append({"cand": fc, "also_first": False})
    for m in out:
        m["who"] = shown[m["cand"]["speaker"]]
        m["context_who"] = [shown[x["speaker"]] for x in m["cand"]["context"]]
    return sorted(out, key=lambda m: pos.get((m["cand"]["event"], m["cand"]["order"]), FAR))


def describe_change(change: dict, lines: list[Line], shown: dict | None = None) -> str:
    """The rail's Last change in one line ("Wren: known from ch2 · ch2-s004 · 14"); no line text. `shown`
    (display_names) puts the protagonist's stand-in in place of the default name."""
    action, who = change.get("action"), change.get("speaker")
    if shown is not None and isinstance(who, str):
        who = shown[who]
    if action == "shared":
        return f"{change.get('form')}: {'shared on purpose' if change.get('on') else 'no longer shared on purpose'}"
    if action == "decide":
        k = change.get("known_from")
        if k is None:
            return f"{who}: never in the game"
        ln = next(
            (x for x in lines if (x.event, x.order) == (k.get("event"), k.get("order"))), None
        )
        at = at_label(ln.chapter, ln.scene, ln.event, ln.t) if ln else str(k.get("event"))
        return f"{who}: known from {at}"
    if action == "kind":
        return f"{who}: {'label' if change.get('kind') == 'role' else 'name'}"
    if action == "wait":
        return f"{who}: waiting for later lines"
    if action == "unwait":
        return f"{who}: back on the card"
    if action == "undecide":
        return f"{who}: back to undecided"
    return f"{who}: {action}" if who else str(action)


def _picked(row: dict, c: dict) -> dict | None:
    """The candidate checked on the page: the one at the row's current reveal when it is listed, else the default."""
    k = row["known_from"]
    if isinstance(k, dict):
        for cand in c["said"] + c["first"]:
            if (cand["event"], cand["order"]) == (k["event"], k["order"]):
                return cand
    return default_pick(c)


def with_table_speakers(record: dict, lines: list[Line]) -> list[dict]:
    have = {r["speaker"] for r in record["speakers"]}
    extra = []
    for x in lines:
        if x.speaker and x.speaker.strip() and x.speaker not in have:
            have.add(x.speaker)
            extra.append({"speaker": x.speaker, "box": x.speaker, "forms": [], "kind": "name",
                          "known_from": names.UNSET, "decided_by": "maintainer"})  # fmt: skip
    return record["speakers"] + extra
