"""Server-rendered HTML (spec section 3). Every value from a file or the database goes through esc()."""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from html import escape as esc
from importlib import resources
from urllib.parse import quote

from . import pass2rules
from .leftovers import Leftover, clock, secs
from .media import snap
from .state import PLACED, STAGES, CardState, Progress, QueueItem, SceneView
from .store import UNDOES, Correction

_STATIC = resources.files("fleet_review").joinpath("static")
TYPES = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}


@cache
def assets() -> dict[str, str]:
    """The files /static/ may serve, by path, with their media types: nothing else is reachable."""
    names = ["review.js", "chapter.js", "review.css", "pass2join.js", "listen-plan.js", "listen.js"]
    names += ["listen-strip.js", "listen-panel.js", "bible-plan.js", "bible.js", "pass2.js"]
    names += ["names-plan.js", "names.js"]
    names += ["run-plan.js", "run-panel.js", "toast-plan.js", "styleguide.js", "queue.js"]
    names += ["leftover.js", "borders-plan.js", "chapter-plan.js", "pass2-plan.js"]
    names += ["listen-review.js", "history.js", "editor-plan.js", "editor.js"]
    names += ["pipeline-plan.js", "pipeline.js"]
    names += [
        "fonts/" + f.name for f in _STATIC.joinpath("fonts").iterdir() if f.name.endswith(".woff2")
    ]
    return {n: TYPES[n[n.rindex(".") :]] for n in names}


@cache
def asset(name: str) -> bytes:
    return _STATIC.joinpath(*name.split("/")).read_bytes()


def asset_url(name: str) -> str:
    """The URL carries the content hash, so a changed file is never served from cache."""
    return f"/static/{name}?v=" + hashlib.sha256(asset(name)).hexdigest()[:12]


WINDOW = 30.0
WIDE = 50.0
TIMES = ("day", "night", "dusk-dawn", "indoors", "unclear")


def _page(
    title: str, body: str, crumb: str = "", scripts: tuple[str, ...] = (), nav: str | None = None
) -> str:
    nav_html = (
        nav
        if nav is not None
        else "<a href='/'>Queue</a><a class=next href='/next'>Next &rarr;</a>"
    )
    extra = "".join(f"<script src='{asset_url(s)}'></script>" for s in scripts)
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{esc(title)} · fleet-review</title>"
        f"<link rel=stylesheet href='{asset_url('review.css')}'></head><body>"
        "<header class=bar><a class=brand href='/'>fleet-review</a>"
        f"<span class=crumb>{crumb}</span>"
        f"<nav>{nav_html}</nav></header>"
        f"<main>{body}</main><div id=toast class=toast role=status aria-live=polite></div>"
        f"<script src='{asset_url('toast-plan.js')}'></script>"
        f"<script src='{asset_url('borders-plan.js')}'></script>"
        f"<script src='{asset_url('review.js')}'></script>{extra}</body></html>"
    )


PILLS = {"todo", "ok", "bad", "stale", "plain"}


def pill(kind: str, text: str) -> str:
    """A status pill (ADR 0083, ADR 0091): one to three words the user acts on. todo = still yours to do (--ink-soft),
    ok = done, confirmed, saved or in effect, bad = a problem (red), stale = made against something that changed.
    plain (muted) is drift: a fact belongs in the meta text, and pages drop it as they migrate."""
    return f"<span class='pill {kind if kind in PILLS else 'plain'}'>{esc(text)}</span>"


def _kind_attr(item: tuple[str, ...]) -> str:
    """A To do item's kind as a quoted attribute (final re-review N4: esc leaves spaces, so never unquoted)."""
    return f" data-kind='{esc(item[3])}'" if len(item) > 3 else ""


def todo_list(items: Sequence[tuple[str, ...]]) -> str:
    """The rail's To do: what is left on this page, each a link to where it is. An item is (href, text, mark) or
    (href, text, mark, kind); the kind lets the page's script put its own rows in order (bible.js)."""
    if not items:
        return "<p class='todo-none'>Nothing left to do.</p>"
    rows = "".join(
        f"<li{_kind_attr(i)}><a href='{esc(i[0])}'><span>{esc(i[1])}</span>"
        f"<span class=n>{esc(i[2])}</span></a></li>"
        for i in items
    )
    return f"<ul class=todo>{rows}</ul>"


def rail_section(title: str, html: str) -> str:
    return f"<section><h2>{esc(title)}</h2>{html}</section>"


def fold(summary: str, html: str) -> str:
    return f"<details><summary>{esc(summary)}</summary>{html}</details>"


def count(n: int, one: str, many: str | None = None) -> str:
    """'1 save', '2 saves' (many defaults to one + 's')."""
    return f"{n} {one if n == 1 else many or one + 's'}"


def kbd(key: str) -> str:
    return f"<kbd>{esc(key)}</kbd>"


def frame(
    *,
    kicker: str,
    title: str,
    status: tuple[str, str] | None,
    summary: str,
    primary: str = "",
    primary_why: str = "",
    why_id: str = "",
    work: str,
    rail: str = "",
    how: str = "",
    muted_summary: bool = False,
    fact: str = "",
    notes: str = "",
    summary_link: str = "",
) -> str:
    """`summary_link`: HTML after the muted summary (ADR 0153's count). `notes`: HTML between the header and the fold (ADR 0151's lost lines).
    The shared page layout (ADR 0083): a header (kicker, title, status pill and summary, the page's one primary
    action and why), then the work area and the rail. kicker/title/summary/primary_why are plain text (escaped);
    primary/work/rail are HTML built by the caller. why_id gives the why an id, for the primary's aria-describedby.
    how is the page's optional "How this works" fold, HTML built by the caller. muted_summary renders the summary
    as one muted count, and nothing at all when it is empty (the chapter page). status None: no pill, and an
    empty summary then draws no span (with a status, an empty summary still draws an empty span, as before);
    fact: a muted fact in the status line (the listening room's "No pass 2 draft")."""
    ident = f" id={why_id}" if why_id else ""
    if muted_summary:
        said = " · ".join(x for x in (esc(summary), summary_link) if x)
        count_html = f"<span class=dim>{said}</span>" if said else ""
    elif status is None and not summary:
        count_html = ""
    else:
        count_html = f"<span>{esc(summary)}</span>"
    why = f"<span class=why{ident}>{esc(primary_why)}</span>" if primary_why else ""
    stat = (pill(*status) if status else "") + count_html
    stat += f"<span class=dim>{esc(fact)}</span>" if fact else ""
    head = (
        "<div class=phead><div>"
        f"<p class=kick>{esc(kicker)}</p><h1>{esc(title)}</h1>"
        f"<div class=pstat>{stat}</div></div>"
        f"<div class=primary>{primary}{why}</div></div>"
    )
    cols = "cols" if rail else "cols no-rail"
    side = f"<aside class=rail aria-label='To do and help'>{rail}</aside>" if rail else ""
    # how: primary-width help under the header, before the columns (ADR 0093)
    fold_how = (
        f"<details class=how><summary>How this page works</summary>{how}</details>" if how else ""
    )
    return f"{head}{notes}{fold_how}<div class='{cols}'><div class=work>{work}</div>{side}</div>"


_PILL_OF = {"new": "todo", "done": "ok", "conflict": "bad", "stale": "stale"}


def status_of(v: SceneView) -> tuple[str, str]:
    """A scene's review status as (badge class, text)."""
    if v.conflict:
        return "conflict", "conflict"
    if v.stale:
        return "stale", "stale"
    if v.reviewed:
        return "done", "confirmed"
    return "new", "not reviewed"


def _agreement_table(agreement: dict) -> str:
    if not agreement:
        return ""

    def pct(x: float | None) -> str:
        return "n/a" if x is None else f"{x:.2f}"

    rows = "".join(
        f"<tr><td>{esc(model)}</td><td>{esc(prompt)}</td><td class=num>{a.n}</td>"
        f"<td class=num>{pct(a.recall)}</td><td class=num>{pct(a.kappa)}</td>"
        f"<td>{'trusted' if a.trusted else 'not yet'}</td></tr>"
        for (model, prompt), a in sorted(agreement.items())
    )
    return (
        "<table class=agreement><thead><tr><th>Model</th>"
        "<th>Prompt version</th><th>Confirmed entries</th><th>Essential recall</th><th>Kappa</th>"
        f"<th>Trusted</th></tr></thead><tbody>{rows}</tbody></table>"
    )


@dataclass(frozen=True)
class Neighbour:
    side: str  # before | after
    scene: str
    kind: str  # the borders kind: evt | movie | leftover
    seconds: float  # its shown span
    line: (
        tuple[str, int] | None
    )  # (event, order) of its nearest placed line, for the quote queue.js fetches


@dataclass(frozen=True)
class Decision:
    """The leftover decision block (ADR 0090), shared by the queue card and the leftover page."""

    leftover: Leftover
    before: Neighbour | None
    after: Neighbour | None
    spoken: str  # "No spoken lines", "1 spoken line, from d1-s007's event", "Spoken lines not known", ...
    has_table: bool  # a script table to quote from (--table)


@dataclass(frozen=True)
class QueuePage:
    items: list[QueueItem]  # the whole sorted queue, file problems (stage 0) included
    chapters: list[str]
    chapter: str | None  # the current card's chapter, or the last worked on when all is clear
    progress: Progress | None
    card_span: tuple[float, float] | None  # the current card's span; None for a chapter item
    scenes_spans: list[tuple[float, float]]  # the chapter's scene spans, for the position bar
    extent: tuple[float, float] | None
    decision: Decision | None  # set when the first deck item is a leftover
    run_label: str | None  # "pass 1" for a Describe card
    agreement: dict
    names_todo: int | None  # the names page's undecided count; None when it cannot be computed
    view_all: bool
    new_chapter: str | None = None  # the next chapter's id; None when this app runs no jobs


WHY_ORDER = (
    "Two saves that disagree come first: one has to win.",
    "Borders before leftovers: a moved border makes or removes time in no scene.",
    "Leftovers before describing: pass 1 describes what the borders hold.",
)
CHOICES = (
    ("before", "Add to the scene before"),
    ("after", "Add to the scene after"),
    ("scene", "Make it a scene"),
    ("skip", "Nothing to describe here"),
)
CHECK_LINKS = {
    "card": "Open the scene card",
    "names": "Open names",
    "bible": "Open the story bible",
    "pass2": "Open pass 2",
}
CHAPTER_ITEMS = {
    "bible": "story bible",
    "names": "names",
}  # a chapter's item, not a scene's: no position bar


def _pct(t: float, ext: tuple[float, float]) -> str:
    return f"{100 * (t - ext[0]) / (ext[1] - ext[0]):.3f}%"


def position_bar(
    span: tuple[float, float],
    scenes_spans: Sequence[tuple[float, float]],
    ext: tuple[float, float],
    leftover: bool,
) -> str:
    """The chapter-position bar (ADR 0092): a divider at each scene border, the card's span filled, and under it the
    span as clock times against the chapter's length."""
    if ext[1] <= ext[0]:
        return ""
    said = f"{clock(span[0])} to {clock(span[1])} of {clock(ext[1])}"
    cuts = sorted({a for a, _ in scenes_spans if ext[0] < a < ext[1]})
    marks = "".join(f"<span style='left:{_pct(a, ext)}'></span>" for a in cuts)
    width = f"{100 * (span[1] - span[0]) / (ext[1] - ext[0]):.3f}%"
    cls = " class=leftover" if leftover else ""
    return (
        f"<div class=posbar role=img aria-label='{esc(said)}'>{marks}"
        f"<b{cls} style='left:{_pct(span[0], ext)};width:{width}'></b></div>"
        f"<p class=posbar-time>{esc(said)}</p>"
    )


def _neighbour_line(n: Neighbour, label: str, has_table: bool) -> str:
    quote = (
        f"<q data-event='{esc(n.line[0])}' data-order='{n.line[1]}' hidden></q>"
        if has_table and n.line is not None
        else ""
    )
    return (
        f"<p class=nb>{label}: <a href='/scene/{esc(n.scene)}'>{esc(n.scene)}</a> &middot; "
        f"{esc(KIND_WORDS.get(n.kind, n.kind))} &middot; {secs(n.seconds)} s{quote}</p>"
    )


def leftover_block(d: Decision, player: bool = True) -> str:
    """The leftover's decision block: the player over the leftover and 2 s each side, one line per neighbour scene
    (queue.js and leftover.js fill the quote one line per request), and the spoken lines. No other text (ADR 0090).
    The leftover page has no player here: its stage is the player."""
    lo = d.leftover
    ch, addr = esc(lo.chapter), esc(lo.address)
    sides = "".join(
        _neighbour_line(n, label, d.has_table)
        for n, label in ((d.before, "Before"), (d.after, "After"))
        if n is not None
    )
    video = (
        f"<div class='stage lplayer'><video controls preload=metadata "
        f"src='/media/leftover/{ch}/{addr}/preview'></video></div>"
        if player
        else ""
    )
    return (
        f"<div class=decision data-chapter='{ch}' data-address='{addr}'>"
        f"{video}{sides}<p class=spoken>{esc(d.spoken)}</p></div>"
    )


def leftover_choices(lo: Leftover) -> str:
    """The four equal choices, none primary (ADR 0090); an Add is missing where the leftover has no scene that side."""
    absent = {"before": lo.before is None, "after": lo.after is None}
    return "".join(
        f"<button type=button class=btn data-choice={k}>{esc(label)}</button>"
        for k, label in CHOICES
        if not absent.get(k, False)
    )


def _leftover_title(lo: Leftover) -> str:
    n = secs(lo.seconds)
    if lo.before:
        said = f"{n} s after {lo.before}"
    elif lo.after:
        said = f"{n} s before {lo.after}"
    else:
        said = f"{n} s in no scene"
    return f"<a href='{esc(lo.url)}'>{esc(said)}</a>"


def _acts(inner: str) -> str:
    return f"<div class=acts>{inner}<button type=button class=linkish data-skip>Skip for now</button></div>"


def leftover_acts(lo: Leftover) -> str:
    """The leftover's choices and Skip for now, as the queue card and the chapter panel show them (ADR 0090, 0092)."""
    return _acts(leftover_choices(lo))


def _card_actions(i: QueueItem, q: QueuePage) -> str:
    if i.stage in (1, 2):
        return f"<a class='btn p' href='/scene/{esc(i.scene)}#borders'>Check this scene &rarr;</a>"
    if i.panel.startswith("run-"):
        label = q.run_label or i.panel.removeprefix("run-")
        return (
            f"<button type=button class='btn p' data-run='{esc(i.scene)}' "
            f"data-type='{esc(i.panel.removeprefix('run-'))}' data-label='{esc(label)}'>"
            f"Run {esc(label)}</button>"
        )
    href = i.url or f"/scene/{i.scene}#{i.panel}"
    text = CHECK_LINKS.get(i.panel, "Open it")
    edit_url = f"/scene/{i.scene}/edit"
    if (
        i.editable and href == edit_url
    ):  # a failed scene: nothing to open but the editor, so it is the one primary
        return f"<a class='btn p' href='{esc(edit_url)}'>Edit by hand &rarr;</a>"
    edit = f"<a class=btn href='{esc(edit_url)}'>Edit by hand</a>" if i.editable else ""
    return f"<a class='btn p' href='{esc(href)}'>{esc(text)} &rarr;</a>{edit}"


