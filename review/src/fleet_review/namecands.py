"""Candidate moments for the names page (ADR 0070): the whole script table in game order, "someone says the name"
and "their first line" (two kinds, permanently: the box label is chosen at run time by the game, so the table
cannot carry it). Pure over the table, the borders and the log; never logs a line.

Matching: `candidates` matches whole words, case-insensitively, so "Wren's" (straight or curly apostrophe: neither
is a word character) matches the name "Wren" and "Wrenfield" does not. `propose_role` is stricter: exact case, so a
role is freed only by its exact speaker."""

import hashlib
import re
from dataclasses import dataclass

from . import bible, names, pass2rules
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


def _cand(kind, lines, i, index, own) -> dict:
    ln = lines[i]
    ctx = [x for x in lines[max(0, i - 2) : i] if x.event == ln.event]
    return {"kind": kind, "index": index, "event": ln.event, "order": ln.order, "chapter": ln.chapter,
            "scene": ln.scene, "t": ln.t, "end": ln.end, "speaker": ln.speaker, "text": ln.text,
            "context": [{"speaker": x.speaker, "text": x.text} for x in ctx], "approximate": ln.approximate,
            "hits": pass2rules._names_in(ln.text, own)}  # fmt: skip


def candidates(row: dict, lines: list[Line], per: int = 5) -> dict:
    own = _own(row)
    said = [i for i, x in enumerate(lines) if pass2rules._names_in(x.text, own)]
    first = next((i for i, x in enumerate(lines) if x.speaker == row["speaker"]), None)
    return {
        "said": [_cand("said", lines, i, n, own) for n, i in enumerate(said[:per])],
        "said_more": max(0, len(said) - per),
        "first": [] if first is None else [_cand("first", lines, first, 0, own)],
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


def propose_role(row: dict, lines: list[Line]) -> bool:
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
        if ch.get("action") == "decide":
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
        return "moved from the hand-written chapter file"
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


GROUPS = ("undecided", "role?", "check", "decided")


def row_id(speaker: str) -> str:
    """A row's element id: stable, and safe in a URL fragment whatever the speaker's name holds."""
    return "sp-" + hashlib.sha256(speaker.encode("utf-8")).hexdigest()[:10]


def clock(t: float) -> str:
    s = int(t)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def where(chapter: str | None, scene: str | None, event: str, order: int) -> str:
    """A moment in one line: `ch1 · ch1-s003 · 5` once captured, else `ch4 · e04_012 · 34`."""
    return f"{chapter or 'no chapter'} · {scene or event} · {order}"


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


def page_rows(record: dict, lines: list[Line], picks: dict[str, dict],
              captured_chapters: list[str]) -> list[dict]:  # fmt: skip
    """One row per speaker for the names page (ADR 0070), sorted undecided, role?, check, decided, then by first
    line in game order; rows the table no longer has come last (kept, never deleted). `affects` is the captured
    chapters whose view lists the speaker (names.chapter_view: who talks there, whose name is said there, and every
    migrated row), so the page can say which chapter files a change rewrites."""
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
    out = []
    for r in every:
        c = candidates(r, lines)
        own = _own(r)
        said_in = {x.chapter for x in lines if x.chapter and pass2rules._names_in(x.text, own)}
        token = bible.token_fallback(r) is not None
        check = check_reason(r, picks.get(r["speaker"]), c)
        if r["kind"] == "name" and propose_role(r, lines):
            group = "role?"
        elif r["kind"] == "name" and r["known_from"] == names.UNSET:
            group = "undecided"
        elif check:
            group = "check"
        else:
            group = "decided"
        mine = talks.get(r["speaker"], set())
        cap = set(captured_chapters)
        affects = cap if r["decided_by"] == "migrated" else cap & (mine | said_in)
        sh = [
            f for f in dict.fromkeys(own) if f.casefold() in shared and f.casefold() not in marked
        ]
        sh_ok = [f for f in dict.fromkeys(own) if f.casefold() in shared and f.casefold() in marked]
        others = {f: [s for s in shared[f.casefold()] if s != r["speaker"]] for f in sh + sh_ok}
        fl = first.get(r["speaker"])
        out.append({
            "speaker": r["speaker"], "id": row_id(r["speaker"]), "box": r["box"], "forms": list(r["forms"]),
            "kind": r["kind"], "known_from": r["known_from"], "decided_by": r["decided_by"], "group": group,
            "check": check, "token": token, "not_in_table": fl is None,
            "chapters": sorted(mine, key=chapter_order), "first_key": fl.key if fl else None,
            "first": where(fl.chapter, fl.scene, fl.event, fl.order) if fl else None,
            "cands": c, "pick": _picked(r, c), "shared": sh, "shared_ok": sh_ok, "shared_with": others,
            "reveal": _reveal(r, at), "affects": sorted(affects, key=chapter_order),
            "name": bible.display_name(r), "moments": _moments(c, pos), "reveal_chapter": _reveal_chapter(r, at),
        })  # fmt: skip
    far = (1, FAR)
    out.sort(key=lambda x: (x["not_in_table"], GROUPS.index(x["group"]), x["first_key"] or far))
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


def _moments(c: dict, pos: dict[tuple[str, int], int]) -> list[dict]:
    """The candidates as the page lists them: in game order, a first line that is also where the name is said shown
    once (as the said candidate, which is what the default pick is)."""
    fc = c["first"][0] if c["first"] else None
    at = (fc["event"], fc["order"]) if fc else None
    out = [{"cand": s, "also_first": (s["event"], s["order"]) == at} for s in c["said"]]
    if fc is not None and not any(m["also_first"] for m in out):
        out.append({"cand": fc, "also_first": False})
    return sorted(out, key=lambda m: pos.get((m["cand"]["event"], m["cand"]["order"]), FAR))


def describe_change(change: dict, lines: list[Line]) -> str:
    """The rail's Last change in one line ("Wren: known from ch2 · ch2-s004 · 14"); no line text."""
    action, who = change.get("action"), change.get("speaker")
    if action == "shared":
        return f"{change.get('form')}: {'shared on purpose' if change.get('on') else 'no longer shared on purpose'}"
    if action == "decide":
        k = change.get("known_from")
        if k is None:
            return f"{who}: never in the game"
        ln = next(
            (x for x in lines if (x.event, x.order) == (k.get("event"), k.get("order"))), None
        )
        at = (
            where(ln.chapter, ln.scene, ln.event, ln.order)
            if ln
            else f"{k.get('event')} · {k.get('order')}"
        )
        return f"{who}: known from {at}"
    if action == "kind":
        return f"{who}: {change.get('kind')}"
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
