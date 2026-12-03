"""Server-rendered HTML (spec section 3). Every value from a file or the database goes through esc()."""

import hashlib
import json
from functools import cache
from html import escape as esc
from importlib import resources

from .state import CardState, QueueItem, SceneView
from .store import Correction


@cache
def script() -> str:
    return (
        resources.files("fleet_review").joinpath("static", "review.js").read_text(encoding="utf-8")
    )


def script_url() -> str:
    """The script's URL carries its content hash, so a changed script is never served from cache."""
    return "/static/review.js?v=" + hashlib.sha256(script().encode()).hexdigest()[:12]


WINDOW = 30.0
WIDE = 50.0
TIMES = ("day", "night", "dusk-dawn", "indoors", "unclear")

STYLE = """<style>
body{font-family:system-ui,sans-serif;max-width:1100px;margin:1rem auto;padding:0 1rem}
video{width:100%;background:#000} .row{display:flex;gap:.5rem;align-items:center;margin:.4rem 0}
input[type=range]{flex:1} .ticks{position:relative;height:10px} .tick{position:absolute;width:2px;height:10px;
background:#888} .tick.evt{background:#c60} .reason{color:#555} textarea{width:100%} .card img{height:90px}
</style>"""


def _page(title: str, body: str) -> str:
    return (
        f"<!doctype html><html><head><meta charset=utf-8><title>{esc(title)}</title>{STYLE}</head>"
        f"<body><p><a href='/'>Queue</a> · <a href='/next'>Next</a></p>{body}"
        f"<script src='{script_url()}'></script></body></html>"
    )


def queue_page(items: list[QueueItem]) -> str:
    if not items:
        return _page("Review queue", "<h1>Nothing to review</h1>")
    rows = "".join(
        f"<li><a href='/scene/{esc(i.scene)}#{esc(i.panel)}'>{esc(i.scene)} · {esc(i.panel)}</a> "
        f"<span class=reason>{esc(i.reason)}</span></li>"
        for i in items
    )
    return _page(
        "Review queue",
        f"<h1>Review queue ({len(items)})</h1><ol>{rows}</ol><p><a href='/next'>Next</a></p>",
    )


def window(view: SceneView, widen: bool) -> tuple[float, float]:
    """Anchored on the machine borders, so a saved border visibly sits away from where it started
    (and the cached preview is reused); grows only to keep a border moved outward on the slider."""
    pad = WIDE if widen else WINDOW
    s = view.borders
    lo = min(s.start, view.start.value)
    hi = max(s.end, view.end.value)
    return max(0.0, lo - pad), hi + pad


def scene_page(view: SceneView, card: CardState | None, widen: bool) -> str:
    s = view.borders
    lo, hi = window(view, widen)
    ticks = [{"t": t, "kind": "cut"} for t in s.cuts] + [
        {"t": e["t"], "kind": e.get("code", "evt")} for e in s.events if "t" in e
    ]
    notes = []
    if view.conflict:
        notes.append(f"<p><b>Conflict:</b> {esc(view.conflict)}</p>")
    if view.stale:
        notes.append("<p><b>Stale:</b> the machine borders changed since your last correction.</p>")
    borders = (
        f"<section id=borders data-scene='{esc(s.scene)}' data-start='{view.start.value:.3f}' "
        f"data-end='{view.end.value:.3f}' data-from='{lo:.3f}' data-to='{hi:.3f}' "
        f"data-ticks='{esc(json.dumps(ticks))}'>"
        f"<h2>Borders · {esc(s.scene)} ({esc(s.event)})</h2>{''.join(notes)}"
        f"<p class=reason>start: {esc(view.start.origin)} · end: {esc(view.end.origin)} · "
        f"confidence {esc(s.confidence)}</p>"
        f"<p><b id=playhead>frame -</b></p>"
        f"<video id=video controls preload=auto "
        f"src='/media/{esc(s.scene)}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        f"<div class=ticks id=ticks></div>"
        f"<div class=row>Start <input type=range id=start> <span id=start-label></span>"
        f"<button data-goto=start>Go to saved start</button>"
        f"<button data-set=start>Set start here</button></div>"
        f"<div class=row>End <input type=range id=end> <span id=end-label></span>"
        f"<button data-goto=end>Go to saved end</button>"
        f"<button data-set=end>Set end here</button></div>"
        f"<p class=reason>Keys: <kbd>,</kbd> <kbd>.</kbd> step the video one frame; "
        f"the Set buttons put a border at the video's time.</p>"
        f"<div class=row><label><input type=checkbox id=snap checked> Snap to ticks</label>"
        f"<a href='/scene/{esc(s.scene)}?widen=1'>Widen to ±{WIDE:.0f} s</a></div>"
        f"<div class=row><button id=confirm>Looks right</button><button id=save>Save</button>"
        f"<a href='/next'>Skip</a> <span id=status></span></div></section>"
    )
    return _page(
        s.scene,
        borders
        + (_card(s.scene, card) if card else "")
        + f"<p><a href='/history/{esc(s.scene)}'>History</a></p>",
    )