def _queue_card(i: QueueItem, q: QueuePage) -> str:
    if i.panel == "leftover" and q.decision is not None:
        title = _leftover_title(q.decision.leftover)
    elif i.panel in CHAPTER_ITEMS and q.chapter:
        title = esc(f"Chapter {q.chapter} {CHAPTER_ITEMS[i.panel]}")
    else:
        title = esc(i.scene)
    needs = pill("bad", "needs you") if i.stage == 1 else ""
    bar = (
        position_bar(q.card_span, q.scenes_spans, q.extent, i.panel == "leftover")
        if q.card_span is not None and q.extent is not None and i.panel not in CHAPTER_ITEMS
        else ""
    )
    block = leftover_block(q.decision) if i.panel == "leftover" and q.decision else ""
    why = "".join(f"<li>{esc(x)}</li>" for x in WHY_ORDER)
    acts = (
        leftover_acts(q.decision.leftover)
        if i.panel == "leftover" and q.decision is not None
        else _acts(_card_actions(i, q))
    )
    return (
        f"<article class='qcard card-rule needs' data-key='{esc(json.dumps(list(i.key)))}' "
        f"data-stage={i.stage}><p class=sect>{esc(STAGES[i.stage])}</p><h2>{title}</h2>{needs}"
        f"<p class=reason>{esc(i.reason)}</p>{bar}{block}{acts}"
        f"{fold('Why this order?', f'<ol>{why}</ol>')}</article>"
    )


def _stage_line(q: QueuePage, stage: int | None) -> str:
    """One line of meta text: the current card's stage and done of total in its chapter (ruling R1). It carries the
    open counts per stage for queue.js's stage-change line; with nothing open it is empty."""
    if q.progress is None or q.chapter is None:
        return ""
    p = q.progress
    open_ = esc(json.dumps({str(s): p.stage_open.get(s, 0) for s in STAGES}))
    text = ""
    if stage is not None:
        done = p.stage_done.get(stage, 0)
        text = (
            f"<b>{esc(STAGES[stage])}</b> <span class=n>{done} of "
            f"{done + p.stage_open.get(stage, 0)}</span>"
        )
    hide = "" if text else " hidden"  # all clear: only the counts, for the stage-change line
    return f"<p class=stages data-chapter='{esc(q.chapter)}' data-open='{open_}'{hide}>{text}</p>"


def progress_html(done: int, total: int, said: str) -> str:
    """The progress line and bar (the queue's and the bible page's): said is the line and the bar's label."""
    if total == 0:
        return ""
    return (
        f"<div class=progress><p class=progress-line>{esc(said)}</p><div class=progress-bar "
        f"role=progressbar aria-valuenow={done} aria-valuemax={total} aria-label='{esc(said)}'>"
        f"<i style='width:{100 * done / total:.3f}%'></i></div></div>"
    )


def _progress(q: QueuePage) -> str:
    if q.progress is None or q.chapter is None:
        return ""
    p = q.progress
    return progress_html(p.done, p.total, f"{p.done} of {p.total} done in {q.chapter}")


def _list_view(deck: list[QueueItem], agreement: dict) -> str:
    out = ""
    for stage, name in STAGES.items():
        rows = "".join(
            f"<li><a href='{esc(i.url or f'/scene/{i.scene}#{i.panel}')}'><b>{esc(i.scene)}</b> "
            f"<span>{esc(i.reason)}</span></a>"
            + (" " + pill("bad", "needs you") if i.stage == 1 else "")
            + (" <span class=dim>skipped</span>" if i.skipped else "")
            + "</li>"
            for i in deck
            if i.stage == stage
        )
        if rows:
            out += f"<h2 class=sect>{esc(name)}</h2><ol class=qlist>{rows}</ol>"
    if not deck:
        out += "<p class=empty>Nothing is waiting.</p>"
    agree = _agreement_table(agreement)
    if agree:  # reference data, not a next action (UI review I-2; ADR 0092)
        out += f"<h2>Model agreement</h2>{agree}"
    return out


def queue_page(q: QueuePage) -> str:
    """The review queue (ADR 0092): one work card for the first deck item, in stage order, or the list view
    (`/?view=all`). File problems (stage 0) are notes above it, never a card. The header has no primary: the card
    holds the page's one (a leftover card none)."""
    deck = [i for i in q.items if i.stage > 0]
    notes = "".join(
        f"<p class='note conflict'><a href='{esc(i.url or f'/scene/{i.scene}')}'>{esc(i.reason)}</a></p>"
        for i in q.items
        if i.stage == 0
    )
    if q.view_all:
        work = notes + _list_view(deck, q.agreement)
    else:
        first = deck[0] if deck else None
        top = _progress(q) + _stage_line(q, first.stage if first else None)
        top += "<p id=moment class=moment role=status></p>"
        if first is not None:
            body = _queue_card(first, q)
        else:
            more = (
                f"<p><a href='/chapter/{esc(q.chapter)}'>Open chapter {esc(q.chapter)} &rarr;</a></p>"
                if q.chapter
                else ""
            )
            body = (
                "<section class=empty><p>Nothing is waiting ✓</p><p>"
                + esc(
                    "Every scene's borders are confirmed, no time sits outside a scene, and every job has run."
                )
                + f"</p>{more}</section>"
            )
        work = notes + top + body
    chapters = rail_section(
        "Chapters",
        "<ul class=rail-links>"
        + "".join(f"<li><a href='/chapter/{esc(c)}'>{esc(c)}</a></li>" for c in q.chapters)
        + (f"<li><a href='/chapter/{esc(q.new_chapter)}/pipeline'>New chapter</a></li>" if q.new_chapter else "")
        + "</ul>",
    ) if q.chapters or q.new_chapter else ""  # fmt: skip
    # the game-wide names page, always one click from home: its queue item exists only while names need work
    names_label = f"Names &middot; {q.names_todo} to decide" if q.names_todo else "Names"
    lists = rail_section(
        "Lists",
        f"<ul class=rail-links><li><a href='/?view=all'>All items ({len(deck)})</a></li>"
        f"<li><a href='/names'>{names_label}</a></li></ul>",
    )
    keys = (
        rail_section("Keys", f"<p>{kbd('s')} skip for now<br>{kbd('u')} undo</p>")
        if deck and not q.view_all
        else ""
    )
    status = ("todo", f"{len(deck)} waiting") if deck else ("ok", "All caught up")
    return _page(
        "All items" if q.view_all else "Review queue",
        frame(
            kicker=f"Chapter {q.chapter}" if q.chapter else "Review queue",
            title="All items" if q.view_all else "Review queue",
            status=status,
            summary="",
            work=work,
            rail=chapters + lists + keys,
        ),
        scripts=("queue.js",),
    )


def window(view: SceneView, widen: bool) -> tuple[float, float]:
    """Anchored on the machine borders, so a saved border visibly sits away from where it started
    (and the cached preview is reused); grows only to keep a border moved outward on the slider."""
    pad = WIDE if widen else WINDOW
    s = view.borders
    lo = min(s.start, view.start.value)
    hi = max(s.end, view.end.value)
    return max(0.0, lo - pad), hi + pad


def leftover_window(lo) -> tuple[float, float]:
    """The preview window of a leftover: 2 s of context each side; the start is on the keyframe grid."""
    return snap(max(0.0, lo.start - 2.0)), lo.end + 2.0


KIND_WORDS = {"evt": "in-engine scene", "movie": "movie", "leftover": "leftover"}


def _border_row(name: str, label: str, goto: str) -> str:
    return (
        f"<div class=border-row id=row-{name}><span class=border-name>{label}</span>"
        f"<output id={name}-label for={name} class=num></output>"
        f"<span class=state><span id={name}-moved class=moved hidden></span>"
        f"<span id={name}-bad class=field-error hidden></span></span>"
        f"<span class=tools><button data-goto={name}>{goto} {name}</button>"
        f"<button data-set={name}>Set {name} here</button></span></div>"
    )


def _stage(src: str, lo: float, hi: float, *, leftover: bool, confidence: str = "") -> str:
    """The border editor's stage (review.js borders()): the preview, the readout, the track with its sliders, the
    legend and a row per border. `src` is already escaped. A leftover's stage has no machine borders (ghosts) and no
    game events; its range is the leftover (ADR 0090)."""
    ghosts = (
        ""
        if leftover
        else "<div class='ghost' id=ghost-start></div><div class='ghost' id=ghost-end></div>"
    )
    legend = (
        "<span class=k-scene>leftover</span><span class=k-cut>cut</span>"
        if leftover
        else "<span class=k-scene>scene</span><span class=k-cut>cut</span>"
        "<span class=k-evt>game event</span><span class=k-ghost>machine border</span>"
    )
    goto = "Go to leftover" if leftover else "Go to saved"
    return (
        "<div class=stage>"
        f"<video id=video controls preload=auto src='{src}'></video>"
        "<div class=readout><span>Playhead <b id=playhead class=num></b></span>"
        f"<span class=dim>window {clock(lo)} &ndash; {clock(hi)}</span></div>"
        "<div id=timeline class=timeline>"
        f"<div id=range class=range></div><div id=ticks class=ticks></div>{ghosts}"
        "<div id=head class=head></div>"
        "<input type=range id=start aria-label='Start border'>"
        "<input type=range id=end aria-label='End border'></div>"
        f"<div class=legend>{legend}<span class=k-head>playhead</span></div>"
        f"{_border_row('start', 'Start', goto)}{_border_row('end', 'End', goto)}"
        "<details class=frames><summary>Exact frames</summary><dl>"
        "<dt>Playhead</dt><dd id=f-head class=num></dd><dt>Start</dt><dd id=f-start class=num></dd>"
        "<dt>End</dt><dd id=f-end class=num></dd>"
        + (f"<dt>Machine confidence</dt><dd>{esc(confidence)}</dd>" if confidence else "")
        + "</dl></details></div>"
    )


def _border_keys() -> str:
    return (
        f"<p>{kbd(',')} {kbd('.')} step a frame<br>{kbd('S')} set the start at the playhead<br>"
        f"{kbd('E')} set the end<br>{kbd('Space')} play or pause</p>"
        "<label class=check><input type=checkbox id=snap checked> Snap to cuts and events</label>"
    )


_ORIGIN_WORD = {"machine": "machine", "proposed": "proposed", "corrected": "yours"}
_ORIGIN_TITLE = {
    "machine": "Machine borders",
    "proposed": "Proposed borders",
    "corrected": "Your borders",
}


def border_summary(start: str, end: str) -> str:
    """Whose borders these are, in words (ADR 0093): one phrase when both agree."""
    if start == end:
        return _ORIGIN_TITLE.get(start, f"{start} borders")
    w = lambda o: _ORIGIN_WORD.get(o, o)
    return f"Start {w(start)}, end {w(end)}"


def scene_page(
    view: SceneView,
    card: CardState | None,
    widen: bool,
    at: float | None = None,
    runs: str = "",
    lines: list[dict] | None = None,
) -> str:
    """The borders page; `runs` is run_section's HTML for a confirmed scene (ADR 0069), under the border editor.
    A dropped scene (ADR 0150) is "not described": nothing to save, Bring back only. `lines` are the chapter's
    strong lines (ADR 0151, lostlines.strong_lines; None: unreadable); review.js warns while a border moves."""
    s = view.borders
    lo, hi = window(view, widen)
    # The preview is cut from a proxy on a 0.5 s keyframe grid, so its t=0 is the window start snapped
    # down. Every number the page derives from `lo` (frame math, slider range) uses that value.
    lo = snap(lo)
    ticks = [{"t": t, "kind": "cut"} for t in s.cuts] + [
        {"t": e["t"], "kind": e.get("code", "evt")} for e in s.events if "t" in e
    ]
    notes = []
    if view.conflict:
        notes.append(f"<p class='note conflict'><b>Conflict</b> {esc(view.conflict)}</p>")
    if view.stale:
        notes.append(
            "<p class='note stale'><b>Stale</b> the machine borders changed since your last "
            "correction.</p>"
        )
    badge, status = status_of(view)

    stage = _stage(
        f"/media/{esc(s.scene)}/preview?from={lo:.3f}&to={hi:.3f}",
        lo,
        hi,
        leftover=False,
        confidence=str(s.confidence),
    )
    keys = _border_keys()
    # one vertical list; History has no count (ADR 0093)
    scene_links = (
        "<ul class=rail-links>"
        f"<li><a id=listen-btn href='/scene/{esc(s.scene)}/listen'>Listen to it</a></li>"
        f"<li><a href='/history/{esc(s.scene)}'>History</a></li>"
        f"<li><a href='/scene/{esc(s.scene)}?widen=1'>Widen to &plusmn;{WIDE:.0f} s</a></li>"
        "<li><a href='/next'>Skip</a></li></ul>"
        "<span id=listen-hint class=note role=status hidden>F and A work in the listening room: "
        f"<a href='/scene/{esc(s.scene)}/listen'>open it</a></span>"
    )
    how = (
        "<p>Move a border with its slider, a Set button or the S and E keys, then save. "
        "If the machine's borders already fit, confirm them.</p>"
        "<p>Snap pulls a border to the nearest cut or game event.</p>"
    )
    rail = rail_section("Keys", keys) + rail_section("This scene", scene_links)
    primary = (
        "<button id=drop class=btn>Don&#x27;t describe</button>"
        "<button id=confirm class='btn p'>Looks right</button>"
        "<button id=save class=btn disabled aria-describedby=save-why>Save borders</button>"
        "<span id=save-why class=reason>No border moved</span>"  # rule 3; review.js keeps it in step
        "<span id=dirty class=dirty hidden>Not saved</span>"
    )
    state = (_PILL_OF.get(badge, "plain"), status)
    summary = border_summary(view.start.origin, view.end.origin)
    if s.dropped:
        notes, state, summary = [], ("plain", "not described"), ""
        primary = (
            "<button id=bring class='btn p'>Bring back</button>"
            "<span id=save-why class=reason>Bring it back to move its borders.</span>"  # rule 3
        )
    # its own lines wherever they are, and others' only where a border on this page could reach
    near = [
        [x["scene"], x["t"], x["end"], x["key"]]
        for x in (lines or [])
        if x["scene"] == s.scene or (x["end"] > lo and x["t"] < hi)
    ]
    lost = ""
    if not s.dropped:
        lost = "<div id=lost aria-live=polite></div>"
        if lines is None:
            lost += "<p class='note conflict'>lines.json cannot be read: lost lines are not checked.</p>"
    # ?at= (the chapter view's "Open scene at this moment"): clamped into the preview's window
    at_attr = f"data-at='{min(hi, max(lo, at)):.3f}' " if at is not None else ""
    borders = (
        f"<section id=borders data-scene='{esc(s.scene)}' data-start='{view.start.value:.3f}' "
        f"data-end='{view.end.value:.3f}' data-from='{lo:.3f}' data-to='{hi:.3f}' {at_attr}"
        f"data-machine-start='{s.start:.3f}' data-machine-end='{s.end:.3f}' "
        f"data-ticks='{esc(json.dumps(ticks))}' data-lines='{esc(json.dumps(near))}'"
        f"{' data-dropped' if s.dropped else ''}>"
        f"{''.join(notes)}{stage}"
        "<span id=status class=sr-only></span></section>"
    )
    return _page(
        s.scene,
        frame(
            kicker=f"Scene {s.scene}",
            title="Borders",
            status=state,
            summary=summary,
            primary=primary,
            notes=lost,
            work=borders + runs + (_card(s.scene, card) if card else ""),
            rail=rail,
            how=how,
        ),
        crumb=esc(s.scene),
        scripts=("run-plan.js", "run-panel.js") if runs else (),
    )


