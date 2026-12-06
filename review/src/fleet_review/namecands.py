"""Candidate moments for the names page (ADR 0070): the whole script table in game order, "someone says the name"
and "their first line" (two kinds, permanently: the box label is chosen at run time by the game, so the table
cannot carry it). Pure over the table, the borders and the log; never logs a line.

Matching: `candidates` matches whole words, case-insensitively, so "Wren's" (straight or curly apostrophe: neither
is a word character) matches the name "Wren" and "Wrenfield" does not. `propose_role` is stricter: exact case, so a
role is freed only by its exact speaker."""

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


def with_table_speakers(record: dict, lines: list[Line]) -> list[dict]:
    have = {r["speaker"] for r in record["speakers"]}
    extra = []
    for x in lines:
        if x.speaker and x.speaker.strip() and x.speaker not in have:
            have.add(x.speaker)
            extra.append({"speaker": x.speaker, "box": x.speaker, "forms": [], "kind": "name",
                          "known_from": names.UNSET, "decided_by": "maintainer"})  # fmt: skip
    return record["speakers"] + extra
