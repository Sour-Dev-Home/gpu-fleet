"""The pass 2 page, one text at a time (ADR 0093, 0107): the scene's video and the shown text's shots, the list of
texts, and one text with its answers. The server renders every text once; pass2.js (rules in pass2-plan.js) shows one
at a time. Words, not codes: the place in words, a flag as a note on the text it concerns."""

import json
import re
from html import escape as esc

from . import bible, pass2rules
from .leftovers import clock
from .pages import _page, count, fold, frame, kbd, snap
from .pass2review import too_long

KIND_WORDS = {"orientation": "Scene opening", "box": "At a line", "silent": "Quiet moment", "choice": "At a choice",
              "card": "Scene card", "recap": "Recap"}  # fmt: skip
FIXED_PLACE = {
    "orientation": "Before the first line",
    "card": "Before playback",
    "recap": "After the movie",
}
FLAG_WORDS = {
    "join-low": "Pass 2 was not sure which frames go with this line.",
    "silent-unsure": "The model was not sure this moment is quiet.",
    "cue-over-speech": "A voice runs over this cue's shots: it sits at the end of that line, not in a silence.",  # ADR 0115
    "cue-early": "This cue may name something before it is on screen: check it on the video.",  # ADR 0145
    "gap-overflow": "The brief may run into the next voice.",
    "over-cap": "A text is longer than its cap: shorten it before export.",  # ADR 0096; the counter shows which
    "fragment": "A cue is not a full sentence: rewrite it before export.",  # ADR 0114
    "cue-sentences": "A cue runs past two sentences: shorten it to one or two short ones before export.",  # ADR 0115
    "setup": "A card or an orientation runs past two sentences: keep the setup, move the rest to the recap.",  # ADR 0115
    "no-importance": "Pass 2 proposed no importance for some texts: set it before export.",  # ADR 0105
}
QUIET_FLAGS = (
    "silent-unsure",
    "cue-over-speech",
    "cue-early",
)  # flags whose reasons name a quiet moment by its id
IMPORTANCE_WORDS = (("essential", "Essential", "E"), ("detail", "Detail", "D"))
VERDICT_WORDS = (("correct", "Correct", "1"), ("wrong", "Wrong", "2"), ("unsure", "Unsure", "3"))
VERDICTS = tuple(v for v, _, _ in VERDICT_WORDS)
HOW = (
    "<p>Play each text's moment, fix the wording, and answer what the list says is missing. Save works at any time; "
    "the server checks the texts with pass 2's own rules once nothing is missing.</p>"
    "<p>The verdict judges the text as it is written now, after your edits. Only sampled texts ask for one; a Wrong "
    "anywhere in the chapter makes every text ask.</p>"
    f"<p>Keys: {kbd('J')} {kbd('K')} next and previous, {kbd('E')} {kbd('D')} importance, {kbd('1')} {kbd('2')} "
    f"{kbd('3')} verdict, {kbd('U')} undo; {kbd('Esc')} leaves a field.</p>"
)


def _line_key(e: dict) -> str:
    return pass2rules.key_of(e["event"], e["order"])


def line_numbers(entries: list[dict]) -> dict[str, int]:
    """Each line key the texts name, numbered 1, 2, ... in scene order (entries by seq): a box or choice text by its
    own line, a quiet moment by the line it follows."""
    out: dict[str, int] = {}
    for e in sorted(entries, key=lambda e: e["seq"]):
        k = _line_key(e) if e["type"] in ("box", "choice") else e.get("after")
        if k and k not in out:
            out[k] = len(out) + 1
    return out


def place_words(e: dict, numbers: dict[str, int]) -> str:
    t = e["type"]
    if t in FIXED_PLACE:
        return FIXED_PLACE[t]
    if t == "box":
        label = e.get("label")
        who = (
            pass2rules.TOKEN_FALLBACKS.get(label, label)
            if isinstance(label, str) and label
            else None
        )
        return (
            f"At {who[:1].upper()}{who[1:]}'s line" if who else f"At line {numbers[_line_key(e)]}"
        )
    if t == "choice":
        return f"At the choice, line {numbers[_line_key(e)]}"
    if "at" in e:  # a movie's quiet moment
        return f"At {clock(e['at'])}"
    return f"After line {numbers[e['after']]}" if e.get("after") else "At the start"


