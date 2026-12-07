"""The /styleguide inventory (ADR 0091; spec docs/superpowers/specs/2026-12-07-design-system-design.md): every
canonical component in every state it has, light and dark side by side, built with the pages' own helpers and
review.css, and the open drift cases (DRIFT) beside their canonical replacement. Registered only by
`fleet-review demo` (create_app's `styleguide` flag). Every sample text is invented.

Markup contract with review/tools/design-check.mjs: samples sit in [data-sg-sample]; the element measured carries
data-sg-measure; the light column's rest samples sit in [data-canon] (the canonical size of their kind); decision
groups carry data-decision; DRIFT is JSON in script#sg-drift."""

import json
from dataclasses import dataclass
from html import escape as esc
from itertools import count

from . import pages

RULES = ("size", "colour", "primary", "disabled", "preselect", "motion", "contrast")
SECTIONS = (
    "Buttons",
    "Pills",
    "Fields",
    "Rows, cards and callouts",
    "Headings and labels",
    "Toast and inline status",
)
FORCED = ("hover", "focus", "active")
# a plain 160x90 frame for the image-button sample (a real thumbnail is an <img>, never text inside the button)
_FRAME = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='90'%3E%3Crect width='160' height='90' fill='%23555'/%3E%3C/svg%3E"
REASON = "Start must be before end."  # a blocker, never what the button would do (rules 2 and 3)


@dataclass(frozen=True)
class Drift:
    """One open drift case. `selectors` are today's, the check's allowlist; `rules` are the check rules it excuses
    (empty: shown here, not checked); `today` and `canonical` are the markup shown side by side (invented text)."""

    id: str
    page: str
    line: str
    selectors: tuple[str, ...]
    rules: tuple[str, ...]
    today: str
    canonical: str


class _Ids:
    """Ids unique on the page: every sample is drawn once per theme."""

    def __init__(self, theme: str):
        self._n = count(1)
        self._theme = theme

    def __call__(self) -> str:
        return f"sg-{self._theme}-{next(self._n)}"


def _cell(state: str, html: str, canon: bool = False) -> str:
    mark = " data-canon" if canon else ""
    return (
        f"<figure class=sg-cell><div class=sg-sample data-sg-sample{mark}>{html}</div>"
        f"<figcaption>{esc(state)}</figcaption><dl class=sg-measure></dl></figure>"
    )


def _row(title: str, selector: str, cells: list[str]) -> str:
    return (
        f"<div class=sg-row><p class=sect>{esc(title)} <span>{esc(selector)}</span></p>"
        f"<div class=sg-cells>{''.join(cells)}</div></div>"
    )


def _states(make, ids: _Ids, light: bool, *, disabled: bool = True) -> list[str]:
    """Rest (canonical in the light column), each forced state, and disabled with its reason beside it (rule 3).
    `make(attrs)` returns the sample with `attrs` on the element that is measured."""
    cells = [_cell("rest", make(" data-sg-measure"), canon=light)]
    cells += [_cell(s, make(f" data-sg-measure data-force={s}")) for s in FORCED]
    if disabled:
        rid = ids()
        cells.append(
            _cell(
                "disabled",
                make(f" data-sg-measure disabled aria-describedby={rid}")
                + f"<span class=reason id={rid}>{esc(REASON)}</span>",
            )
        )
    return cells