LEFTOVER_HOW = (
    "<p>Trim with the sliders, then Make it a scene: what you trim off comes back as a smaller leftover.</p>"
    "<p>Add to the scene before or after takes the whole leftover; to give a neighbour only part, move its border "
    "on its own page.</p>"
)


def _sides(lo: Leftover) -> str:
    """'after ch1-s004, before ch1-s005', 'before ch1-s001' or 'after ch1-s012': the leftover's neighbours."""
    return ", ".join(
        f"{w} {n}" for w, n in (("after", lo.before), ("before", lo.after)) if n is not None
    )


def _found_button(s, primary: bool) -> str:
    """The button of one missed scene (ADR 0153). The primary one sends the sliders, which are set to its place."""
    label = {
        "move": f"Move {s.name} here",
        "back": f"Bring {s.name} back here",
        "add": "Add it here",
    }[s.action]
    own = (
        "class='btn p' data-primary"
        if primary
        else f"class=btn data-start='{s.start:.3f}' data-end='{s.end:.3f}'"
    )
    return f"<button type=button {own} data-choice=found data-event='{esc(s.event)}'>{esc(label)}</button>"


def _found_note(s) -> str:
    """What is heard there and where that scene is now. Ids, times and counts only."""
    where = {
        "move": f"It is listed at {clock(s.listed or 0.0)}.",
        "back": "It is marked as not described.",
        "add": "It has no scene.",
    }[s.action]
    return (
        f"<b>{esc(s.name)} is heard here</b>{clock(s.start)} to {clock(s.end)}. "
        f"{s.heard} of its {s.of} lines match. {where}"
    )


def leftover_page(
    d: Decision,
    cuts: Sequence[float],
    others: Sequence[Leftover],
    found: Sequence = (),
) -> str:
    """The leftover page (ADR 0090): the scene page's stage over the leftover and 2 s each side, its sliders bounded
    to the leftover (review.js, data-mode=leftover), the decision block without its player, and the four equal
    choices (leftover.js). `cuts` are the neighbour scenes' cuts; `others` the chapter's other leftovers."""
    lo = d.leftover
    first, hi = leftover_window(lo)
    ch, addr = esc(lo.chapter), esc(lo.address)
    ticks = [{"t": t, "kind": "cut"} for t in sorted(cuts) if first <= t <= hi]
    stage = _stage(f"/media/leftover/{ch}/{addr}/preview", first, hi, leftover=True)
    section = (
        f"<section id=borders data-mode=leftover data-chapter='{ch}' data-address='{addr}' "
        f"data-lo='{lo.start:.3f}' data-hi='{lo.end:.3f}' "
        # a missed scene's place sets the sliders (ADR 0153); else they span the leftover
        f"data-start='{found[0].start if found else lo.start:.3f}' "
        f"data-end='{found[0].end if found else lo.end:.3f}' "
        f"data-from='{first:.3f}' data-to='{hi:.3f}' "
        f"data-machine-start='{lo.start:.3f}' data-machine-end='{lo.end:.3f}' "
        f"data-ticks='{esc(json.dumps(ticks))}'>{stage}"
        "<p><span id=dirty class=dirty hidden></span></p></section>"
    )
    todo = todo_list(
        [
            (x.url, _sides(x).split(", ")[0] or f"at {clock(x.start)}", f"{secs(x.seconds)} s")
            for x in others
        ]
    )
    rail = (
        rail_section("To do", todo)
        + rail_section("Keys", _border_keys())
        + fold("How this page works", LEFTOVER_HOW)
    )
    return _page(
        f"{lo.chapter} leftover",
        frame(
            kicker=f"Leftover · {lo.chapter}",
            title=f"{lo.seconds:.1f} s in no scene",
            status=("todo", "leftover"),
            summary=_sides(lo),
            primary=_found_button(found[0], True) if found else "",
            notes="".join(
                f"<p class='note plain'>{_found_note(s)}{_found_button(s, False) if i else ''}</p>"
                for i, s in enumerate(found)
            ),
            work=f"{section}{leftover_block(d, player=False)}<div class=acts>{leftover_choices(lo)}</div>",
            rail=rail,
        ),
        crumb=esc(f"{lo.chapter} leftover"),
        scripts=("leftover.js",),
    )


def stretch_changed_page(
    chapter: str, start: float, end: float, now: Sequence[tuple[str, str, float, float]]
) -> str:
    """A leftover address that no longer matches one (ADR 0090): what covers the old stretch now, each a link.
    `now` is (url, name, start, end) per current scene or leftover overlapping it, in time order."""
    rows = "".join(
        f"<li><a href='{esc(url)}'><b>{esc(name)}</b> <span>{clock(a)} to {clock(b)}</span></a></li>"
        for url, name, a, b in now
    )
    work = (
        f"<h2>What covers it now</h2><ol class=qlist>{rows}</ol>"
        if rows
        else "<p class=empty>No scene or leftover covers it now.</p>"
    )
    return _page(
        f"{chapter} leftover",
        frame(
            kicker=f"Leftover · {chapter}",
            title="This stretch changed",
            status=("stale", "changed"),
            summary=f"{clock(start)} to {clock(end)}",
            work=work,
        ),
        crumb=esc(f"{chapter} leftover"),
    )


_TO_REVIEW = ("new", "low", "neighbour", "stale")


def chapter_summary(
    scenes: list[dict], leftovers: Sequence[dict] = (), coverage: int | None = None
) -> dict:
    """What the chapter page's header says (ADR 0083): counts by state and the scene to open next, the first of the
    rail's To do (a problem first, then story order; UI review M-3: the primary and the list agree).
    `scenes` is the /api/chapter/{chapter} list: each has `scene` and `state`. `leftovers` (start, end, url) and
    `coverage` (percent of the chapter in a scene) are ADR 0090's; with no scene left to review, the next is the
    first leftover."""
    first = next((s["scene"] for s in scenes if s["state"] == "conflict"), None)
    nxt = first or next((s["scene"] for s in scenes if s["state"] in _TO_REVIEW), None)
    return {
        "total": len(scenes),
        "done": sum(s["state"] == "done" for s in scenes),
        "to_review": sum(s["state"] in _TO_REVIEW for s in scenes),
        "problems": sum(s["state"] == "conflict" for s in scenes),
        "next": nxt,
        "leftovers": len(leftovers),
        "leftover_secs": sum(x["end"] - x["start"] for x in leftovers),
        "coverage": coverage,
        "next_url": leftovers[0]["url"] if nxt is None and leftovers else None,
    }


def chapter_page(
    chapter: str,
    has_table: bool,
    summary: dict,
    scenes: Sequence[dict],
    bible: str = "",
    decisions: Sequence[tuple[Decision, tuple[str, str, str]]] = (),
    first: str = "",
    runs_steps: bool = False,
    dropped: Sequence[tuple[str, float, float]] = (),
    found: tuple[int, str | None] = (0, None),
) -> str:
    """`found`: how many missed scenes the leftovers hold and the first such leftover's address (ADR 0153).
    `dropped`: (scene, start, end) of the scenes not described (ADR 0150), listed in a closed fold.
    The chapter view's shell (ADR 0051, 0083, 0093); chapter.js draws the rows from /api/chapter/{chapter}.
    No text from the game is on this page: the panel fetches one line's text when it opens.
    `scenes` (scene + state + end) gives the header's footage length; `bible` is the bible's state in words;
    the header's leftover counts come in with `summary` (ADR 0090); `decisions` are one (Decision, queue key)
    per leftover, rendered as a template chapter.js clones into the panel; `first` is the chapter's first scene."""
    legend = "".join(
        f"<li><span class='sw {cls}'></span>{word}</li>"
        for cls, word in (
            ("todo", "to review"),
            ("done", "confirmed"),
            ("conflict", "problem"),
            ("leftover", "leftover"),
            ("skipped", "skipped"),
            ("event", "game event"),
            ("cut", "cut"),
        )
    )
    out_rows = "".join(
        f"<li class=srow><a class='rowbtn row-open' href='/scene/{quote(name, safe='')}'><span></span>"
        f"<span class=t>{clock(a)} to {clock(b)}</span><span class=id>{esc(name)}</span>"
        f"<span class=st></span></a><button class=btn data-bring='{esc(name)}'>Bring back</button></li>"
        for name, a, b in dropped
    )
    not_described = (
        "<details class=timing><summary>"
        f"Not described ({len(dropped)})</summary><ul class=slist>{out_rows}</ul></details>"
        if dropped
        else ""
    )
    templates = "".join(
        f"<template class=lo-tpl data-address='{esc(d.leftover.address)}' "
        f"data-key='{esc(json.dumps(list(key)))}'>{leftover_block(d)}{leftover_acts(d.leftover)}"
        f"<p><a href='{esc(d.leftover.url)}'>Open leftover</a></p></template>"
        for d, key in decisions
    )
    work = (
        f"<section id=chapter data-chapter='{esc(chapter)}' data-table='{int(has_table)}' "
        f"data-next='{esc(summary['next'] or '', quote=True)}' data-first='{esc(first, quote=True)}'>"
        "<div id=notes></div>"
        "<div class=cols2><div class=cwork>"
        "<div class=chapter-tools><h2 class=sect id=strip-title>Scenes "
        "<span id=axis-range class=num></span></h2>"
        "<span id=whole-why class=reason>Not zoomed</span>"  # rule 3; chapter.js shows it only while disabled
        "<button id=whole disabled aria-describedby=whole-why>Whole chapter</button></div>"
        "<div id=strip class=cstrip aria-labelledby=strip-title>"
        "<div id=zoom-band class=zband hidden></div></div>"
        "<div id=cticks class=cticks aria-hidden=true></div>"
        f"<ul class=clegend>{legend}</ul>"
        "<details class=timing id=timing><summary>Timing details</summary>"
        "<div class='stage plot'><h3 class=row-title id=al-title>Alignment "
        "<span>video time against script order; hollow: weak match</span></h3>"
        "<div id=alignment class=alignment tabindex=0 role=application "
        "aria-labelledby=al-title aria-describedby=alignment-keys></div>"
        "<div id=axis class=axis></div></div></details>"
        "<div class=list-head><h2 class=sect id=scene-list-title>In story order</h2></div>"
        "<ul id=scene-list class=slist aria-labelledby=scene-list-title></ul>"
        f"{not_described}"
        "<span id=selection class=sr-only aria-live=polite></span></div>"
        "<div id=panel-col><aside id=panel class=dpanel aria-label=Selected></aside></div></div>"
        f"{templates}</section>"
    )
    k = summary.get("leftovers", 0)
    open_n = summary["to_review"] + summary["problems"] + k
    nxt = summary["next"]
    if nxt is None and summary.get("next_url"):
        primary = (
            f"<a class='btn p' href='{esc(summary['next_url'], quote=True)}'>Review next →</a>"
        )
        why = ""
    elif nxt is None:
        primary = "<button class='btn p' disabled aria-describedby=next-why>Review next →</button>"
        why = "Every scene is confirmed"
    else:
        primary = f"<a class='btn p' href='/scene/{quote(nxt, safe='')}'>Review next →</a>"
        why = ""
    footage = max((s.get("end", 0.0) for s in scenes), default=0.0)
    facts = f"{int(footage) // 60}:{int(footage) % 60:02d} of footage"
    facts += (
        f"; scenes cover {summary['coverage']}% of it."
        if summary.get("coverage") is not None
        else "."
    )
    if k:
        facts += f" {count(k, 'leftover')} ({secs(summary['leftover_secs'])} s)."
    if bible:
        facts += f" Story bible: {bible}."
    how = (
        "<p>Every scene on one time axis. Pick a block or a row to see it beside the list. "
        "Drag across the strip to zoom; Whole chapter zooms out.</p>"
        "<p>Review next opens a scene with a problem first, then story order.</p>"
        "<p id=alignment-keys>In Timing details, click a dot, or focus the plot: the arrow keys "
        "move between lines in time order and Enter opens one.</p>"
        f"<p>{esc(facts)}</p>"
    )
    problems = summary["problems"]
    body = frame(
        kicker="Chapter",
        title=f"Chapter {chapter}",
        status=("todo", f"{open_n} to review") if open_n else ("ok", "all confirmed"),
        summary=f"{problems} with a problem" if problems else "",
        primary=primary,
        primary_why=why,
        why_id="next-why",
        work=work,
        how=how,
        muted_summary=True,
        summary_link=(
            f"<a href='{esc(found[1], quote=True)}'>{found[0]} found in a leftover</a>"
            if found[0]
            else ""
        ),
    )
    here = f"/chapter/{quote(chapter, safe='')}"
    nav = f"<a href='/'>Queue</a><a href='{here}/bible'>Story bible</a>"
    if runs_steps:  # the demo runs no jobs, so it has no pipeline to show
        nav += f"<a href='{here}/pipeline'>Pipeline</a>"
    return _page(
        f"Chapter {chapter}",
        body,
        crumb=esc(chapter),
        scripts=("run-plan.js", "chapter-plan.js", "chapter.js"),
        nav=nav,
    )


def pipeline_page(chapter: str, placed: bool) -> str:
    """The Pipeline page's shell (ADR 0110); pipeline.js draws it from /api/chapter/{chapter}/pipeline. `placed`: the
    chapter has scenes, so its own page exists."""
    body = (
        f"<div id=pipeline data-chapter='{esc(chapter, quote=True)}'>"
        f"<div class=pl-top><h1>Chapter {esc(chapter)}</h1><span class=dim id=pl-over></span></div>"
        "<div class=pl><section aria-label=Steps><ol class=pl-steps id=pl-steps></ol></section>"
        "<section class=pl-work aria-labelledby=pl-h>"
        "<div class=pl-head><h2 id=pl-h tabindex=-1></h2><span id=pl-pill></span>"
        "<div class=acts id=pl-acts></div></div>"
        "<p class='note conflict' id=pl-fail hidden></p><p class=note id=pl-said hidden></p>"
        "<div class=stage><div class=pl-now id=pl-now><p class=pl-count id=pl-count></p>"
        "<p class=pl-time id=pl-time></p></div>"
        "<div class=progress-bar id=pl-bar role=progressbar aria-labelledby=pl-h aria-valuemin=0 "
        "aria-valuemax=100><i id=pl-fill></i></div>"
        "<p class=pl-phase id=pl-phase></p><div class=pl-use id=pl-use hidden></div>"
        "<div class=pl-body id=pl-body></div></div>"
        "<p class=sr-only id=pl-say role=status aria-live=polite></p></section></div></div>"
    )
    nav = "<a href='/'>Queue</a>"
    off = "" if placed else " hidden"  # pipeline.js shows it once Find scenes is done
    nav += f"<a id=pl-chapter href='/chapter/{quote(chapter, safe='')}'{off}>Chapter</a>"
    return _page(
        f"Chapter {chapter} pipeline",
        body,
        crumb=f"{esc(chapter)} &middot; Pipeline",
        scripts=("pipeline-plan.js", "pipeline.js"),
        nav=nav,
    )


