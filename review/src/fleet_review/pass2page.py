"""The pass 2 page, one text at a time (ADR 0093). The server renders every text once, so no-JS still shows them and
the checks' selectors hold; pass2.js (rules in pass2-plan.js) shows one at a time beside the list. Words, not codes:
the place in words, the type in words, a flag as a note on the text it concerns, the draft's model in a fold."""

import re
from html import escape as esc

from . import pass2rules
from .leftovers import clock
from .pages import _page, count, fold, frame, kbd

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
    "gap-overflow": "The brief may run into the next voice.",
    "over-cap": "A text is longer than its cap: shorten it before export.",  # ADR 0096; the counter shows which
    "no-importance": "Pass 2 proposed no importance for some texts: set it before export.",  # ADR 0105
}
IMPORTANCE_WORDS = (("essential", "Essential", "E"), ("detail", "Detail", "D"))
VERDICT_WORDS = (("correct", "Correct", "1"), ("wrong", "Wrong", "2"), ("unsure", "Unsure", "3"))
VERDICTS = tuple(v for v, _, _ in VERDICT_WORDS)
HOW = (
    "<p>Read each text against its frames, fix the wording, answer importance where it is asked and give a verdict, "
    "then Save review. The server checks the texts with pass 2's own rules.</p>"
    "<p>A verdict moves you to the next text without one. Keys: J and K, 1 2 3, E and D, U for Undo; Esc leaves a "
    "field.</p><p>Sampled texts decide whether the chapter needs a full review.</p>"
)
KEYS = (
    f"<div class=p2-keys><p>{kbd('J')} {kbd('K')} next, previous</p>"
    f"<p>{kbd('1')} {kbd('2')} {kbd('3')} correct, wrong, unsure</p>"
    f"<p>{kbd('E')} {kbd('D')} essential, detail</p><p>{kbd('U')} undo</p></div>"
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
            if e["type"] in ("box", "choice") and f["flag"] != "silent-unsure":
                # `line demo:12: ...` (a trailing colon) matches; demo:1 is not demo:12
                pat = rf"\bline {re.escape(_line_key(e))}(?!\w)(?!:\w)"
            elif e["type"] == "silent" and f["flag"] == "silent-unsure":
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


def progress_line(entries: list[dict], ver: dict) -> str:
    """pass2-plan.js progressLine, for the first paint."""
    if not entries:
        return "No texts in this draft."
    j = sum(1 for e in entries if ver.get(e["id"]))
    return (
        "Every text has a verdict."
        if j == len(entries)
        else f"{j} of {len(entries)} have a verdict."
    )


def initial_why(entries, cur_of, conf: dict, cfg: dict, reviewed: bool, numbers: dict) -> str:
    """Save review's reason on load; pass2-plan.js primaryState is the same rule, live."""
    for e in entries:
        bcap, fcap = pass2rules.caps_of(e["type"], cfg)
        for k, cap, word in (("brief", bcap, "brief"), ("full", fcap, "full text")):
            over = len(cur_of(e)[k]) - cap
            if over > 0:
                return f"{place_words(e, numbers)}: the {word} is {over} over"
    missing = sum(1 for e in entries if e["type"] in pass2rules.PROPOSES and e["id"] not in conf)
    if missing:
        return count(missing, "text needs", "texts need") + " an importance"
    return "Saved; nothing new" if reviewed else ""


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
        f"<textarea id={fid} class={kind} rows=4 aria-describedby={fid}-n>{esc(text)}</textarea></div>"
    )