def _buttons(ids: _Ids, light: bool) -> str:
    decision = lambda a: (  # a decision starts empty (rule 4)
        "<div class=seg role=group aria-label=Kind data-decision>"
        f"<button type=button aria-pressed=false{a}>Name</button>"
        "<button type=button aria-pressed=false>Label</button></div>"
    )
    return "".join(
        [
            _row(
                "Primary",
                ".btn.p",
                _states(
                    lambda a: f"<button type=button class='btn p'{a}>Confirm</button>", ids, light
                ),
            ),
            _row(
                "Secondary",
                ".btn",
                _states(
                    lambda a: f"<button type=button class=btn {a}>Merge into&hellip;</button>",
                    ids,
                    light,
                ),
            ),
            _row(
                "Stage button",
                ".stage button",
                _states(
                    lambda a: (
                        f"<div class=stage><button type=button{a}>Next shot &rarr;</button></div>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row(
                "Link button",
                ".linkish",
                _states(
                    lambda a: (
                        f"<button type=button class=linkish{a}>&larr; Back to the queue</button>"
                    ),
                    ids,
                    light,
                )
                + [
                    _cell(
                        "pressed",
                        "<button type=button class=linkish aria-pressed=true data-sg-measure>Names</button>",
                    )
                ],
            ),
            _row(
                "Segmented choice",
                ".seg",
                _states(decision, ids, light)
                + [
                    _cell(
                        "saved answer",  # from the server: pressed, and marked saved (rule 4)
                        "<div class=seg role=group aria-label=Kind data-decision>"
                        "<button type=button aria-pressed=true data-saved data-sg-measure>Name</button>"
                        "<button type=button aria-pressed=false>Label</button></div>",
                    ),
                    _cell(
                        "pressed (a view filter)",
                        "<div class=seg role=group aria-label=Show>"
                        "<button type=button aria-pressed=true data-sg-measure>All</button>"
                        "<button type=button aria-pressed=false>Names</button></div>",
                    ),
                    _cell(
                        "on the stage",
                        "<div class=stage><div class=seg role=group aria-label=Show>"
                        "<button type=button aria-pressed=true data-sg-measure>Shots</button>"
                        "<button type=button aria-pressed=false>Lines</button></div></div>",
                    ),
                ],
            ),
            _row(
                "Image button",
                "button.thumb",
                _states(
                    lambda a: (
                        "<div class=bible><div class=frames><button type=button class=thumb "
                        f"aria-label='Show the frame large'{a}><img alt='' width=160 height=90 src=\"{_FRAME}\"></button>"
                        "</div></div>"
                    ),
                    ids,
                    light,
                    disabled=False,
                ),
            ),
        ]
    )


def _pills(ids: _Ids, light: bool) -> str:
    samples = (("todo", "to review"), ("ok", "saved"), ("bad", "conflict"), ("stale", "stale"))
    cells = [
        _cell(
            kind,
            pages.pill(kind, text).replace("<span ", "<span data-sg-measure ", 1),
            canon=light and i == 0,
        )
        for i, (kind, text) in enumerate(samples)
    ]
    cells.append(  # a problem on the stage uses --fleet-conflict (ADR 0091)
        _cell(
            "on the stage",
            "<div class=stage>"
            + pages.pill("bad", "conflict").replace("<span ", "<span data-sg-measure ", 1)
            + "</div>",
        )
    )
    return _row("Pill", ".pill", cells)


def _fields(ids: _Ids, light: bool) -> str:
    eid = ids()
    error = _cell(
        "error",
        "<label>Start<input type=text value='2:14' aria-invalid=true "
        f"aria-describedby={eid} data-sg-measure></label>"
        f"<span class=field-error id={eid}>The start must be before the end.</span>",
    )
    radio = ids()
    natives = [
        _cell("checkbox", "<label class=check><input type=checkbox data-sg-measure> Keep</label>"),
        _cell(
            "radio",
            f"<label class=check><input type=radio name={radio} data-sg-measure> Shot</label>",
        ),
        _cell("range", "<input type=range aria-label=Zoom data-sg-measure>"),
        _cell(
            "on the stage",
            "<div class=stage><label class=check><input type=checkbox data-sg-measure> Mute</label></div>",
        ),
    ]
    return "".join(
        [
            _row(
                "Text input",
                "input",
                _states(
                    lambda a: f"<label>Name in the script<input type=text value='Wren'{a}></label>",
                    ids,
                    light,
                )
                + [error],
            ),
            _row(
                "Text area",
                "textarea",
                _states(
                    lambda a: (
                        f"<label>Full<textarea rows=2{a}>Wren of the ferry</textarea></label>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row(
                "Select",
                "select",
                _states(
                    lambda a: (
                        f"<label>Who is this<select{a}><option value=''>(none)</option><option>Wren</option></select></label>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row(
                "Large field",
                ".field-large",
                _states(
                    lambda a: (
                        f"<label>Name<input type=text class=field-large value='Wren'{a}></label>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row("Checkbox, radio, range", "accent-color", natives),
        ]
    )


# the Keep circle's grease-pencil stroke, in the frame's 160x90 box (ADR 0092)
_GP = "M40 10C78 0 140 4 152 36C162 70 104 92 52 86C14 82 2 58 12 34C20 18 40 10 66 8"


def _tile(m: str = "", *, split: bool = False, measure: str = "", circle: str = "") -> str:
    """A frame tile as the bible page builds it (ADR 0092). `m` is the saved answer ("", keep or drop), pressed with
    data-saved (rule 4); `measure` and `circle` put attributes on the figure and on the circle's svg."""
    seg = "".join(
        f"<button type=button aria-pressed={'true data-saved' if a == m else 'false'} data-answer={a}>"
        f"{a.title()}</button>"
        for a in ("keep", "drop")
    )
    left = "" if m else "Suggested: keep"  # after an answer the pressed segment says it (rule 7)
    data_m = m or '""'
    return (
        f"<figure class=tile{measure} data-key='d1-s001:2' data-m={data_m}"
        f"{' data-split' if split else ''}>"
        "<div class=tframe><button type=button class=thumb aria-label='Show d1-s001 shot 2 large'>"
        f"<img loading=lazy src=\"{_FRAME}\" alt='d1-s001 shot 2' width=320 height=180></button>"
        f"<svg class=gp viewBox='0 0 160 90' preserveAspectRatio=none aria-hidden=true focusable=false{circle}>"
        f"<path class=gp-halo pathLength=1 d='{_GP}'/><path class=gp-ink pathLength=1 d='{_GP}'/></svg>"
        "<span class='pill stale tsplit'>Splits off</span></div>"
        "<figcaption title='d1-s001 shot 2 · &ldquo;Hold the rope, the ferry will not wait for the tide.&rdquo;'>"
        "<a href='#'>d1-s001 shot 2</a><span class=line> · &ldquo;Hold the rope, the ferry will not wait for the "
        "tide.&rdquo;</span></figcaption>"
        f"<div class=trow><span class=tsug>{left}</span>"
        f"<div class=seg role=group aria-label='d1-s001 shot 2' data-decision>{seg}</div></div>"
        f"<button type=button class=tsplit-toggle aria-pressed={'true' if split else 'false'}>Splits off</button>"
        "</figure>"
    )


def _tiles(light: bool) -> str:
    stage = "<div class=stage>{}</div>".format
    return _row(
        "Frame tile",
        "figure.tile",
        [
            _cell("unanswered", stage(_tile(measure=" data-sg-measure")), canon=light),
            _cell("Keep, the circle drawn", stage(_tile("keep"))),
            _cell("Drop", stage(_tile("drop"))),
            _cell("Splits off", stage(_tile("keep", split=True))),
        ],
    ) + _row(
        "Keep circle",
        ".gp",
        [_cell("drawn", stage(_tile("keep", circle=" data-sg-measure")))],
    )


def _rows(ids: _Ids, light: bool) -> str:
    rows = (
        "<div class=lrow>Ch. 1, scene 3 " + pages.pill("todo", "to review") + "</div>"
        "<div class=lrow aria-current=true>Ch. 1, scene 4</div>"
    )
    return "".join(
        [
            _row(
                "List row, current row",
                ".lrow",
                [_cell("paper", rows), _cell("on the stage", f"<div class=stage>{rows}</div>")],
            ),
            _row(
                "Work card",
                ".card-rule",
                [
                    _cell(
                        "holds the next action",
                        "<article class='card-rule needs'><h3>Wren</h3><p class=dim>Ferry, chapter 1</p></article>",
                    ),
                    _cell(
                        "other",
                        "<article class=card-rule><h3>Pell</h3><p class=dim>Market, chapter 1</p></article>",
                    ),
                ],
            ),
            _row(
                "Progress bar",
                ".progress-bar",
                [
                    _cell(
                        "12 of 21",
                        "<div class=progress><p class=progress-line>12 of 21 done in d1</p>"
                        "<div class=progress-bar role=progressbar aria-valuenow=12 aria-valuemax=21 "
                        "aria-label='12 of 21 done in d1' data-sg-measure>"
                        "<i style='width:57%'></i></div></div>",
                        canon=light,
                    )
                ],
            ),
            _row(
                "Chapter-position bar",
                ".posbar",
                [
                    _cell(
                        "a scene",
                        "<div class=posbar role=img aria-label='6:52 to 7:41 of 38:40' data-sg-measure>"
                        "<span style='left:10%'></span><span style='left:30%'></span>"
                        "<b style='left:17.8%;width:2.1%'></b></div>"
                        "<p class=posbar-time>6:52 to 7:41 of 38:40</p>",
                        canon=light,
                    ),
                    _cell(
                        "a leftover",
                        "<div class=posbar role=img aria-label='7:41 to 8:12 of 38:40' data-sg-measure>"
                        "<span style='left:10%'></span><span style='left:30%'></span>"
                        "<b class=leftover style='left:19.9%;width:1.3%'></b></div>"
                        "<p class=posbar-time>7:41 to 8:12 of 38:40</p>",
                    ),
                ],
            ),
            _row(
                "Leftover player",
                ".lplayer",
                [
                    _cell(
                        "rest",
                        "<div class=lplayer data-sg-measure><div class=stage>"
                        "<video controls preload=metadata></video></div></div>",
                        canon=light,
                    )
                ],
            ),
            _row(
                "Queue card",
                ".qcard",
                [
                    _cell(
                        "holds the next action",
                        "<article class='qcard card-rule needs'><h3>d1-s004</h3>"
                        "<p class=stages>Check <span class=n>3 of 8</span></p>"
                        "<div class=acts><button type=button class='btn p'>Open</button>"
                        "<button type=button class=linkish>Skip for now</button></div>"
                        "<p class=moment role=status><span class=ok>&check;</span> Pass 1 is done.</p></article>",
                    )
                ],
            ),
            _row(
                "Reference panel",
                ".ref-panel",
                [
                    _cell(
                        "rest",
                        "<div class=ref-panel><h3>Characters in the script</h3>"
                        "<p class=dim>Wren, Pell, the Ferryman</p></div>",
                    )
                ],
            ),
            _row(
                "Stage panel",
                ".stage",
                [
                    _cell(
                        "rest",
                        "<div class=stage><p class=row-title>Shots</p><p>Shot 4, 2:14</p></div>",
                    )
                ],
            ),
            _tiles(light),
            _row(
                "Note",
                ".note",
                [
                    _cell(
                        "conflict",
                        "<p class='note conflict'><b>Conflict</b>two scenes claim 2:14.</p>",
                    ),
                    _cell(
                        "stale",
                        "<p class='note stale'><b>Stale</b>made before the borders moved.</p>",
                    ),
                    _cell("plain ask", "<p class='note plain'><b>Ask</b>who speaks first?</p>"),
                ],
            ),
            _row(
                "Empty state",
                "p.empty",
                [
                    _cell(
                        "rest",
                        "<p class=empty>Nothing to review. Run pass 1 on the next chapter.</p>",
                    )
                ],
            ),
            _row(
                "How this page works",
                "details.how",
                [
                    _cell(
                        "closed",
                        "<details class=how><summary>How this page works</summary>"
                        "<p>Invented help text.</p></details>",
                    )
                ],
            ),
        ]
    )


def _headings(ids: _Ids, light: bool) -> str:
    return "".join(
        [
            _row("Section heading", "h2", [_cell("rest", "<h2>Frames</h2>")]),
            _row("Small heading", "h3", [_cell("rest", "<h3>Wren</h3>")]),
            _row(
                "Caps label",
                ".sect",
                [_cell("rest", "<p class=sect>Frames <span>2 to pick</span></p>")],
            ),
            _row(
                "Stage row title",
                ".stage .row-title",
                [_cell("rest", "<div class=stage><p class=row-title>Alignment</p></div>")],
            ),
        ]
    )


def _toasts(ids: _Ids, light: bool) -> str:
    return "".join(
        [
            _row(
                "Toast",
                ".toast",
                [
                    _cell(
                        "plain",
                        "<div class='toast show' data-sg-measure>Saved · start frame 2304</div>",
                    ),
                    _cell(
                        "with Undo",
                        "<div class='toast show has-undo' data-sg-measure>Confirmed d1-s003 "
                        "<button type=button class='linkish undo'>Undo</button></div>",
                    ),
                    *(  # Undo's states on the inverted fill, so the contrast rule sees them
                        _cell(
                            f"Undo {s}",
                            "<div class='toast show has-undo' data-sg-measure>Confirmed d1-s003 "
                            f"<button type=button class='linkish undo' data-force={s}>Undo</button></div>",
                        )
                        for s in ("hover", "focus")
                    ),
                    _cell(
                        "error",
                        "<div class='toast show error' data-sg-measure>The start must be before the end.</div>",
                    ),
                ],
            ),
            _row(
                "Inline status",
                ".dirty, .field-error, .moved",
                [
                    _cell("not saved", "<span class=dirty data-sg-measure>Not saved</span>"),
                    _cell(
                        "validation",
                        "<span class=field-error data-sg-measure>The start must be before the end.</span>",
                    ),
                    _cell(
                        "moved",
                        "<div class=stage><span class=moved data-sg-measure>moved +12 frames</span></div>",
                    ),
                ],
            ),
        ]
    )


BUILDERS = (_buttons, _pills, _fields, _rows, _headings, _toasts)

DRIFT: tuple[Drift, ...] = (
    Drift(
        "D1",
        "all",
        "controls 33 to 58px high; canonical is 40",
        (
            ".cand .play",
            ".bible .cands .row button",
            "#lightbox button",
            ".filters input[type=search]",
            ".nrow .fields input.box",
            ".nrow .fields textarea.forms",
            ".ncard .field",
            ".nrow .open-row",
        ),
        ("size",),
        "<div class=cand><button type=button class=play>Play</button></div>",
        "<div class=stage><button type=button>Play</button></div>",
    ),
    Drift(
        "D3",
        "bible",
        "Save fades to .6 when saved; canonical is .45 with a reason",
        (),
        (),
        "<div class=bible><button type=button class=save>Saved</button></div>",
        "<button type=button class=btn>Save</button>",
    ),
    Drift(
        "D4",
        "bible",
        "stage-like buttons outside .stage, edged in --fleet-ink",
        ("#lightbox button", ".bible .cands .row button"),
        (),  # D1 excuses their size; no contrast finding: shown, not checked
        "<div class=bible><div class=cands><div class=row><button type=button>Not this one</button></div></div></div>",
        "<div class=stage><button type=button>Not this one</button></div>",
    ),
    Drift(
        "D5",
        "names, chapter, bible",
        "five selected styles; canonical is the pressed segment",
        (
            ".ncard button.ans.p",
            ".strip .ring",
            ".bible .cands .place-marker",
            ".alignment .dot.sel",
        ),
        ("primary", "colour"),
        "<div class=ncard><button type=button class='ans p'>Name</button></div>",
        "<div class=seg role=group aria-label=Kind><button type=button aria-pressed=true>Name</button>"
        "<button type=button aria-pressed=false>Label</button></div>",
    ),
    Drift(
        "D6",
        "names",
        "a pill-shaped button",
        (".cand .play",),
        (),  # D1 excuses its size; the radius is not a checked rule: shown, not checked
        "<div class=cand><button type=button class=play>Play</button></div>",
        "<div class=stage><button type=button>Play</button></div>",
    ),
    Drift(  # plain unforced hovers (Task 3 review): shown, not checked
        "D7",
        "bible, names, queue",
        "hover rules the forced-state check cannot reach",
        (
            ".bible .cands .row button:hover:not(:disabled)",
            "ul.todo a:hover",
            ".nrow .open-row:hover:not(:disabled)",
            ".cand .play:hover:not(:disabled)",
        ),
        (),
        "<div class=cand><button type=button class=play>Play</button></div>",
        "<div class=stage><button type=button data-force=hover>Play</button></div>",
    ),
    Drift(
        "D8",
        "pass 2",
        "a badge inside a small heading",
        ("h3 .badge",),
        (),
        "<h3>box:demo_002:3 <span class=badge>sampled</span></h3>",
        "<h3>box:demo_002:3</h3><p class=dim>sampled</p>",
    ),
    Drift(
        "D10",
        "history",
        "kinds as coloured chips; revert in --stale",
        (),  # the demo draws no revert row; the rule is still in review.css: shown, not checked
        (),
        "<table class=history><tr><td><span class='kind revert'>revert</span></td></tr></table>",
        "<p>Revert</p>",
    ),
    Drift(
        "D12",
        "bible",
        "unsaved marked in --accent",
        (),  # the demo draws no filled, unsaved card; the rules are still in review.css: shown, not checked
        (),
        "<div class=bible><p class=flag>edited</p></div>",
        "<span class=dirty>Not saved</span>",
    ),
    Drift(
        "D15",
        "names",
        "a caps label at its own size",
        (".nhead",),
        (),
        "<div class=nhead><span>Name</span></div>",
        "<p class=sect>Name</p>",
    ),
    Drift(
        "D16",
        "chapter",
        "uppercase labels on the stage",
        (".stage.plot .sect",),
        (),
        "<div class='stage plot'><p class=sect>Alignment</p></div>",
        "<div class=stage><p class=row-title>Alignment</p></div>",
    ),
    Drift(
        "D17",
        "all",
        "body text at 0.78 to 0.92rem",
        (".nrow .more", ".nrow .hint", ".cand .frow"),
        (),
        "<div class=nrow><p class=hint>Invented hint.</p></div>",
        "<p class=why>Invented hint.</p>",
    ),
    Drift(
        "D18",
        "names",
        "an ink edge on focus",
        (
            ".nrow .fields input.box:focus",
            ".nrow .fields textarea.forms:focus",
            ".ncard .field:focus",
        ),
        (),
        "<div class=ncard><input class=field value='Wren' aria-label=Name></div>",
        "<input type=text value='Wren' aria-label=Name>",
    ),
    Drift(
        "D19",
        "listen, history",
        "current rows marked with an --accent bar",
        (".entry-row.open", ".history tr.live td:first-child"),
        ("colour",),
        "<div class='entry-row open'>Line 4</div>",
        "<div class=lrow aria-current=true>Line 4</div>",
    ),
    Drift(
        "D20",
        "names, listen, history",
        "back links worded three ways",
        (".linkish.back",),
        (),
        "<button type=button class='linkish back'>&larr; Back</button>",
        "<button type=button class=linkish>&larr; Back to the queue</button>",
    ),
    Drift(
        "D22",
        "bible",
        "buttons with no gap between them",
        (".bible .card-actions",),
        (),
        "<div class=bible><span class=card-actions><button type=button>Split</button> <button type=button>Merge</button></span></div>",
        "<div class=actions><button type=button class=btn>Split</button><button type=button class=btn>Merge</button></div>",
    ),
    Drift(
        "D23",
        "all",
        "three empty states",
        (".todo-none", ".cand .nofr"),
        (),
        "<p class=todo-none>Nothing left to do.</p>",
        "<p class=empty>Nothing left to do.</p>",
    ),
    Drift(
        "T1",
        "pass 2, bible, names",
        "facts as chips: the plain pill and .badge",
        (".pill.plain", ".badge"),
        (),
        "<span class='pill plain'>sampled</span>",
        "<span class=dim>sampled</span>",
    ),
    Drift(
        "R2",
        "borders, pass 2",
        "a header line that says what the button will do (rule 2)",
        (),
        (),
        "<span class=why>Looks right keeps the machine's borders.</span>",
        "<p class=dim>No line; the toast says what happened, with Undo.</p>",
    ),
    Drift(  # removed by the names migration, one accent rule at a time
        "A15",
        "names",
        "an open row's accent rule, and the names card's while a row is open",
        (".nrow.open[data-group='card']", ".work:has(.nrow.open) > .ncard"),
        ("colour",),
        "<article class='nrow open' data-group=card><p>Wren</p></article>",
        "<article class='nrow open'><p>Wren</p></article>",
    ),
    Drift(  # removed by the bible migration: Bible C replaces .ask
        "A16",
        "bible",
        "the ask note's accent bar",
        (".bible .ask",),
        ("colour",),
        "<div class=bible><p class=ask><b>Click the speaker</b> in one of these frames.</p></div>",
        "<p class='note plain'><b>Ask</b>click the speaker in one of these frames.</p>",
    ),
)


def _drift_section() -> str:
    data = json.dumps(
        [{"id": d.id, "selectors": list(d.selectors), "rules": list(d.rules)} for d in DRIFT]
    )
    if DRIFT:
        body = "".join(
            f"<div class=sg-row><p class=sect>{esc(d.id)} <span>{esc(d.page)} · {esc(d.line)}</span></p>"
            f"<div class=sg-cells>{_cell('today', d.today)}{_cell('canonical', d.canonical)}</div></div>"
            for d in DRIFT
        )
    else:
        body = "<p class=empty>No drift left.</p>"
    script = data.replace("</", "<\\/")
    return f"<h2 id=sg-drift-cases>Drift</h2>{body}<script type=application/json id=sg-drift>{script}</script>"


def page() -> str:
    light, dark = _Ids("light"), _Ids("dark")
    sections = "".join(
        f"<h2 id=sg-{i}>{esc(title)}</h2><div class=sg-themes>"
        f"<div class='sg-theme light'>{build(light, True)}</div>"
        f"<div class='sg-theme dark'>{build(dark, False)}</div></div>"
        for i, (title, build) in enumerate(zip(SECTIONS, BUILDERS, strict=True))
    )
    toc = "".join(f"<li><a href='#sg-{i}'>{esc(t)}</a></li>" for i, t in enumerate(SECTIONS))
    width = (
        "<div class=seg role=group aria-label='Sample width' id=sg-width>"
        "<button type=button aria-pressed=true data-w=''>Full</button>"
        "<button type=button aria-pressed=false data-w=900>900</button>"
        "<button type=button aria-pressed=false data-w=390>390</button></div>"
    )
    rail = pages.rail_section(
        "Sections", f"<ul class=rail-links>{toc}<li><a href='#sg-drift-cases'>Drift</a></li></ul>"
    ) + pages.rail_section("Sample width", width)
    status = ("todo", pages.count(len(DRIFT), "drift case")) if DRIFT else ("ok", "no drift")
    body = pages.frame(
        kicker="Design system",
        title="Components",
        status=status,
        summary="Every canonical component in every state, light and dark side by side.",
        work=f"<div class=sg>{sections}{_drift_section()}</div>",
        rail=rail,
    )
    return pages._page("Components", body, crumb="styleguide", scripts=("styleguide.js",))