# A run's state and a step's status as the frame's pills (ADR 0083): the existing words and kinds, no new colours,
# one vocabulary (running is todo on the run and on its step).
RUN_PILLS = {
    "none": ("plain", "not run"),
    "running": ("todo", "running"),
    "done": ("ok", "done"),
    "failed": ("bad", "failed"),
}
STEP_PILLS = {
    "pending": ("plain", "waiting"),
    "running": ("todo", "running"),
    "ok": ("ok", "done"),
    "failed": ("bad", "failed"),
}


def run_section(scene: str, snaps: list[dict]) -> str:
    """The scene's run panels (ADR 0069), in the borders page's work area under the border editor; run-panel.js
    redraws #run-panels from GET /api/run/<scene> only when its HTML changed. The live region is the short status
    line alone, so a redraw is never read out again."""
    return (
        f"<section id=runs class=runs data-scene='{esc(scene)}'>"
        f"<p id=run-status class=sr-only aria-live=polite tabindex=-1>{esc(run_status(snaps))}</p>"
        f"<div id=run-panels>{run_panels(snaps)}</div></section>"
    )


def run_status(snaps: list[dict]) -> str:
    """What the live region says: each type's state in words, and the step a running one is on."""

    def one(s: dict) -> str:
        words = RUN_PILLS.get(s["state"], ("plain", s["state"]))[1]
        on = next((st["label"] for st in s["steps"] if st["status"] == "running"), None)
        return f"{s['label']}: {words}" + (f", {on}" if s["state"] == "running" and on else "")

    return "; ".join(one(s) for s in snaps)


def run_panels(snaps: list[dict]) -> str:
    return "".join(run_panel(s) for s in snaps)


def run_panel(s: dict) -> str:
    """One job type's panel, drawn from its step table: the same component for every type. Its buttons are
    secondary (.btn): the borders page's one primary stays the borders action (ADR 0083)."""
    kind, state = esc(s["type"]), s["state"]
    disabled = " disabled" if state == "running" else ""
    button = f"<button class=btn data-run='{kind}'{disabled}>Run {esc(s['label'].lower())}</button>"
    meta = (
        f"<span class=dim>{esc(s['model'])} &middot; {esc(s['prompt_version'] or '')}</span>"
        if s.get("model")
        else ""
    )

    def step(st: dict) -> str:
        return (
            f"<li class='step {esc(st['status'])}'><span class=step-label>{esc(st['label'])}</span>"
            f"{pill(*STEP_PILLS.get(st['status'], ('plain', st['status'])))}"
            f"<span class=step-summary>{esc(st['summary'])}</span></li>"
        )

    notes = ""
    if s.get("hint"):
        notes += f"<p class='note stale'>&#9888; {esc(s['hint'])}</p>"
    if s.get("message"):
        cls = "note conflict" if state == "failed" else "note"
        notes += f"<p class='{cls}'>{esc(s['message'])}</p>"
    dead = "".join(
        f"<li><span class=num>{esc(d['job_id'])}</span> <span class=dim>"
        f"{count(int(d['attempts']), 'attempt')}</span> <button class=btn "
        f"data-requeue='{esc(d['job_id'])}' data-type='{kind}'>Requeue</button></li>"
        for d in s.get("dead", [])
    )
    where = f"<code>{esc(s['results'])}</code>"
    if state == "done" and s.get("fetched"):
        done = f"<p class=fetched>{esc(s['fetched'])} &middot; results in {where}</p>"
    elif state == "done":
        done = f"<p class=dim>Results on disk in {where}</p>"
    else:
        done = ""
    steps = "".join(step(st) for st in s["steps"])
    return (
        f"<div class='run-panel' id='run-{kind}' data-state='{esc(state)}'>"
        f"<div class=run-head><h2 class=sect>{esc(s['label'])}</h2>"
        f"{pill(*RUN_PILLS.get(state, ('plain', state)))}{button}{meta}</div>"
        + (f"<ol class=steps>{steps}</ol>" if steps else "")
        + notes
        + (f"<ul class=dead>{dead}</ul>" if dead else "")
        + done
        + "</div>"
    )


def _card(scene: str, cs: CardState) -> str:
    if cs.blocked:
        return (
            "<section id=card class=card><h2>Scene card</h2>"
            "<p class=empty>Confirm the borders to open the scene card.</p></section>"
        )
    c = cs.card
    frames = "".join(
        f"<img src='/media/{esc(scene)}/frame?t={t:.3f}' alt='frame at {t:.1f} s'>"
        for t in cs.draft.frame_times
    )
    times = "".join(
        f"<option{' selected' if t == c['time_of_day'] else ''}>{t}</option>" for t in TIMES
    )
    people = "".join(
        f"<div class=person-row><b>{esc(p['label'])}</b><textarea class=person rows=2>"
        f"{esc(p['appearance'])}</textarea></div>"
        for p in c["recurring_people"]
    )
    objects = esc("\n".join(c["recurring_objects"]))
    stale = (
        "<p class='note stale'><b>Stale</b> the draft changed since your correction.</p>"
        if cs.stale
        else ""
    )
    return (
        f"<section id=card class=card data-scene='{esc(scene)}'><h2>Scene card</h2>{stale}"
        f"<div class=frames>{frames}</div><div class=fields>"
        f"<label>Time of day <select id=time_of_day>{times}</select></label>"
        f"<label>Setting<textarea id=setting rows=2>{esc(c['setting'])}</textarea></label>"
        f"<label>Lighting<textarea id=lighting rows=2>{esc(c['lighting'])}</textarea></label>"
        f"<label>Recurring objects (one per line)<textarea id=objects rows=3>{objects}</textarea>"
        f"</label></div>"
        f"<h3>Recurring people</h3><div id=people>{people}</div>"
        f"<button id=add-person>Add a person</button>"
        # a plain button: the page's one accent button is the header's primary (final review I1)
        f"<div class=actions><button id=card-save class=btn>Save</button>"
        f"<button id=card-accept>Accept as is</button>"
        f"<span id=card-why class=reason hidden></span>"  # rule 3; review.js fills it while a save is under way
        f"<span id=card-status class=sr-only></span></div></section>"
    )


TARGETS = {
    "border.start": "Start",
    "border.end": "End",
    "card": "Scene card",
    "scene.drop": "Not described",
    "pass2": "Pass 2 texts",
    "pass2.importance": "Importance",
    "pass2.verdict": "Verdicts",
    "pass2.draft": "Pass 2 draft",
    "place": "Placed speakers",
    "seen": "Seen without speaking",
    "bible": "Story bible",
    "bible.marks": "Frame marks",
    "leftover": "Leftover",
    "scene.place": "Moved here",
}
KIND_WORD = {"set": "Set", "confirm": "Confirm", "revert": "Revert"}
HISTORY_HOW = (
    "<p>Every correction is kept. Revert takes the value before it back; the revert is a new row, so nothing is "
    "lost.</p>"
)