def render(view, doc: dict, texts: dict | None, imp: dict | None, verdicts: dict | None,
           shots: dict[int, float], cfg: dict, sampled: frozenset = frozenset()) -> str:  # fmt: skip
    scene = view.borders.scene
    sid = esc(scene, quote=True)
    # seq lands unquoted in id= attributes: a non-integer raises ValueError (the doc comes from the runner)
    entries = sorted(({**e, "seq": int(e["seq"])} for e in doc["entries"]), key=lambda e: e["seq"])
    t_by = {e["id"]: e for e in (texts or {}).get("entries", [])}
    conf = {i: x["confirmed"] for i, x in (imp or {}).get("entries", {}).items()}
    ver = {i: v for i, v in (verdicts or {}).get("entries", {}).items() if v in VERDICTS}
    numbers, notes = line_numbers(entries), flag_notes(doc)

    def cur_of(e: dict) -> dict:
        return t_by.get(e["id"], e)

    n, sections, rows = len(entries), [], []
    for k, e in enumerate(entries):
        eid, t, seq = e["id"], e["type"], e["seq"]
        bcap, fcap = pass2rules.caps_of(t, cfg)
        cur, place = cur_of(e), place_words(e, numbers)
        facts = [KIND_WORDS.get(t, t)] + (["in the sample"] if eid in sampled else [])
        if "fits_chars" in e:
            facts.append(f"room for {e['fits_chars']} characters")
        frames = "".join(f"<img src='/media/{sid}/frame?t={shots[s]:.3f}' alt='Shot {s}'>"
                         for s in e["shots"] if s in shots)  # fmt: skip
        note = "".join(f"<p class=note><b>Check.</b>{esc(w)}</p>" for w in notes.get(eid, []))
        data, imp_row = "", ""
        if t in pass2rules.PROPOSES:
            sug = e.get("importance") if e.get("importance") in pass2rules.IMPORTANCE else ""
            data = f" data-proposes=1 data-suggested='{sug}'"
            imp_row = (
                f"<div class=p2-answer><span class=q id=p2-iq-{seq}>Importance</span>"
                + _seg("importance", f"p2-iq-{seq}", IMPORTANCE_WORDS, conf.get(eid))
                + (f"<span class=dim>Suggested: {sug}</span>" if sug else "")
                + "<button type=button class='btn p2-rest' hidden>Use suggested for the rest "
                "(<span class=n>0</span>)</button></div>"
            )
        ver_row = (f"<div class=p2-answer><span class=q id=p2-vq-{seq}>Verdict</span>"
                   + _seg("verdict", f"p2-vq-{seq}", VERDICT_WORDS, ver.get(eid)) + "</div>")  # fmt: skip
        sections.append(
            f"<section class=p2-text id=p2-t-{seq} aria-labelledby=p2-h-{seq} data-id='{esc(eid, quote=True)}' "
            f"data-place='{esc(place, quote=True)}' data-bcap={bcap} data-fcap={fcap}{data}>"
            f"<div class=p2-head><h2 id=p2-h-{seq}>{esc(place)}</h2><span class=dim>{esc(' · '.join(facts))}</span>"
            "<span class=p2-step><button type=button class=p2-prev>&larr; Previous</button>"
            f"<span class=p2-pos>{k + 1} of {n}</span><button type=button class=p2-next>Next &rarr;</button></span>"
            f"</div><div class=p2-pane><div class=p2-frames>{frames}</div>{note}<div class=p2-fields>"
            + _field("brief", "Brief", seq, cur["brief"], bcap)
            + _field("full", "Full", seq, cur["full"], fcap)
            + f"</div><div class=p2-answers>{imp_row}{ver_row}</div></div></section>"
        )
        over = len(cur["brief"]) > bcap or len(cur["full"]) > fcap
        st = ("<span class='st ok'>✓ judged</span>" if eid in ver
              else "<span class='st pill bad'>too long</span>" if over else "<span class=st>to check</span>")  # fmt: skip
        rows.append(
            f"<li><button type=button class='lrow rowbtn' data-id='{esc(eid, quote=True)}' "
            f"aria-current={'true' if k == 0 else 'false'}><span class=place>{esc(place)}</span>{st}</button></li>"
        )
    reviewed = texts is not None
    why = initial_why(entries, cur_of, conf, cfg, reviewed, numbers)
    primary = (
        f"<button id=save-review class='btn p' aria-describedby=save-why{' disabled' if why else ''}>Save review"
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
        f"<li><a href='/scene/{sid}'>Borders</a></li><li><a href='/history/{sid}'>History</a></li></ul>{about}</section>"
    )
    work = (
        f"<div class=p2 data-pass2='{sid}' data-reviewed={int(reviewed)}>"
        f"<nav class=p2-nav aria-label=Texts><ol class=p2-list>{''.join(rows)}</ol>{KEYS}</nav>"
        f"<div class=p2-main>{''.join(sections) or '<p>No texts in this draft.</p>'}"
        f"<p class=dirty id=p2-dirty aria-live=polite></p>{after}</div></div>"
    )
    body = frame(
        kicker=f"Scene {scene}",
        title="Pass 2 texts",
        status=("ok", "texts reviewed") if reviewed else ("todo", "not reviewed"),
        summary=progress_line(entries, ver),
        primary=primary,
        work=work,
        how=HOW,
    )
    return _page(f"{scene} pass 2", body, crumb=esc(scene), scripts=("pass2-plan.js", "pass2.js"))