def flag_notes(doc: dict) -> dict[str, list[str]]:
    """entry id -> the words of each known flag whose reasons name it: a box or choice by `line <event>:<order>`, a
    quiet moment by its id; whole keys only (demo:1 is not demo:12)."""
    out: dict[str, list[str]] = {}
    for f in doc.get("flags", []):
        words = FLAG_WORDS.get(f.get("flag")) if isinstance(f, dict) else None
        if not words:
            continue
        text = " ".join(r for r in f.get("reasons", []) if isinstance(r, str))
        for e in doc["entries"]:
            if f["flag"] == "no-importance":  # its reasons are entry ids, matched whole
                if e["id"] in f.get("reasons", []) and words not in out.setdefault(e["id"], []):
                    out[e["id"]].append(words)
                continue
            if e["type"] in ("box", "choice") and f["flag"] not in QUIET_FLAGS:
                # `line demo:12: ...` (a trailing colon) matches; demo:1 is not demo:12
                pat = rf"\bline {re.escape(_line_key(e))}(?!\w)(?!:\w)"
            elif e["type"] == "silent" and f["flag"] in QUIET_FLAGS:
                pat = rf"(?<![\w:]){re.escape(e['id'])}(?![\w:])"
            else:
                continue
            if re.search(pat, text) and words not in out.setdefault(e["id"], []):
                out[e["id"]].append(words)
    return out


def counter(n: int, cap: int) -> tuple[str, bool]:
    """pass2-plan.js counter, for the first paint."""
    if n > cap:
        return f"{n - cap} over", True
    if n >= cap * 0.8:
        return f"{cap - n} left", False
    return "", False


def missing_of(e: dict, cur: dict, imp: str | None, ver: str | None, asked: bool, cfg: dict) -> str:
    """pass2-plan.js missingOf, for the first paint: "over", "importance", "verdict" or "" (nothing to do)."""
    bcap, fcap = pass2rules.caps_of(e["type"], cfg)
    if len(cur["brief"]) > bcap or len(cur["full"]) > fcap:
        return "over"
    if e["type"] in pass2rules.PROPOSES and not imp:
        return "importance"
    return "verdict" if asked and ver != "correct" else ""


def progress_line(n: int, over: int, imp: int, ver: int) -> str:
    """pass2-plan.js progressLine, for the first paint."""
    if not n:
        return "No texts in this draft."
    parts = [
        count(over, "is too long", "are too long") if over else "",
        count(imp, "needs an importance", "need an importance") if imp else "",
        count(ver, "needs a verdict", "need a verdict") if ver else "",
    ]
    return ", ".join(p for p in parts if p) + "." if any(parts) else "Nothing left to check."


def span_of(e: dict, shots: dict[int, float], lo: float, hi: float) -> tuple[float, float] | None:
    """The text's moment: from its first shot's start to the end of its last one, inside the scene; None without a
    known shot."""
    mine = [shots[s] for s in e["shots"] if s in shots]
    if not mine:
        return None
    a, b = max(lo, min(mine)), min([hi, *(t for t in shots.values() if t > max(mine))])
    return (a, b) if b > a else None


def _seg(decision: str, label_id: str, options, saved: str | None) -> str:
    buttons = "".join(
        f"<button type=button data-v={v} aria-pressed={'true data-saved' if v == saved else 'false'}>"
        f"{esc(word)} {kbd(key)}</button>"
        for v, word, key in options
    )
    return f"<span class=seg role=group aria-labelledby={label_id} data-decision={decision}>{buttons}</span>"


def _field(kind: str, word: str, seq: int, text: str, cap: int) -> str:
    fid = f"p2-{kind}-{seq}"
    said, over = counter(len(text), cap)
    return (
        f"<div class=field><div class=field-tools><label for={fid}>{word}</label>"
        f"<span class='counter{' over' if over else ''}' id={fid}-n data-for={kind}>{esc(said)}</span></div>"
        f"<textarea id={fid} class={kind} rows={3 if kind == 'brief' else 4} aria-describedby={fid}-n>{esc(text)}</textarea></div>"
    )