def fine_clock(t: float) -> str:
    """`m:ss.ss` from rounded centiseconds (59.999 s is 1:00.00), the borders page's clock (borders-plan.js)."""
    cs = round(t * 100)
    return f"{cs // 6000}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _held(target: str, value) -> str | None:
    """What a row holds, in words (ADR 0093 History): a time, a count of texts or verdicts, the scene card, a
    leftover's choice; None when there are no short words for it. Plain text: callers escape it."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return fine_clock(value)
    if target == "card":
        return "the scene card"
    if target == "scene.place" and isinstance(value, dict):
        at = value.get("start")
        return fine_clock(at) if isinstance(at, int | float) else None
    if isinstance(value, dict):
        items = value.get("entries", value.get("lines"))
        if isinstance(items, list | dict):
            return count(len(items), "verdict" if target == "pass2.verdict" else "text")
        if target == "leftover" and isinstance(value.get("as"), str):
            return value["as"]
    return None


def _stamp(made_at: str) -> str:
    """`7 Dec, 05:43`: the stored time (UTC) without year or seconds."""
    d = datetime.fromisoformat(made_at)
    return f"{d.day} {d:%b}, {d:%H:%M}"


def history_page(scene: str, corrections: list[Correction]) -> str:
    """One table per target, newest first (the maintainer's pick, 2026-12-03; ADR 0093). Revert only on the row each
    target uses now (as Store.effective; a bible click per entity, ADR 0080), carrying the toast that says which value
    comes back. Record ids and raw values show only behind "Show record ids"."""
    by_id = {c.id: c for c in corrections}
    reverted_by = {c.supersedes: c.id for c in corrections if c.kind == "revert"}

    def group(c: Correction) -> tuple:
        who = c.value.get("id") if c.target == "place" and isinstance(c.value, dict) else None
        if c.target == "seen" and isinstance(
            c.value, dict
        ):  # ADR 0097: one live answer per (character, scene)
            who = (c.value.get("id"), c.value.get("scene"))
        return (c.target, who)

    live_rows: dict[tuple, list[Correction]] = {}
    for c in sorted(corrections, key=lambda c: c.id):
        if c.kind != "revert" and c.id not in reverted_by:
            live_rows.setdefault(group(c), []).append(c)
    live = {rows[-1].id for rows in live_rows.values()}

    def name(t: str) -> str:
        return TARGETS.get(t, t)

    def back(c: Correction) -> str:
        earlier = live_rows[group(c)][:-1]
        if not earlier:
            return f"{name(c.target)} is the machine's again."
        held = _held(c.target, earlier[-1].value)
        return (
            f"{name(c.target)} is {held} again."
            if held
            else f"{name(c.target)}: the earlier value is back."
        )

    def value(c: Correction) -> str:
        if c.kind == "revert":
            old = by_id.get(c.supersedes)
            return f"<td class=v>undoes {esc(_held(old.target, old.value) or 'a change') if old else 'a row'}</td>"
        if isinstance(c.value, int | float) and not isinstance(c.value, bool):
            return f"<td class='v num'>{fine_clock(c.value)}</td>"
        raw = esc(json.dumps(c.value)[:200])  # shorten, then escape: a cut never splits an entity
        return f"<td class=v>{esc(_held(c.target, c.value) or 'a change')}<span class=json>{raw}</span></td>"

    def why(c: Correction) -> str:
        return "undid a revert" if c.reason and UNDOES.fullmatch(c.reason) else (c.reason or "")

    def action(c: Correction) -> str:
        # a move's two confirmations go back with its "Moved here" row, never alone (ADR 0153)
        if c.id in live and c.reason == PLACED and c.target.startswith("border."):
            return f"<span class=in-effect>{pill('ok', 'in effect')}</span>"
        if c.id in live:
            # the names keep their own Undo (the server answers 400): no toast Undo for them
            no_undo = " data-no-undo" if c.target == "names" else ""
            return (
                f"<span class=in-effect>{pill('ok', 'in effect')}<button type=button class=btn "
                f"data-revert='{c.id}' data-back='{esc(back(c))}'{no_undo}>Revert</button></span>"
            )
        return "<span class=dim>reverted</span>" if c.id in reverted_by else ""

    def row(c: Correction) -> str:
        arrow = f" <span>&rarr; #{c.supersedes}</span>" if c.kind == "revert" else ""
        return (
            f"<tr{' class=reverted' if c.id in reverted_by else ''}><td class=id>#{c.id}{arrow}</td>"
            f"<td class=w>{KIND_WORD.get(c.kind, esc(c.kind))}</td>{value(c)}"
            f"<td class='why dim'>{esc(why(c))}</td><td class='when dim'>{_stamp(c.made_at)}</td>"
            f"<td class=act>{action(c)}</td></tr>"
        )

    order = list(TARGETS)
    targets = sorted({c.target for c in corrections},
                     key=lambda t: (order.index(t) if t in order else len(order), t))  # fmt: skip
    cols = "<colgroup>" + "".join(
        f"<col class={c}>" for c in ("id", "what", "value", "why", "when", "act")
    )
    sections = "".join(
        f"<section class=history data-target='{esc(t)}'><h2 tabindex=-1>{esc(name(t))}</h2><table>{cols}"
        "</colgroup><tbody>"
        + "".join(
            row(c) for c in sorted(corrections, key=lambda c: c.id, reverse=True) if c.target == t
        )
        + "</tbody></table></section>"
        for t in targets
    )
    switch = (
        "<p class=ids><label class=check><input type=checkbox id=show-ids> Show record ids</label></p>"
        if sections else ""
    )  # fmt: skip
    work = (
        f"<a class=back href='/scene/{esc(scene)}'>&larr; Back to the scene</a>"
        f"<div id=history-tables>{sections or '<p class=empty>No corrections yet.</p>'}</div>{switch}"
    )
    return _page(
        f"History {scene}",
        frame(kicker=f"Scene {scene}", title="History", status=None,
              summary="Your corrections, newest first", work=work, how=HISTORY_HOW),
        crumb=esc(scene),
        scripts=("history.js",),
    )  # fmt: skip


CLOSE_NOTE = (
    "Box close times are estimates: the recording does not mark them, so a box is taken to close when the next "
    "line starts, the latest it can."
)  # fmt: skip
PRESSWAIT_NOTE = (
    "Holding on A while a description plays (before or after the box) depends on the mod PressWait hook "
    "(mod issue #1413), which is unverified."
)  # fmt: skip
NO_VOICES = "Nothing is spoken; add a voice in Windows Settings, Time and language, Speech."
MOVIE_PACING_WHY = "Movies have no text boxes"
T_UNCHANGED = "T is unchanged"
LISTEN_HOW = (
    (
        "Play the scene. Each text counts as heard once it has played in place, with a voice or without one; when "
        "all are heard, mark them reviewed."
    ),
    "Click a text to edit it. Edits to pass 2 and to the draft are saved together with Save edits.",
)
RUN_PASS2_WHY = "Pass 2 is not built yet (ADR 0053); this runs it again once it is."
T_NOTE = "Previews which entries would move to another line. Texts stay with their shots until pass 2 runs again."  # fmt: skip
LISTEN_SCRIPTS: tuple[str, ...] = (
    "pass2join.js",
    "pass2-plan.js",
    "listen-plan.js",
    "listen-review.js",
    "listen.js",
    "listen-strip.js",
    "listen-panel.js",
)


UNREADABLE_WHY = "pass 2 draft unreadable"


def _mss(seconds: float) -> str:
    """m:ss, whole seconds rounded (the kicker's scene length)."""
    s = max(0, round(seconds))
    return f"{s // 60}:{s % 60:02d}"


EDITOR_SCRIPTS: tuple[str, ...] = ("pass2join.js", "listen-plan.js", "editor-plan.js", "editor.js")
EDITOR_HOW = (
    (
        "Each entry is checked as you type, with pass 2's own rules. Entries with a problem stay open; the rest fold. "
        "Play span plays exactly the entry's time in the player. Clear empties an entry so you can write it fresh."
    ),
    "A text over its cap does not stop the draft becoming the scene's pass 2; the other problems do.",
)
EDITOR_UNAVAILABLE = "The scene editor is for movie and in-engine scenes: a leftover has no pass 2."


def editor_page(view: SceneView) -> str:
    """The scene editor (ADR 0100), as the approved mockup: header with the one primary (Save, then "Use as the
    scene's pass 2"), the How fold, the player beside the entries (pinned compact under 62rem, ADR 0101), and This
    scene under the entries. editor.js fills it from /api/scene/{scene}/edit."""
    s = view.borders
    start, hi = view.start.value, view.end.value
    lo = snap(start)
    scene, ch = esc(s.scene), esc(s.chapter)
    player = (
        "<div class=player><div class=stage><div class=screen>"
        f"<video id=video controls preload=auto src='/media/{scene}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        "</div><p class=transport><span id=clock class='num dim'></span></p></div></div>"
    )
    entries = (
        "<section class=script-sec aria-labelledby=entries-title>"
        "<div class=script-head><h2 id=entries-title>Entries</h2><div class=script-tools>"
        "<span id=dirty class=dirty aria-live=polite></span>"
        "<button type=button id=next-problem aria-describedby=next-why hidden>Next problem &rarr;</button>"
        "<span id=next-why class=reason hidden>No problems left.</span></div></div>"
        "<div id=start hidden><p class=empty>No draft yet.</p><p id=start-note class=note hidden></p>"
        "<div class=btns><button type=button id=start-model hidden>Start from the model's answer</button>"
        "<button type=button id=start-failed hidden>Start from the failed answer</button>"
        "<button type=button id=start-blank>Start blank</button></div></div>"
        "<ol id=entries class=script></ol>"
        "<div class=tail><section><h2>This scene</h2>"
        f"<p class=dim>{'Movie scene' if s.kind == 'movie' else 'In-engine scene'}, {_mss(hi - start)} · <span id=fact-counts></span></p>"
        "<div class=btns><button type=button id=stop-using hidden>Stop using</button></div>"
        "<details id=versions class=how hidden><summary>Earlier versions</summary>"
        "<ul id=version-list class=rail-links></ul></details>"
        f"<ul class=rail-links><li><a href='/scene/{scene}/listen'>Listen to the scene</a></li>"
        f"<li><a href='/chapter/{ch}/bible'>Character bible, {ch}</a></li></ul></section></div></section>"
    )  # fmt: skip
    primary = (
        "<button type=button id=primary class='btn p' aria-describedby=primary-why hidden>Save</button>"
        "<span id=primary-why class=why hidden></span>"
        "<button type=button id=anyway class=btn hidden>Use this draft anyway</button>"
        "<span id=anyway-why class=why hidden></span>"
    )
    body = frame(
        kicker=f"Scene {s.scene} · {_mss(hi - start)}",
        title="Edit pass 2",
        status=("todo", "not in use"),
        summary="",
        fact="No draft yet",
        primary=primary,
        work=f"<div class='split pin-player'>{player}{entries}</div><div id=said class=sr-only aria-live=polite></div>",
        how="".join(f"<p>{esc(p)}</p>" for p in EDITOR_HOW),
    )
    body = (
        f"<section id=edit data-scene='{scene}' data-chapter='{ch}' data-start='{start:.3f}' "
        f"data-end='{hi:.3f}' data-clip-start='{lo:.3f}'>{body}</section>"
    )
    return _page(f"Edit {s.scene}", body, crumb=scene, scripts=EDITOR_SCRIPTS)


def editor_unavailable(view: SceneView) -> str:
    scene = esc(view.borders.scene)
    body = (
        f"<p class=backline><a class=back href='/scene/{scene}/listen'>&larr; Back to the listening room</a></p>"
        f"<h1>No scene editor here</h1><p>{esc(EDITOR_UNAVAILABLE)}</p>"
    )
    return _page(f"Edit {view.borders.scene}", body, crumb=scene)


def listen_page(
    view: SceneView,
    has_v2: bool = False,
    reviewed: bool = False,
    unreadable: bool = False,
    sha: str = "",
) -> str:
    """The listening room's shell, direction A "The script" (ADR 0093): the Listen with bar, the sticky player
    beside the script, and the tail; listen.js and listen-panel.js fill it from /api/scene/{scene}/listen.
    The clip runs from the scene's start snapped down to the proxy's 0.5 s grid (ADR 0056) to its end, so the
    video's time is source seconds minus that clip start. has_v2: a pass2-v2 pass2.json the texts can be marked
    reviewed on; sha: its SHA-256 (the heard set's key); reviewed: a review made on it; unreadable: pass2.json is
    there but cannot be read."""
    s = view.borders
    start, hi = view.start.value, view.end.value
    lo = snap(start)
    scene = esc(s.scene)
    movie = s.kind != "evt"
    has_v2 = has_v2 and not unreadable
    wait = (
        " aria-pressed=false disabled aria-describedby=pace-why" if movie else " aria-pressed=true"
    )
    withbar = (
        "<section id=withbar class=withbar aria-label='Listen with'>"
        "<label class=vfield>Voice <select id=voice></select></label>"
        "<div class=vfield><label for=rate>Rate</label><span class=rate>"
        "<input type=range id=rate min=0.5 max=2 step=0.1 value=1>"
        "<output id=rate-value for=rate>1.0&times;</output></span></div>"
        "<div class=vfield><span id=pace-lab>Pacing</span><span class=seg role=group aria-labelledby=pace-lab>"
        f"<button type=button id=pace-recorded aria-pressed={'true' if movie else 'false'}>As recorded</button>"
        f"<button type=button id=pace-wait{wait}>Wait at boxes</button></span>"
        + (f"<span id=pace-why class=reason>{esc(MOVIE_PACING_WHY)}</span>" if movie else "")
        + "</div><button type=button id=use-rate hidden>Use this rate</button></section>"
        f"<p id=no-voices class=note hidden><b>No voices.</b> {esc(NO_VOICES)}</p>"
    )  # fmt: skip
    player = (
        "<div class=player><div class=stage><div class=screen>"
        f"<video id=video controls preload=auto src='/media/{scene}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        "<p id=box class=caption></p></div>"
        "<p class=transport><span id=clock class='num dim'></span></p>"
        "<h2 class=row-title id=strip-title>Overlap <span id=strip-mode class=dim></span></h2>"
        "<div id=strip class=overlap role=img aria-labelledby=strip-title></div>"
        "<p class=legend><span class=k-voice>voice</span><span class=k-speech>the mod's speech</span>"
        "<span class=k-warn>over a voice or cut off</span><span class=k-gap>quiet moment</span></p>"
        "</div></div>"
    )  # fmt: skip
    keys = (
        f"<p class=keys>{kbd('F')} detail &middot; {kbd('A')} or {kbd('Enter')} next box &middot; "
        f"{kbd('Space')} play or pause &middot; {kbd('U')} undo &middot; {kbd('Esc')} closes a text &middot; "
        "on a pad, R3 and A</p>"
    )
    links = (
        f"<li><a href='/scene/{scene}'>Borders</a></li><li><a href='/history/{scene}'>History</a></li>"
        + (f"<li><a href='/scene/{scene}/pass2'>Pass 2 texts</a></li>" if has_v2 else "")
        + (
            f"<li><a href='/scene/{scene}/edit'>Edit in the scene editor</a></li>"
            if pass2rules.has_editor(s.kind)
            else ""
        )  # ADR 0100: the same rule as the editor's routes and the queue
    )
    timing = (
        "<div class=timing><label for=t-slider class=tlab>T, snap forward <output id=t-out for=t-slider></output></label>"
        "<input type=range id=t-slider min=0 max=3 step=0.05 aria-describedby=t-note>"
        f"<p id=t-note class=dim>{esc(T_NOTE)}</p><p id=t-new class=dim></p>"
        "<div class=btns><button type=button id=save-t disabled aria-describedby=t-why>Save T</button>"
        f"<span id=t-why class=reason>{esc(T_UNCHANGED)}</span></div>"
        "<div class=btns><button type=button id=copy-settings>Copy settings</button></div>"
        "<output id=settings-text class=settings-text></output>"
        "<div class=btns><button type=button id=run-pass2 disabled aria-describedby=run-pass2-why>Run pass 2 again</button>"
        f"<span id=run-pass2-why class=reason>{esc(RUN_PASS2_WHY)}</span></div></div>"
    )  # fmt: skip
    script = (
        "<section id=script-sec class=script-sec aria-labelledby=script-title>"
        "<div class=script-head><h2 id=script-title>The scene, as the mod reads it</h2><div class=script-tools>"
        "<span id=hearing class=vfield hidden><span id=hear-lab>Hearing</span>"
        "<span id=hear-seg class=seg role=group aria-labelledby=hear-lab></span></span>"
        "<span id=dirty class=dirty aria-live=polite></span>"
        "<button type=button id=use-suggested hidden></button>"
        "<button type=button id=save-edits hidden>Save edits</button>"
        "<span id=save-why class=reason hidden></span></div></div>"
        "<ol id=script class=script></ol>"
        "<div id=script-empty hidden><p class=empty>No draft and no pass 2 output yet.</p></div>"
        "<div class=tail>"
        "<section id=unplaced-sec hidden><h2 id=unplaced-title>Not placed</h2><ul id=unplaced class=unplaced></ul></section>"
        f"<section><h2>Keys</h2>{keys}</section>"
        f"<section><h2>This scene</h2><ul class=rail-links>{links}</ul></section>"
        + fold("The mod's open choices", "<div id=switches class=switches></div>")
        + fold("Timing and settings", timing)
        + "</div></section>"
    )  # fmt: skip
    work = (
        f"<div id=notes></div>{withbar}<div class=split>{player}{script}</div>"
        "<div id=said class=sr-only aria-live=polite></div>"
    )
    how = (
        "".join(f"<p>{esc(p)}</p>" for p in LISTEN_HOW)
        + f"<p id=close-note>{esc(CLOSE_NOTE)}</p><p id=presswait-note>{esc(PRESSWAIT_NOTE)}</p>"
    )
    status: tuple[str, str] | None
    if unreadable:
        status, fact = ("bad", UNREADABLE_WHY), ""
    elif not has_v2:
        status, fact = None, "No pass 2 draft"
    else:  # the pass 2 page's words for the same stored review
        status, fact = (("ok", "texts reviewed") if reviewed else ("todo", "not reviewed")), ""
    primary = (
        "<button type=button id=primary class='btn p' data-act=play aria-describedby=primary-why>Play from start</button>"
        "<span id=primary-why class=why></span>"
    )
    body = frame(
        kicker=f"Scene {s.scene} · {_mss(hi - start)}",
        title="Listening room",
        status=status,
        summary="",
        muted_summary=True,  # no summary span at all (frame keeps other pages' empty span byte-identical)
        fact=fact,
        primary=primary,
        work=work,
        how=how,
    )
    body = (
        f"<section id=listen data-scene='{scene}' data-kind='{esc(s.kind)}' "
        f"data-start='{start:.3f}' data-clip-start='{lo:.3f}' data-end='{hi:.3f}' "
        f"data-has-v2='{int(has_v2)}' data-pass2-sha='{esc(sha)}'>"
        f"<p class=backline><a id=back-borders class=back href='/scene/{scene}'>&larr; Back to borders</a></p>"
        f"{body}</section>"
    )
    return _page(f"Listen {s.scene}", body, crumb=scene, scripts=LISTEN_SCRIPTS)


def _thumb(scene: str, f: dict, alt: str, kind: str) -> str:
    """A lazy thumbnail; a click enlarges it in #lightbox and offers Play (bible.js): a shot plays its shot, a line
    plays from a little before its voice to its end. No frame: a labelled gap."""
    if not f["src"]:
        return f"<span class='thumb none'>{esc(alt)}: no frame</span>"
    end = "" if f.get("end") is None else f"{f['end']:.3f}"
    return (
        f"<button type=button class=thumb data-scene='{esc(scene)}' data-t='{f['t']:.3f}' data-end='{end}' "
        f"data-kind={kind} data-src='{esc(f['src'])}' data-alt='{esc(alt)}' aria-label='Enlarge {esc(alt)}'>"
        f"<img loading=lazy src='{esc(f['src'])}' alt='{esc(alt)}' width=160 height=90></button>"
    )


def _speaker_card(c: dict) -> str:
    figs = "".join(
        f"<figure>{_thumb(f['scene'], f, '{} at {:.1f} s'.format(f['scene'], f['t']), 'line')}<figcaption>"
        f"<span class=box-name>{esc(f['box'] or '(no box name)')}</span> {esc(f['text'])} "
        f"<a href='{esc(f['listen'])}'>{esc(f['scene'])}, {f['t']:.1f} s</a></figcaption></figure>"
        for f in c["frames"]
    )
    known = ""
    if c.get("known"):  # (label, href) from the names page's row; the label holds no speaker name
        label, href = c["known"]
        known = f"<p class=known>name known from: <a href='{esc(href)}'>{esc(label)}</a></p>"
    return f"<article class=speaker-card data-speaker='{esc(c['speaker'])}'><h3>{esc(c['shown'])}</h3>{known}<div class=frames>{figs}</div></article>"  # fmt: skip


BIBLE_LOCK = "Confirm locks the bible for pass 2."


def bible_status(st) -> str:
    """The bible's state in words (the bible page's pill, the chapter page's header)."""
    if st is None:
        return "no draft"
    if st.confirmed:
        return "confirmed"
    return "edited, not confirmed" if st.edited else "draft, not confirmed"


def bible_todo(
    st, shotless: list[str], moved: list[str], shown: dict[str, str] | None = None
) -> list[tuple[str, str, str, str]]:
    """What is left on the bible page (ADR 0083): each item is (href, text, mark, kind). shotless and moved are
    entity ids. Order (the spec's): cards that need placing (with the cards placed again, whose description is
    stale), then cards with no shots. bible.js puts "filled in, not saved" after the placing rows and "not saved"
    last (bible-plan.TODO_ORDER). shown maps a speaker to the name its card shows."""
    shown = shown or {}
    name = {
        e["id"]: (shown.get(e["speaker"], e["speaker"]) if e.get("speaker") else e.get("label"))
        or e["id"]
        for e in st.entities
    }
    items = [
        (
            f"#c={e['id']}",
            f"{name[e['id']]}: needs placing, click the speaker in a frame",
            "place",
            "place",
        )
        for e in st.entities
        if e.get("needs_place")
    ]
    items += [
        (
            f"#c={i}",
            f"{name.get(i, i)} was placed again: run fleet-pass2 bible --placed",
            "re-run",
            "moved",
        )
        for i in moved
    ]
    items += [
        (f"#c={i}", f"{name.get(i, i)} has no shots: pass 2 will never see it", "shots", "shots")
        for i in shotless
    ]
    return items


SPLIT_WHY = "Mark Splits off on the scenes to move first."  # bible-plan.splitProblem's


def _clist(ents, name_of, left, done, todo_ids) -> str:
    """The character list panel (opened by "All characters"): the ones to mark, then a fold of the done ones.
    left maps an entity id to its count of unanswered frames."""
    by_id = {e["id"]: e for e in ents}

    def row(i: str) -> str:
        if done[i]:
            why = ""
        elif by_id[i].get("needs_place"):
            why = "needs placing"
        else:
            n = left[i]
            why = f"{count(n, 'frame')} to mark" if n else "needs a label and a description"
        tail = f" <span class=dim>{esc(why)}</span>" if why else ""
        return f"<li class=lrow><button type=button data-id='{esc(i)}'>{esc(name_of[i])}{tail}</button></li>"

    ok = [e["id"] for e in ents if done[e["id"]]]
    return (
        "<div id=clist class=ref-panel hidden><label for=clist-q>Find a character</label>"
        "<input id=clist-q type=search autocomplete=off>"
        f"<section class=clist-todo><p class=sect>To mark ({len(todo_ids)})</p>"
        f"<ul>{''.join(row(i) for i in todo_ids)}</ul></section>"
        f"<details class=clist-done><summary>Done ({len(ok)})</summary><ul>{''.join(row(i) for i in ok)}</ul></details>"
        "<p class=empty hidden>No character by that name.</p></div>"
    )


SEEN_ANSWERS = (("yes", "On screen"), ("no", "Not here"))


def _seen_list(eid: str, rows: list[dict]) -> str:
    """ADR 0097: a card's seen suggestions (bible.seen_rows: likely first), one row per scene with its shot count, the
    event data's level and an On screen | Not here pair. A saved answer shows pressed with data-saved; nothing is
    pre-selected. bible.js posts the click and offers Undo."""
    if not rows:
        return ""
    out = []
    for s in rows:
        saved = {True: "yes", False: "no"}.get(s["answer"])
        btns = "".join(
            f"<button type=button data-seen={v} aria-pressed={'true' if v == saved else 'false'}"
            f"{' data-saved' if v == saved else ''}>{w}</button>"
            for v, w in SEEN_ANSWERS
        )
        what = f"{count(len(s['shots']), 'shot')} · {s['level']}"
        href = "/scene/" + s["scene"] + "/listen"
        thumbs = "".join(
            _thumb(s["scene"], f, f"{s['scene']} shot {f['shot']}", "shot")
            for f in s.get("frames") or []
        )
        out.append(
            f"<li class='seen-sug' data-scene='{esc(s['scene'])}'>"
            f"<a href='{esc(href)}'>{esc(s['scene'])}</a> <span class=dim>{esc(what)}</span>"
            f"<div class=seg role=group aria-label='{esc(s['scene'])}'>{btns}</div>"
            f"{f'<div class=frames>{thumbs}</div>' if thumbs else ''}</li>"
        )
    return (
        f"<section class=seen-list aria-labelledby='card-{esc(eid)}-seen'>"
        f"<p class=sect id='card-{esc(eid)}-seen'>Seen without speaking</p><ul>{''.join(out)}</ul></section>"
    )


def bible_page(
    chapter: str,
    st,
    speakers: list[str],
    strips: dict[str, list[dict]],
    cards: list[dict] | None,
    has_names: bool = True,
    has_lines: bool = True,
    labels: dict[str, dict] | None = None,
    shown: dict[str, str] | None = None,
    frames: dict[str, list[dict]] | None = None,
    places: dict[str, dict] | None = None,
    placed: dict[str, dict] | None = None,
    stale_placed: bool = False,
    moved: list[str] | None = None,
    drafted: str = "",
    marks: dict[str, dict[str, str]] | None = None,
    seen: dict[str, dict[str, bool]] | None = None,
    seen_shots: dict[str, list[dict] | None]
    | None = None,  # listen.read_shots of the suggested scenes (thumbnails)
) -> str:
    """Task 13g: an entity card answers "are these the same person?" (one captioned grid of its shots and candidate
    shots, bible.card_frames); the speakers section answers "who is this?" (frames at the start of each speaker's
    lines, where an in-engine box shows the name). bible.js and bible-plan.js do the rest from the data attributes.
    drafted is the draft file's date, for the header."""
    from . import bible  # not at the top: bible -> listen -> chapter -> pages is an import cycle

    if st is None:
        return _page(
            f"{chapter} bible",
            frame(
                kicker=f"Chapter {chapter}",
                title="Story bible",
                status=("plain", "no draft"),
                summary="",
                work="<p>No bible draft yet: run <code>fleet-pass2 bible</code>.</p>",
            ),
        )
    status = bible_status(st)
    # how each speaker reads on the page (bible.display_name: the protagonist never by default name or token)
    shown = {s: (shown or {}).get(s) or pass2rules.TOKEN_FALLBACKS.get(s, s) for s in speakers}
    frames, marks, moved = frames or {}, marks or {}, moved or []
    ents = st.entities
    left = {  # frames still without an answer, per entity (the list panel's reasons)
        e["id"]: sum(
            bible.frame_key(f["scene"], f["shot"]) not in marks.get(e["id"], {})
            for f in frames.get(e["id"], [])
        )
        for e in ents
    }
    total = len(ents)
    # server-side done ignores unsaved text (bible.js adds that); the open card is the first one still to mark
    done = {
        e["id"]: bible.done_of(e, frames.get(e["id"], []), marks.get(e["id"], {})) for e in ents
    }
    todo_ids = bible.to_mark(ents, frames, marks)
    open_id = todo_ids[0] if todo_ids else (ents[0]["id"] if ents else "")
    by_speaker = {c["speaker"]: c for c in cards or []}
    # a blank unlinked card still has a name: its id, as in bible_todo
    name_of = {
        e["id"]: (shown.get(e["speaker"], e["speaker"]) if e["speaker"] else e["label"]) or e["id"]
        for e in ents
    }
    # "Go to the next one" never points at the card the page opens on (bible.js keeps it current)
    next_id = next((i for i in todo_ids if i != open_id), None)
    if cards is None:
        confirm_why = "No script table was given (--table): Confirm needs it to run the checks."
    else:
        confirm_why = f"{count(len(todo_ids), 'character')} still to mark"
    blocked = cards is None or bool(todo_ids)
    cards_out = []
    meta = []
    drafted_labels = {d["id"]: d["label"] for d in st.draft.get("entities", [])}
    for n, e in enumerate(ents, 1):
        eid = esc(e["id"])
        groups = strips.get(e["id"], [])
        mine = frames.get(e["id"], [])
        first = next((f["src"] for g in groups for f in g["frames"] if f["src"]), None)
        # draft: the model's label, so a speaker's role fills only a label nobody typed (bible-plan.labelChoice)
        meta.append({"id": e["id"], "kind": e["kind"], "label": e["label"], "full": e["full"], "thumb": first,
                     "draft": drafted_labels.get(e["id"]), "speaker": e["speaker"], "shown": name_of[e["id"]],
                     "frames": mine, "marks": marks.get(e["id"], {}), "done": done[e["id"]],
                     "moved": e["id"] in moved, "needs_place": bool(e.get("needs_place")),
                     "place": (places or {}).get(e["id"]), "placed": (placed or {}).get(e["id"]),
                     "picked": [[a["scene"], s] for a in e["appearances"] for s in a["shots"]],
                     "seen": bible.seen_rows(e, (seen or {}).get(e["id"], {}), seen_shots)})  # fmt: skip
        opts = "".join(
            f"<option value='{esc(s)}'{' selected' if s == e['speaker'] else ''}>{esc(shown[s])}</option>"
            for s in speakers
        )
        if (
            e["speaker"] is not None and e["speaker"] not in shown
        ):  # a link names.json lost: show it
            opts += f"<option value='{esc(e['speaker'])}' selected>{esc(e['speaker'])} (not in names.json)</option>"
        shots = sum(len(a["shots"]) for a in e["appearances"])
        scenes = len(e["appearances"])
        is_open, is_last = e["id"] == open_id, n == total
        if e["id"] in moved:
            state = pill("stale", "placed again")
        else:
            state = pill("ok", "done") if done[e["id"]] else pill("todo", "to mark")
        meta_text = f"{count(shots, 'shot')} in {count(scenes, 'scene')}"
        if e["kind"] != "character":
            meta_text = f"{e['kind']} · {meta_text}"
        whys = ""
        if n == 1:
            whys += f"<span class=why id='card-{eid}-prev-why'>This is the first character</span>"
            prev = f"<button type=button class='btn prev' disabled aria-describedby='card-{eid}-prev-why'>&larr; Previous</button>"
        else:
            prev = "<button type=button class='btn prev'>&larr; Previous</button>"
        if is_last:
            gate = " disabled aria-describedby=confirm-why" if blocked else ""
            nxt = f"<button type=button id=confirm class='btn p'{gate}>Confirm bible</button>"
            whys += f"<span class=why id=confirm-why{'' if blocked else ' hidden'}>{esc(confirm_why if blocked else '')}</span>"
            target = f" href='#c={esc(next_id)}'" if next_id else " hidden"
            whys += f"<a class=next-todo{target}>Go to the next one &rarr;</a>"
        else:
            nxt = "<button type=button class='btn p next'>Next &rarr;</button>"
        speaks = ""
        if (c := by_speaker.get(e["speaker"])) is not None:
            speaks = (
                f"<details class=speaks><summary>Where {esc(name_of[e['id']])} speaks "
                f"({count(len(c['frames']), 'frame')})</summary>{_speaker_card(c)}</details>"
            )
        cards_out.append(
            (_clist(ents, name_of, left, done, todo_ids) if is_open else "")
            # the card is titled by who it is once linked; the label stays what descriptions say before the name
            + f"<article class='entity card-rule{' needs' if is_open else ''}' id='card-{eid}' "
            f"data-id='{eid}'{'' if is_open else ' hidden'}>"
            f"<header class=chead data-label='{esc(e['label'])}'><div class=chead-1>"
            f"<h2><span class=cname>{esc(name_of[e['id']])}</span><span class=cpos> · {n} of {total}</span></h2>"
            f"<div class=cnav>{prev}{nxt}<button type=button class='btn all' aria-expanded=false "
            "aria-controls=clist>All characters</button></div></div>"
            f"<div class=chead-2><p class=cmeta>{esc(meta_text)}</p><span class=state>{state}</span>{whys}</div>"
            "</header>"
            # the tiles are drawn by bible.js from data-entities' frames: the server sends the empty stage
            "<div class='stage tiles'><div class=tgrid></div>"
            "<button type=button class='btn more' hidden></button></div>"
            "<div class=rest-row><button type=button class='btn rest' hidden></button></div>"
            + _seen_list(e["id"], meta[-1]["seen"])
            + "<div class=fields>"
            f"<label>Label<input class=label maxlength=40 value='{esc(e['label'])}'></label>"
            f"<label>Full<textarea class=full maxlength=200 rows=2>{esc(e['full'])}</textarea></label>"
            "<label>Name in the script"
            f"<select class=speaker aria-describedby='card-{eid}-speaker-why'><option value=''>(none)</option>"
            f"{opts}</select><span class='dim speaker-note' id='card-{eid}-speaker-why'></span></label>"
            "</div><div class=actions>"
            "<button type=button class='btn save'>Save</button><span class=dirty hidden>Not saved</span>"
            f"<button type=button class='btn split' disabled aria-describedby='card-{eid}-split-why'>"
            f"Split off {count(0, 'scene')}</button>"
            f"<span class=why id='card-{eid}-split-why'>{esc(SPLIT_WHY)}</span>"
            "<button type=button class='btn merge' aria-expanded=false>Merge into&hellip;</button>"
            f"<div class=merge-choices hidden></div></div>{speaks}</article>"
        )
    if cards is None:
        spk = (
            "<p class=note>No script table was given (--table), so speakers and their lines cannot be shown "
            "and the checks cannot run: the cards can be read and placed, but Save and Confirm need the table.</p>"
        )
    elif not has_names:
        spk = "<p class=note>No names.json for this chapter yet: there are no speakers to link.</p>"
    elif not has_lines:
        spk = "<p class=note>No lines.json (segmenter run) yet: no line has a time, so no speaker frame.</p>"
    elif not cards:
        spk = "<p class=note>No names.json speaker has a timed line in this chapter's scenes.</p>"
    else:
        spk = "".join(_speaker_card(c) for c in cards)
    skipped = ack = ""
    speaker_first = st.draft.get("method") == "speaker-first"
    if st.skipped and speaker_first:
        # a skipped speaker has a blank card; its empty texts block confirm, so no acknowledgement is needed
        who = {e["id"]: e.get("speaker") for e in st.draft.get("entities", [])}
        items = ", ".join(
            f"{esc(who.get(s.get('entity')) or '?')} ({esc(s.get('entity', '?'))}, {esc(s['reason'])})"
            for s in st.skipped
        )
        skipped = (
            f"<div class='note stale' role=alert><p>{count(len(st.skipped), 'speaker')} "
            f"{'was' if len(st.skipped) == 1 else 'were'} not described by the model: "
            f"{items}. Their cards are blank: write a label and a description, and add their shots.</p></div>"
        )
    elif st.skipped:
        items = ", ".join(f"{esc(s['scene'])} ({esc(s['reason'])})" for s in st.skipped)
        skipped = (
            f"<div class='note stale' role=alert><p>{count(len(st.skipped), 'scene')} "
            f"{'was' if len(st.skipped) == 1 else 'were'} not read: {items}.</p></div>"
        )
        # the acknowledgement lives in the rail's "How this page works" fold (ADR 0092)
        ack = (
            "<p><label><input type=checkbox id=ack-skipped> I know these scenes are missing from the "
            "bible; confirm anyway</label></p>"
        )
    if stale_placed:
        skipped += (
            "<div class='note stale' role=alert><p>bible.placed.json is for another draft and is ignored: "
            "place again and re-run <code>fleet-pass2 bible --placed</code>.</p></div>"
        )
    if st.stale_seen:
        skipped += (
            "<div class='note stale' role=alert><p>bible.seen.json is for another draft and is ignored: "
            "re-run <code>fleet-pass2 bible --seen</code>.</p></div>"
        )
    # needs placing, placed again (final review I2) and no shots (final review M5) are To do items, not paragraphs
    todo = bible_todo(st, _nc().bible.shotless(st.entities, seen), moved or [], shown)
    last = (
        " Pass 2 still uses the bible you last confirmed until you confirm again."
        if st.pending
        else ""
    )
    if speaker_first:
        intro = (
            "Each card is one speaker from the script, already linked to their name. For each one, check the "
            "shots: <b>add</b> the ones that show this speaker and <b>remove</b> the ones that don't (click a frame "
            "to see it large). Then fix the label (a few words, such as <i>the hooded woman</i>) and the "
            "description if they are wrong. Neither may use a name: pass 2 switches to the name once the game "
            "shows it. Save each card, then Confirm at the end."
        )
        how = (
            "If one card mixes two people, turn on <i>Splits off</i> on the frames that are someone else and split "
            "them off. Merge two cards only when two script names are the same person."
        )
    else:
        intro = (
            "Labels and descriptions never name anyone. <i>Name in the script</i> links a person to a character name in "
            "the script, once for the whole chapter (not per shot): from the moment the game shows that name, "
            "descriptions use the name instead of the label. Leave it at (none) unless you are sure: a wrong link "
            "puts the wrong name on someone. Each card has its own Save; Confirm at the end."
        )
        how = (
            "Are these the same person? Each card shows every shot the model placed the entity in. Turn on "
            "<i>Splits off</i> on the frames that are someone else, then split them off. To link a name, compare "
            "with that character's frames under <i>Characters in the script</i>."
        )
    said = f"{sum(done.values())} of {total} {'character' if total == 1 else 'characters'} done"
    body = (
        f"{progress_html(sum(done.values()), total, said)}{skipped}"
        f"<div class=bible data-chapter='{esc(chapter)}' data-method='{esc(st.draft.get('method') or '')}' "
        f"data-open='{esc(open_id)}' data-entities='{esc(json.dumps(meta))}' "
        f"data-labels='{esc(json.dumps(labels or {}))}'>"
        f"{''.join(cards_out)}"
        "<details class=all-speakers><summary>Characters in the script</summary>"
        "<p class=dim>Each card is one name from the script, with "
        "frames at the start of that character's lines: an in-engine scene shows the dialogue box with the name "
        f"there, so you can match a face to a name.</p><div class=speaker-cards>{spk}</div></details></div>"
        "<dialog id=lightbox aria-label='Enlarged frame'><img alt=''>"
        "<video controls preload=none hidden></video><p class=dim></p>"
        "<p><button type=button class=play>Play with sound</button> "
        "<button type=button class=close>Close</button></p></dialog>"
    )  # fmt: skip
    # built as every other rail (final review M6): To do, Shortcuts, then How this page works folded
    rail = (
        rail_section("To do", todo_list(todo))
        + rail_section(
            "Shortcuts",
            f"<p><span class=nowrap>{kbd('←')} {kbd('→')}</span> move between characters. "
            f"<span class=nowrap>{kbd('/')}</span> finds a character. "
            f"<span class=nowrap>{kbd('Ctrl+S')}</span> saves the card you are "
            f"in <span class=nowrap>({kbd('Cmd+S')} on a Mac)</span>.</p>",
        )
        + fold("How this page works", f"<p>{intro}{last}</p><p>{how}</p><p>{BIBLE_LOCK}</p>{ack}")
    )
    version = st.draft.get("prompt_version") or st.draft.get("model") or ""
    body = frame(
        kicker=f"Chapter {chapter}",
        title="Story bible",
        status=("ok", "confirmed") if st.confirmed else ("todo", status),
        summary=" · ".join(x for x in (str(version), f"drafted {drafted}" if drafted else "") if x),
        work=body,
        rail=rail,
    )
    return _page(
        f"{chapter} bible", body, crumb=esc(chapter), scripts=("bible-plan.js", "bible.js")
    )


# ---- the names page (ADR 0070): when the player first knows each name, decided once for the whole game ----

NAMES_HOW = (
    "<p>A <b>name</b> is hidden from descriptions until the line you pick. A <b>label</b> (&ldquo;Guard&rdquo;) is "
    "shown from the start.</p><p>Until the reveal, descriptions use the text box's words instead.</p>"
    "<p>A name waiting for later lines stays hidden everywhere, and comes back to the card when a newly loaded "
    "script says it as a name.</p>"
    "<p>For chapters with no scenes yet the order comes from the event ids, so it is marked approximate.</p>"
)
NAMES_FILTERS = (("all", "All"), ("names", "Names"), ("labels", "Labels"), ("waiting", "Waiting"),
                 ("look", "Needs a look"))  # fmt: skip
NAMES_COLUMNS = ("Name", "Kind", "Before the reveal", "Usable from", "")


def _filter_counts(rows: list[dict]) -> dict[str, int]:
    """Each table filter's row count (ADR 0088): the same rules as NamesPlan.filterRows."""
    return {"all": len(rows), "names": sum(r["kind"] == "name" for r in rows),
            "labels": sum(r["kind"] == "role" for r in rows),
            "waiting": sum(r["group"] == "waiting" for r in rows),
            "look": sum(r["group"] == "check" for r in rows)}  # fmt: skip


PROTAGONIST_FIXED = "the protagonist's forms are fixed: "


def _nc():
    """namecands (and through it bible), imported when a names page is built: they import chapter and listen, which
    import this module."""
    from . import namecands

    return namecands


def _marked(text: str, hits: list[str]) -> str:
    """The line as text, with each whole-word hit of the name or a form in <mark> (the guards' matcher)."""
    if not hits:
        return esc(text)
    words = sorted(set(hits), key=len, reverse=True)  # "Wren Halloway" before "Wren"
    pat = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), re.IGNORECASE)
    out, i = [], 0
    for m in pat.finditer(text):
        out += [esc(text[i : m.start()]), f"<mark>{esc(m.group(0))}</mark>"]
        i = m.end()
    return "".join(out) + esc(text[i:])