def _card(scene: str, cs: CardState) -> str:
    if cs.blocked:
        return "<section id=card><h2>Scene card</h2><p>Confirm the borders first.</p></section>"
    c = cs.card
    frames = "".join(
        f"<img src='/media/{esc(scene)}/frame?t={t:.3f}' alt='frame at {t:.1f} s'>"
        for t in cs.draft.frame_times
    )
    times = "".join(
        f"<option{' selected' if t == c['time_of_day'] else ''}>{t}</option>" for t in TIMES
    )
    people = "".join(
        f"<div class=row><b>{esc(p['label'])}</b><textarea class=person rows=2>"
        f"{esc(p['appearance'])}</textarea></div>"
        for p in c["recurring_people"]
    )
    objects = esc("\n".join(c["recurring_objects"]))
    stale = "<p><b>Stale:</b> the draft changed since your correction.</p>" if cs.stale else ""
    return (
        f"<section id=card class=card data-scene='{esc(scene)}'><h2>Scene card</h2>{stale}"
        f"<div>{frames}</div><label>Time of day <select id=time_of_day>{times}</select></label>"
        f"<label>Setting<textarea id=setting rows=2>{esc(c['setting'])}</textarea></label>"
        f"<label>Lighting<textarea id=lighting rows=2>{esc(c['lighting'])}</textarea></label>"
        f"<h3>Recurring people</h3><div id=people>{people}</div>"
        f"<button id=add-person>Add a person</button>"
        f"<label>Recurring objects (one per line)<textarea id=objects rows=3>{objects}</textarea></label>"
        f"<div class=row><button id=card-accept>Accept as is</button><button id=card-save>Save</button>"
        f"<span id=card-status></span></div></section>"
    )


def history_page(scene: str, corrections: list[Correction]) -> str:
    """Newest first. Revert is offered only on the correction each target currently uses (the
    latest one not reverted, as Store.effective); a reverted row says which revert undid it."""
    reverted_by = {c.supersedes: c.id for c in corrections if c.kind == "revert"}
    in_effect: dict[str, int] = {}
    for c in sorted(corrections, key=lambda c: c.id):
        if c.kind != "revert" and c.id not in reverted_by:
            in_effect[c.target] = c.id
    live = set(in_effect.values())

    def action(c: Correction) -> str:
        if c.id in live:
            return f"<b>in effect</b> <button data-revert='{c.id}'>Revert</button>"
        if c.id in reverted_by:
            return f"reverted by #{reverted_by[c.id]}"
        return ""

    rows = "".join(
        f"<tr><td>{c.id}</td><td>{esc(c.made_at)}</td><td>{esc(c.target)}</td><td>{esc(c.kind)}</td>"
        f"<td>{esc(json.dumps(c.value))[:200]}</td><td>{esc(c.reason or '')}</td>"
        f"<td>{action(c)}</td></tr>"
        for c in sorted(corrections, key=lambda c: c.id, reverse=True)
    )
    return _page(
        f"History {scene}",
        f"<h1>History · {esc(scene)}</h1><table><tr><th>#</th><th>when</th><th>target</th>"
        f"<th>kind</th><th>value</th><th>reason</th><th></th></tr>{rows}</table>",
    )