def render(view, doc: dict, texts: dict | None, imp: dict | None, verdicts: dict | None,
           shots: dict[int, float], cfg: dict, sampled: frozenset = frozenset(), draft: dict | None = None,
           wrong_elsewhere: bool = False, stale_draft: bool = False, base: str = "",
           open_seen: tuple[str, list[tuple[str, str]]] | None = None) -> str:  # fmt: skip
    scene = view.borders.scene
    sid = esc(scene, quote=True)
    lo, hi = view.start.value, view.end.value
    clip = snap(lo)  # the preview starts on the frame grid (app.py preview)
    # seq lands unquoted in id= attributes: a non-integer raises ValueError (the doc comes from the runner)
    entries = sorted(({**e, "seq": int(e["seq"])} for e in doc["entries"]), key=lambda e: e["seq"])
    draft = draft or {}
    t_by = {e["id"]: e for e in (texts or {}).get("entries", [])}
    conf = {i: x["confirmed"] for i, x in (imp or {}).get("entries", {}).items()}
    conf.update({i: d["importance"] for i, d in draft.items() if "importance" in d})
    ver = {i: v for i, v in (verdicts or {}).get("entries", {}).items() if v in VERDICTS}
    numbers, notes = line_numbers(entries), flag_notes(doc)
    everyone = wrong_elsewhere or "wrong" in ver.values()

    n, sections, rows, strips, left = len(entries), [], [], [], []
    over_n = imp_n = ver_n = 0
    for k, e in enumerate(entries):
        eid, t, seq = e["id"], e["type"], e["seq"]
        bcap, fcap = pass2rules.caps_of(t, cfg)
        place = place_words(e, numbers)
        cur = {f: draft.get(eid, {}).get(f, t_by.get(eid, e)[f]) for f in ("brief", "full")}
        # what the draft covers: the page keeps these as edits if pass 2 runs again under it
        was = {f: t_by.get(eid, e)[f] for f in ("brief", "full") if f in draft.get(eid, {})}
        if "importance" in draft.get(eid, {}):
            was["imp"] = (imp or {}).get("entries", {}).get(eid, {}).get("confirmed")
        asked = everyone or eid in sampled
        left.append(missing_of(e, cur, conf.get(eid), ver.get(eid), asked, cfg))
        over_n += left[-1] == "over"
        imp_n += t in pass2rules.PROPOSES and not conf.get(eid)
        ver_n += asked and ver.get(eid) != "correct"
        facts = [KIND_WORDS.get(t, t), f"{k + 1} of {n}"]
        if "fits_chars" in e:
            facts.append(f"room for {e['fits_chars']} characters")
        elif isinstance(
            e.get("silence_after"), (int, float)
        ):  # a movie cue (ADR 0115): information, not a limit
            facts.append(f"{e['silence_after']:g} s of silence after")
        span = span_of(e, shots, lo, hi)
        times = f" data-from={span[0] - clip:.3f} data-to={span[1] - clip:.3f}" if span else ""
        said = f"{clock(span[0] - lo)} to {clock(span[1] - lo)}" if span else ""
        thumbs = "".join(
            f"<button type=button class=thumb data-at={max(0.0, shots[x] - clip):.3f} aria-label='Shot {x}'>"
            f"<img loading=lazy src='/media/{sid}/frame?t={shots[x]:.3f}' alt=''></button>"
            for x in e["shots"]
            if x in shots
        )
        hidden = " hidden" if k else ""
        strips.append(
            f"<div class=p2-strip role=group aria-label='Shots of this text'{hidden}>{thumbs}</div>"
        )
        note = "".join(f"<p class=note><b>Check.</b>{esc(w)}</p>" for w in notes.get(eid, []))
        data, imp_row = "", ""
        if t == "silent" and isinstance(e.get("fits_chars"), int):  # pass2.js shows and hides it
            data = f" data-fits={e['fits_chars']}"
            note += (
                f"<p class='note p2-room'{'' if too_long(e, cur['brief']) else ' hidden'}><b>Check.</b>"
                f"{esc(FLAG_WORDS['gap-overflow'])}</p>"
            )
        if t in pass2rules.PROPOSES:
            sug = e.get("importance") if e.get("importance") in pass2rules.IMPORTANCE else ""
            data += f" data-proposes=1 data-suggested='{sug}'"
            imp_row = (
                f"<div class=p2-answer><span class=q id=p2-iq-{seq}>Importance</span>"
                + _seg("importance", f"p2-iq-{seq}", IMPORTANCE_WORDS, conf.get(eid))
                + (f"<span class=dim>Suggested: {sug}</span>" if sug else "")
                + "</div>"
            )
        ask = "" if asked or eid in ver else " hidden"
        ver_row = (f"<div class='p2-answer p2-ver'{ask}><span class=q id=p2-vq-{seq}>As written now</span>"
                   + _seg("verdict", f"p2-vq-{seq}", VERDICT_WORDS, ver.get(eid)) + "</div>")  # fmt: skip
        sections.append(
            f"<section class=p2-text id=p2-t-{seq} aria-labelledby=p2-h-{seq} data-id='{esc(eid, quote=True)}' "
            f"data-bcap={bcap} data-fcap={fcap} data-sampled={int(eid in sampled)} data-was='{esc(json.dumps(was), quote=True)}' data-clock='{said}'{times}{data}"
            f"{hidden}><div class=p2-head><h2 id=p2-h-{seq}>{esc(place)}</h2>"
            f"<span class=dim>{esc(' · '.join(facts))}</span>"
            "<span class=p2-step><button type=button class=p2-prev>&larr; Previous</button>"
            "<button type=button class=p2-next>Next &rarr;</button></span>"
            f"</div>{note}<div class=p2-fields>"
            + _field("brief", "Brief", seq, cur["brief"], bcap)
            + _field("full", "Full", seq, cur["full"], fcap)
            + f"</div><div class=p2-answers>{imp_row}{ver_row}</div></section>"
        )
        where = place + (f" · {clock(span[0] - lo)}" if span else "")
        rows.append(
            f"<li><button type=button class='lrow rowbtn' data-id='{esc(eid, quote=True)}' "
            f"aria-current={'true' if k == 0 else 'false'}><span class=words>{esc(cur['brief'])}</span>"
            f"<span class=place>{esc(where)}</span><span class=st></span></button></li>"
        )
    reviewed = texts is not None
    open_n = sum(bool(m) for m in left)
    begun = reviewed or bool(draft) or bool(ver)
    complete = n and not over_n and not imp_n
    if complete and (not reviewed or draft):
        why = ""
    else:
        why = "Saved; nothing new" if begun else "Nothing to save yet"
    primary = (
        f"<button id=save-review class='btn p' aria-describedby=save-why{' disabled' if why else ''}>Save"
        f"</button><span class=why id=save-why{'' if why else ' hidden'}>{esc(why)}</span>"
    )
    flags = [FLAG_WORDS.get(f.get("flag"), f"Pass 2 flagged {f.get('flag')}.")
             for f in doc.get("flags", []) if isinstance(f, dict)]  # fmt: skip
    made = ("Made by hand in the scene editor." if pass2rules.is_hand(doc)  # ADR 0100
            else f"Model {doc['model']}, prompt {doc['prompt_version']}.")  # fmt: skip
    about = fold(
        "About this draft", "".join(f"<p>{esc(x)}</p>" for x in [made] + (flags or ["No flags."]))
    )
    after = (
        "<section class=p2-after><h2>This scene</h2>"
        f"<ul class=rail-links><li><a href='/scene/{sid}/listen'>Listen to the scene</a></li>"
        f"<li><a href='/scene/{sid}'>Borders</a></li><li><a href='/history/{sid}'>History</a></li></ul>{about}"
        f"{fold('How this page works', HOW)}</section>"
    )
    stage = (
        "<div class='stage p2-stage'>"
        f"<video id=video controls preload=auto src='/media/{sid}/preview?from={clip:.3f}&to={hi:.3f}'></video>"
        "<div class=p2-transport><button type=button id=p2-play>Play this text</button>"
        f"<span id=p2-clock class=num></span></div>{''.join(strips)}</div>"
    )
    listing = (
        "<details class=p2-nav open><summary>All texts</summary><div class=p2-listhead>"
        "<span class=seg role=group aria-label=Show><button type=button data-show=check aria-pressed=false>To check "
        f"<span class=n>{open_n}</span></button><button type=button data-show=all aria-pressed=false>All "
        f"<span class=n>{n}</span></button></span><button type=button class=p2-rest hidden>Use <span class=n>0</span> "
        f"suggested</button></div><ol class=p2-list>{''.join(rows)}</ol></details>"
    )
    lost = (
        "<p class='note stale'><b>Unfinished draft.</b>Pass 2 ran again after you saved it. "
        f"<a href='/history/{sid}'>Find it in History</a></p>"
        if stale_draft
        else ""
    )
    if open_seen:  # ADR 0116: the cast's on-screen answers are open; the scene is not exported until they are in
        ch, items = open_seen
        for reason, people in bible.open_groups(items):
            names = ", ".join(
                f"<a href='{esc(f'/chapter/{ch}/bible#{i}' if i else f'/chapter/{ch}/bible', quote=True)}'>{esc(n)}</a>"
                if reason != bible.UNREADABLE
                else esc(n)
                for i, n in people
            )
            lost += f"<p class='note stale'>{bible.open_sentence(sid, reason, names)}</p>"
    work = (
        f"<div class=p2 data-pass2='{sid}' data-reviewed={int(reviewed)} data-draft={int(bool(draft))} "
        f"data-wrong-elsewhere={int(wrong_elsewhere)} data-base='{esc(base, quote=True)}'>{stage}"
        f"<div class=p2-main>{lost}{''.join(sections) or '<p>No texts in this draft.</p>'}"
        f"<p class=dirty id=p2-dirty aria-live=polite></p></div>{listing}{after}</div>"
    )
    if reviewed and not draft and not open_n:
        status = ("ok", "texts reviewed")
    else:
        status = ("todo", "in progress" if begun else "not reviewed")
    body = frame(
        kicker=f"Scene {scene}",
        title="Pass 2 texts",
        status=status,
        summary=progress_line(n, over_n, imp_n, ver_n),
        primary=primary,
        work=work,
    )
    return _page(f"{scene} pass 2", body, crumb=esc(scene), scripts=("pass2-plan.js", "pass2.js"))