def _moment(row: dict, m: dict, *, picked: dict | None, group: str) -> str:
    """One candidate line as a radio row. `picked`: the candidate to check, or None: the card and the table pick
    nothing for you (ADR 0088). `group`: the radio group's name."""
    c = m["cand"]
    on = picked is not None and (picked["kind"], picked["index"]) == (c["kind"], c["index"])
    what = "Someone says the name"
    if c["kind"] == "first":
        what = "Their first line"
    elif m["also_first"]:
        what = "Their first line, where the name is said"
    approx = " " + pill("plain", "approximate") if c["approximate"] else ""
    at = _nc().at_label(c["chapter"], c["scene"], c["event"], c["t"])
    if c["scene"] and c["t"] is not None:
        end = "" if c["end"] is None else f"{c['end']:.3f}"
        when = at
        fr = (
            f"<div class=fr><img loading=lazy src='{esc(_nc().bible.frame_url(c['scene'], c['t']))}' "
            f"alt='{esc(when)}' width=208 height=117><div class=frow><span>{esc(when)}</span>"
            f"<button type=button class=play data-scene='{esc(c['scene'])}' data-t='{c['t']:.3f}' "
            f"data-end='{end}' aria-label='Play {esc(when)}'>Play</button></div></div>"
        )
    elif c["scene"]:
        fr = "<div class=nofr>no frame<br>this line has no time yet</div>"
    else:
        fr = "<div class=nofr>not captured yet<br>no frame</div>"
    ctx = "".join(
        f"<li><span class=who>{esc(who or '(nobody)')}:</span> &ldquo;{esc(x['text'])}&rdquo;</li>"
        for x, who in zip(c["context"], m["context_who"], strict=True)
    )
    ctx += (
        f"<li class=hit><span class=who>{esc(m['who'] or '(nobody)')}:</span> "
        f"&ldquo;{_marked(c['text'], c['hits'])}&rdquo;</li>"
    )
    return (
        f"<label class='cand{' sel' if on else ''}'><input type=radio name='{esc(group)}' "
        f"data-kind='{esc(c['kind'])}' data-index='{c['index']}' data-event='{esc(c['event'])}' "
        f"data-order='{c['order']}' data-approximate='{'true' if c['approximate'] else 'false'}' "
        f"data-chapter='{esc(c['chapter'] or '')}'{' checked' if on else ''}>{fr}"
        f"<div><div class=what>{esc(what)}{approx}</div><div class=where>{esc(at)}</div>"
        f"<ul class=ctx>{ctx}</ul></div></label>"
    )


def _token(row: dict) -> str:
    """The protagonist's token, for the fixed-forms hint ("" for anyone else)."""
    return next(
        (t for t in (row["speaker"], row["box"].strip()) if t in pass2rules.TOKEN_FALLBACKS), ""
    )


def _shared_notes(row: dict) -> str:
    """A form shared with another speaker: red until marked shared on purpose (ADR 0070), with its checkbox."""
    return "".join(
        f"<p class=prob>&ldquo;{esc(f)}&rdquo; is also a form of {esc(', '.join(row['shared_with'][f]))}. "
        f"<label class=check><input type=checkbox class=shared-ok data-form='{esc(f)}'> shared on purpose</label></p>"
        for f in row["shared"]
    ) + "".join(
        f"<p class=hint>&ldquo;{esc(f)}&rdquo; is also a form of {esc(', '.join(row['shared_with'][f]))}. "
        f"<label class=check><input type=checkbox class=shared-ok data-form='{esc(f)}' checked> shared on purpose"
        "</label></p>"
        for f in row["shared_ok"]
    )  # fmt: skip


def _decide_link(row: dict) -> str:
    return f"<a href='/names?decide={quote(row['id'])}#card'>decide it in the card</a>"


def _note(row: dict, card_id: str | None) -> str:
    """The table's last column (ADR 0088): why a row needs a look, or where a name to decide is decided."""
    if row["group"] == "check":
        return f"{pill('todo', 'needs a look')}<span class=why>{esc(row['check'])}</span>"
    if row["group"] == "card":
        return (
            "<span class=why>in the card above</span>"
            if row["id"] == card_id
            else _decide_link(row)
        )
    if row["not_in_table"]:
        return "<span class=why>not in the table</span>"
    return ""


def _kind_cell(row: dict) -> str:
    out = "label" if row["kind"] == "role" else "name"
    if row["token"]:
        out += " <small>protagonist</small>"
    if row["shared"]:
        out += " " + pill("bad", "shared form")
    return out


def _capital_only(row: dict) -> str:
    """ADR 0086's exact-case box with its evidence (step 2's count), or why it is off, beside it."""
    lc, ex = row["lowercase"], row["exact_case"]
    if row["token"]:
        off, why = True, "The protagonist's name is matched in any case."
    elif lc["count"]:
        off = False
        why = (
            f"&ldquo;{esc(lc['word'])}&rdquo; turns up in {count(lc['count'], 'line')} of the loaded script, e.g. "
            f"&ldquo;{esc(lc['example'])}&rdquo;."
        )
    elif ex:
        off, why = False, "No other spelling is in the loaded script now (0 lines)."
    else:
        off = True
        why = f"Not needed: &ldquo;{esc(row['name'].lower())}&rdquo; is not an everyday word in the script (0 lines)."
    # off: the reason is linked (rule 3, ADR 0091); on, the line is the evidence and stays part of the label
    rid = f"{row['id']}-exact-why"
    lock = f" aria-describedby='{rid}' disabled" if off else ""
    return (
        "<span class=lbl>Capital only</span><div><label class=check><input type=checkbox class=exact-case"
        f"{' checked' if ex else ''}{lock}> <span class=reason id='{rid}'>{why}</span></label></div>"
    )


def _usable_cell(row: dict) -> str:
    """Usable from, with its actions: decide in the card, choose a line (the step 4 list, inline), Decide now for a
    waiting name, back to undecided for a decided one."""
    rid, links, choose = row["id"], [], ""
    if row["kind"] == "name":
        if row["group"] == "card":
            links.append(_decide_link(row))
        if row["moments"]:
            label = "choose a line" if row["unset"] else "choose another line"
            links.append(
                f"<button type=button class='linkish choose' aria-expanded=false aria-controls='{rid}-c'>{label}"
                "</button>"
            )
            more = row["cands"]["said_more"]
            cands = "".join(
                _moment(row, m, picked=None, group=f"pick-{rid}") for m in row["moments"]
            )
            choose = (
                f"<div id='{rid}-c' class=choose hidden><div class=cands role=radiogroup aria-label=Lines>{cands}"
                f"</div><p class=more data-more={more}{'' if more else ' hidden'}>"
                f"{count(more, 'more moment')} where the name is said</p></div>"
            )
        if row["group"] == "waiting":
            links.append("<button type=button class='btn unwait'>Decide now</button>")
        elif not row["unset"]:
            links.append(
                "<button type=button class='linkish undecide' aria-pressed=false>back to undecided</button>"
            )
    tail = " &middot; ".join([f"<span class=now-when>{esc(row['usable'])}</span>", *links])
    return f"<span class=lbl>Usable from</span><div class=val>{tail}{choose}</div>"


def _row_detail(row: dict) -> str:
    """An opened row (ADR 0088): every field with its label, always shown, and one Save with its count of changes."""
    rid, name = row["id"], esc(row["name"])
    if row["token"]:
        kind = "Name (the protagonist): hidden until the line below"
    elif row["kind"] == "name":
        kind = (
            "Name: hidden until the line below &middot; <button type=button class='linkish to-kind' data-kind=role>"
            "make it a label</button>"
        )
    else:
        kind = (
            "Label: shown from the start &middot; <button type=button class='linkish to-kind' data-kind=name>"
            "make it a name</button>"
        )
    ro = " readonly" if row["token"] else ""
    fixed = f"<p class=hint>{esc(PROTAGONIST_FIXED + _token(row))}</p>" if row["token"] else ""
    keep = (
        "<button type=button class='btn keep-moment'>Looks right: keep it</button>"
        if row["check"]
        else ""
    )
    return (
        f"<div class=detail hidden id='{rid}-d'><div class=fields>"
        f"<span class=lbl>Kind</span><span class=val>{kind}</span>"
        f"<label for='box-{rid}'>Before the reveal</label><div><input id='box-{rid}' class=box maxlength=200 "
        f"value='{esc(row['box'])}'{ro}><p class='hint changed' hidden></p>{fixed}</div>"
        f"<label for='forms-{rid}'>Other spellings</label><div><textarea id='forms-{rid}' class=forms rows=2{ro}>"
        f"{esc(chr(10).join(row['forms']))}</textarea><p class=hint>One per line. &ldquo;{name}'s&rdquo; and "
        f"&ldquo;{name},&rdquo; are already covered.</p>{_shared_notes(row)}</div>"
        f"{_capital_only(row)}{_usable_cell(row)}</div>"
        f"<div class=decide><button type=button class='btn p save-edit' aria-describedby='{rid}-save-why' disabled>"
        f"Save changes</button><span class=reason id='{rid}-save-why'>No changes</span>"
        f"<span class=dirty hidden>Not saved</span><span class=grow></span>{keep}</div></div>"
    )


def _names_row(row: dict, captured: set[str], card_id: str | None) -> str:
    rid = row["id"]
    search = "\n".join([row["speaker"], row["name"], *row["forms"]]).lower()
    aa = "<abbr class=aa title='Matched with a capital only'>Aa</abbr>" if row["exact_case"] else ""
    before = "-" if row["kind"] == "role" else esc(row["box"])
    when = "<span class='when und'>" if row["group"] == "card" else "<span class=when>"
    return (
        f"<article class=nrow id='{rid}' data-speaker='{esc(row['speaker'])}' data-group='{esc(row['group'])}' "
        f"data-kind='{esc(row['kind'])}' data-chapters='{esc(' '.join(row['chapters']))}' "
        f"data-search='{esc(search)}' data-captured={1 if captured & set(row['chapters']) else 0} "
        f"data-unset={1 if row['unset'] else 0} data-known='{esc(json.dumps(row['known_from']))}' "
        f"data-reveal='{esc(row['reveal_chapter'] or '')}'>"
        f"<div class=rsum><span class=nm><button type=button class=open-row aria-expanded=false "
        f"aria-controls='{rid}-d'>{esc(row['name'])}</button>{aa}</span><span class=kd>{_kind_cell(row)}</span>"
        f"<span class=box>{before}</span>{when}{esc(row['usable'])}</span>"
        f"<span class=nnote>{_note(row, card_id)}</span></div>{_row_detail(row)}</article>"
    )


# ---- the card (ADR 0088): the next name to decide, one question at a time ----

CARD_STEPS = {"kind": (1, "Name or label"), "case": (2, "Everyday word"), "box": (3, "Box text"),
              "when": (4, "From which line")}  # fmt: skip
BACK = "<button type=button class='linkish back'>&larr; Back</button>"


def card_steps(row: dict) -> list[str]:
    """The card's steps for a row, in order. The protagonist is always a name with a fixed box and any-case matching,
    so only step 4 is asked; step 2 only when another spelling of the name occurs in the loaded script."""
    if row["token"]:
        return ["when"]
    return ["kind", *(["case"] if row["lowercase"]["count"] else []), "box", "when"]


def _card_pick(rows: list[dict], want: str | None) -> tuple[list[dict], int]:
    """The card's names, next first, and the index of the one shown: `want` (?decide=) when it is on the card."""
    card = _nc().card_rows(rows)
    return card, next((n for n, r in enumerate(card) if r["id"] == want), 0)


def _answers(*buttons: tuple[str, str, bool]) -> str:
    """Step 4's actions (data-answer, label HTML, lit): each one posts; the lit one is the step's primary."""
    out = "".join(
        f"<button type=button class='btn ans{' p' if lit else ''}' data-answer={a}>{label}</button>"
        for a, label, lit in buttons
    )
    return f"<div class=acts>{out}</div>"


def _seg(label: str, *buttons: tuple[str, str, bool]) -> str:
    """A step's answers as one segmented choice (ADR 0093 Names 1): the row's current value pressed, and marked saved:
    it comes from the names record, never a pre-selection (ADR 0091 rule 4)."""
    out = "".join(
        f"<button type=button class=ans data-answer={a} aria-pressed={'true' if on else 'false'}"
        f"{' data-saved' if on else ''}>{text}</button>"
        for a, text, on in buttons
    )
    return f"<div class=seg role=group aria-label='{esc(label)}' data-decision>{out}</div>"


def _card_step(row: dict, step: str) -> str:
    """One step of the card (spec "The card"); every value from the record or the table goes through esc()."""
    name, box = esc(row["name"]), esc(row["box"])
    q = f"<p class=q id=card-q-{step} tabindex=-1>"
    nav = f"<p class=nav>{BACK}</p>"
    if step == "kind":
        why = (
            f"the text box shows &ldquo;{box}&rdquo; from their first line, and no line in the loaded script calls "
            "them by it."
            if row["proposed_role"]
            else "names stay hidden until a line reveals them; labels are shown from the start."
        )
        return (
            f"{q}Is &ldquo;{name}&rdquo; one person's name, or a label anyone could have?</p>"
            f"<p class=why>Why we ask: {why}</p>"
            + _seg("Name or label", ("name", "A name: hide it until it's revealed", row["kind"] == "name"),
                   ("role", "A label: show it from the start", row["kind"] == "role"))
        )  # fmt: skip
    if step == "case":
        lc = row["lowercase"]
        word = esc(lc["word"])
        lower = " in lowercase" if lc["word"] == lc["word"].lower() else ""
        # exact_case is stored only when true (absent is false): "No" is a saved answer only on a decided name, and
        # a row without the key has no answer to show, so neither option is pressed (ADR 0091 rule 4)
        ex = row.get("exact_case")
        no_saved = ex is False and not row.get("unset")
        return (
            f"{q}&ldquo;{word}&rdquo; is also an everyday word. Treat only &ldquo;{name}&rdquo; with a capital as "
            "their name?</p>"
            f"<p class=why>Why we ask: &ldquo;{word}&rdquo; turns up{lower} in <b>{count(lc['count'], 'line')}</b> "
            f"of the loaded script, e.g. &ldquo;{esc(lc['example'])}&rdquo;. With yes, &ldquo;{word}&rdquo; stays "
            f"free to use, but a sentence that starts &ldquo;{name} &hellip;&rdquo; is still checked.</p>"
            + _seg("Capital only", ("yes", f"Yes, capital &ldquo;{name}&rdquo; only", ex is True),
                   ("no", "No, any spelling", no_saved))
            + nav
        )  # fmt: skip
    if step == "box":
        return (
            "<label for=card-box class=q id=card-q-box tabindex=-1>Until then, what does the text box call them?"
            "</label><p class=why>Descriptions use these words before the reveal. Filled in from the script; change "
            "it if the game shows something else.</p>"
            f"<input id=card-box class=field maxlength=200 value='{box}'>"
            f"<div class=acts><button type=button class='btn p ans' data-answer=box>Keep &ldquo;{box}&rdquo;</button>"
            "<span class=reason id=card-box-why hidden></span></div>" + nav
        )
    moments = "".join(_moment(row, m, picked=None, group="card-pick") for m in row["moments"])
    if moments:
        lines = (
            "<p class=why>Lines where someone says it as a name, or their first line, earliest first. None is "
            f"picked for you.</p><div class=cands role=radiogroup aria-label=Lines>{moments}</div>"
            "<div class='acts first'><button type=button class='btn p ans from' data-answer=pick disabled>From this "
            "line</button><span class=reason>Pick a line above first.</span></div>"
            + _answers(
                ("wait", "Not in the lines loaded yet", False),
                ("never", "Never: never named", False),
            )
        )
    else:
        lines = (
            f"<p class=none>No line in the loaded script says &ldquo;{name}&rdquo; as a name yet.</p>"
            + _answers(
                ("wait", "Not in the lines loaded yet", True),
                ("never", "Never: never named", False),
            )
            + "<p class=reason>&ldquo;Not in the lines loaded yet&rdquo; keeps them hidden everywhere. They come "
            "back here when a new script says their name.</p>"
        )
    fixed = (
        f"<p class=reason>{esc(PROTAGONIST_FIXED + _token(row))}; the name is matched in any case.</p>"
        if row["token"] else ""
    )  # fmt: skip
    links, spell = [], ""
    if not row["token"]:
        links.append(
            "<button type=button class=linkish data-open=card-forms aria-expanded=false aria-controls=card-forms>"
            "Other spellings&hellip;</button>"
        )
        spell = (
            "<div id=card-forms class=spellings hidden><label for=card-forms-t>Other spellings, one per line</label>"
            f"<textarea id=card-forms-t class=field rows=3>{esc(chr(10).join(row['forms']))}</textarea>"
            f"{_shared_notes(row)}<div class=acts><button type=button class='btn ans' data-answer=forms>Save "
            "spellings</button></div></div>"
        )
    if len(card_steps(row)) > 1:
        links.append(BACK)
    nav = f"<p class=nav>{' &middot; '.join(links)}</p>" if links else ""
    return f"{q}From which line may descriptions use &ldquo;{name}&rdquo;?</p>{fixed}{lines}{nav}{spell}"


def names_card(rows: list[dict], want: str | None) -> str:
    """The card (ADR 0088): the next name to decide, all its steps in the page and names.js showing one. With nothing
    to decide, one line, and a link to the names waiting for later lines when there are any."""
    card, i = _card_pick(rows, want)
    if not card:
        waiting = sum(r["group"] == "waiting" for r in rows)
        link = (
            f"<a href='/names?filter=waiting#names-list'>{count(waiting, 'name')} waiting for later lines</a>"
            if waiting else ""
        )  # fmt: skip
        return (
            f"<section id=card class='ncard none-left' aria-label='To decide'>{pill('ok', 'done')}"
            f"<span class=none-t>Nothing to decide.</span>{link}</section>"
        )
    row = card[i]
    steps = card_steps(row)
    marks = "".join(f"<li data-step={s}>{CARD_STEPS[s][0]} {CARD_STEPS[s][1]}</li>" for s in steps)
    back = ""
    if row["returned"]:
        n = len(row["cands"]["said"]) + row["cands"]["said_more"]
        back = (
            f"<p class=returned>Back from waiting: {count(n, 'line')} in the loaded script now "
            f"say{'s' if n == 1 else ''} &ldquo;{esc(row['name'])}&rdquo; as a name.</p>"
        )
    body = "".join(
        f"<div class=step data-step={s}{'' if s == steps[0] else ' hidden'}>{_card_step(row, s)}</div>"
        for s in steps
    )
    return (
        f"<section id=card class=ncard aria-labelledby=card-name data-id='{esc(row['id'])}' "
        f"data-card-speaker='{esc(row['speaker'])}' data-box='{esc(row['box'])}' "
        f"data-forms='{esc(json.dumps(row['forms']))}' data-exact={1 if row['exact_case'] else 0} "
        f"data-kind='{esc(row['kind'])}' data-steps='{' '.join(steps)}'>"
        f"<div class=card-head><p class=kick>To decide &middot; {i + 1} of {len(card)}</p>"
        f"<ol class=steps aria-label=Steps>{marks}</ol></div>"
        f"<h2 id=card-name class=card-name>{esc(row['name'])}</h2>{back}{body}</section>"
    )


def _names_rail(model: dict) -> str:
    rows, views, captured = model["rows"], model["views"], model["captured"]
    card = _nc().card_rows(rows)
    look = sum(r["group"] == "check" for r in rows)
    todo = []
    if card:
        todo.append(("#card", "To decide", str(len(card))))
    if look:
        todo.append(("/names?filter=look", "Need a look", str(look)))
    rail = rail_section("To do", todo_list(todo))
    shared: dict[str, tuple[str, list[dict]]] = {}
    for r in rows:
        for f in r["shared"]:
            shared.setdefault(f.casefold(), (f, []))[1].append(r)
    if shared:
        items = "".join(
            f"<li class=bad><a href='#{esc(rs[0]['id'])}' class=bad><span>Form &ldquo;{esc(f)}&rdquo; on "
            f"{len(rs)} speakers</span><span class=n>{len(rs)}</span></a></li>"
            for f, rs in shared.values()
        )
        rail += rail_section("Problems", f"<ul class=todo>{items}</ul>")
    files = ""
    for ch in captured:
        v = views[ch]
        if (
            not v.on_disk
        ):  # the file differs from the computed view (review I2): the banner's Rewrite heals it
            href, mark = "#names-problem", pill("bad", "out of date: Rewrite")
        elif v.why == "written":
            href, mark = "#names-list", pill("ok", "written")
        elif v.waiting:
            href = f"/names?filter=undecided&chapter={quote(ch)}"
            mark = pill("todo", f"waits for {len(v.waiting)}")
        else:
            href, mark = "#names-list", pill("bad", v.why)
        files += f"<li><a href='{esc(href)}'><span>{esc(ch)} names.json</span>{mark}</a></li>"
    last = model.get("last")
    if last is not None:
        said = esc(model.get("last_text") or "")
        rail += rail_section(
            "Last change",
            f"<p class=hint>{said} <button type=button class=btn id=names-undo data-id='{last.id}' "
            f"data-said='{said}'>Undo</button></p>",
        )
    if files:
        rail += fold(
            "Chapter files",
            f"<ul class='todo files'>{files}</ul><p class=hint>Only captured chapters get a file. A moved moment "
            "makes their pass 2 drafts stale.</p>",
        )
    rail += fold(
        "Settings",
        "<p><label for=per-kind>Candidates per kind</label><select id=per-kind>"
        "<option value=3>3</option><option value=5>5</option></select></p>"
        "<p><label class=check><input type=checkbox id=hide-uncaptured> Hide chapters not captured yet</label></p>",
    )
    return rail


def names_page(model: dict) -> str:
    """GET /names (ADR 0070) in the ADR 0083 frame. model: rows (namecands.page_rows), based_on, views (captured
    chapter -> names.View), counts, chapters_total, captured (sorted ids), last (the latest live non-migration log
    row or None) and last_text, migrated, has_table, decide (a row id from ?decide=, or None). Every value from the record or the table goes through esc()."""
    scripts = ("bible-plan.js", "names-plan.js", "names.js")
    if not model.get("migrated"):
        body = frame(
            kicker="Whole game",
            title="Names",
            status=("bad", "not migrated"),
            summary="no names record yet",
            work=(
                "<p>Run <code>fleet-review names-migrate --data &hellip; --chapter ch1 --table &hellip;</code> once: "
                "it moves ch1's hand-written names.json into the game-wide record this page edits.</p>"
            ),
        )
        return _page("Names", body, crumb="names")
    if not model.get("has_table"):
        body = frame(
            kicker="Whole game",
            title="Names",
            status=("plain", "read only"),
            summary="no script table",
            work=(
                "<p>This page needs the script table: its candidates and who talks where come from it. Restart with "
                "<code>fleet-review serve --data &hellip; --table &hellip;</code>.</p>"
            ),
        )
        return _page("Names", body, crumb="names")
    if model.get("unreadable"):
        body = frame(
            kicker="Whole game",
            title="Names",
            status=("bad", "table unreadable"),
            summary="no script table",
            work=f"<p>The script table can't be read: {esc(model['unreadable'])}</p>",
        )
        return _page("Names", body, crumb="names")
    rows, captured, counts = model["rows"], model["captured"], model["counts"]
    cap = set(captured)
    card, i = _card_pick(rows, model.get("decide"))
    card_id = card[i]["id"] if card else None
    listing = "".join(_names_row(r, cap, card_id) for r in rows)
    n = _filter_counts(rows)
    segs = "".join(
        f"<button type=button data-filter={k} aria-pressed={'true' if k == 'all' else 'false'}>{t} "
        f"<span class=n>{n[k]}</span></button>"
        for k, t in NAMES_FILTERS
    )
    chapters = sorted({c for r in rows for c in r["chapters"]}, key=_nc().chapter_order)
    revealed = sorted(
        {r["reveal_chapter"] for r in rows if r["reveal_chapter"]}, key=_nc().chapter_order
    )
    opts = "".join(f"<option value='{esc(c)}'>Talks in {esc(c)}</option>" for c in chapters)
    opts += "".join(
        f"<option value='reveal:{esc(c)}'>Revealed in {esc(c)}</option>" for c in revealed
    )
    # a chapter file that differs from what the log and the borders give (review I2): shown from the start, with the
    # one action that heals it; otherwise the banner waits for a failed save
    stale = [ch for ch in captured if not model["views"][ch].on_disk]
    if stale:
        problem = (
            f"<div id=names-problem class='note conflict' role=alert><p>Out of date: the names.json of "
            f"{esc(', '.join(stale))} no longer matches the names record and the scene borders. Rewrite the files "
            "before pass 2 reads them.</p><button type=button class=btn id=names-rewrite "
            f"data-based-on='{esc(model['based_on'])}'>Rewrite the files</button></div>"
        )
    else:
        problem = (
            "<div id=names-problem class='note conflict' role=alert hidden><p></p>"
            "<button type=button class=btn id=names-rewrite hidden>Rewrite the files</button></div>"
        )
    work = (
        problem
        + names_card(rows, model.get("decide"))
        + (
            "<div class=filters><input type=search id=names-search placeholder='Find a name' aria-label='Find a name'>"
            f"<div class=seg role=group aria-label=Show>{segs}</div>"
            f"<select id=names-chapter aria-label=Chapter><option value=''>Any chapter</option>{opts}</select></div>"
            "<div class=nhead aria-hidden=true>"
            + "".join(f"<span>{c}</span>" for c in NAMES_COLUMNS)
            + "</div>"
            f"<div id=names-list data-based-on='{esc(model['based_on'])}' class=list>{listing}</div>"
            "<p id=names-none class=hint hidden>No name matches these filters.</p>"
            "<dialog id=lightbox aria-label='Play the line'><video controls preload=none></video>"
            "<p class=dim></p><p><button type=button class=close>Close</button></p></dialog>"
        )
    )
    shown = model.get("shown") or {}
    waiting = next(
        ((ch, model["views"][ch].waiting) for ch in captured if model["views"][ch].waiting), None
    )
    why = ""
    if waiting:  # the chapter file that waits: the one reason pass 2 refuses that chapter
        ch, who = waiting
        named = ", ".join(
            shown.get(s, s) for s in who
        )  # the protagonist by its stand-in (review M1)
        why = f"{ch}'s names.json waits for {len(who)} of them: {named}"
    bits = [count(counts["check"], "needs a look", "need a look")] if counts["check"] else []
    if counts["waiting"]:
        bits.append(f"{counts['waiting']} waiting for later lines")
    summary = " · ".join(bits)
    body = frame(
        kicker="Whole game",
        title="Names",
        status=("todo", f"{counts['card']} to decide")
        if counts["card"]
        else ("ok", "nothing to decide"),
        summary=summary,
        primary_why=why,
        work=work,
        rail=_names_rail(model),
        how=NAMES_HOW,
    )
    return _page("Names", body, crumb="names", scripts=scripts)
