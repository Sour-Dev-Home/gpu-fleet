# Review App Design Pass Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every fleet-review page uses one page frame: a header with a status and one primary action, a work area,
and a sticky rail. Each page is reworked inside the frame so the next action is where the maintainer looks.

**Architecture:**
- A `frame()` helper and small building blocks in `review/src/fleet_review/pages.py` produce the layout as HTML
  strings.
- `review.css` gets the layout classes.
- Each page's body is rebuilt inside `frame()`. Every id, `data-*` attribute and class read by the page JS or the
  browser checks stays as it is.
- No endpoint changes. The listening room calls the existing pass2-v2 `texts` action.

**Tech Stack:** Python 3 / FastAPI (server-rendered HTML strings), vanilla JS modules in `review/src/fleet_review/static/`,
one CSS file, pytest, and Node check scripts driving headless Edge (`review/tools/*.mjs`).

**Spec:** `docs/superpowers/specs/2026-12-05-review-app-design-pass-design.md` (ADR 0083). The mockups are linked
there.

## Global Constraints

- No new dependency, no template engine, no build step. HTML stays in `pages.py` as strings; JS stays vanilla.
- **Every element id, `data-*` attribute and class that a page's JS or a check reads stays, on the same kind of
  element.** Before editing a page, list them:
  `grep -on "getElementById('[^']*')\|getElementById(\"[^\"]*\")\|querySelector(All)\?(\"[^\"]*\")\|querySelector(All)\?('[^']*')\|dataset\.[a-zA-Z]*" review/src/fleet_review/static/<page>.js review/tools/*.mjs`.
- The existing checks must pass **unchanged**: `review/tools/js-check.mjs`, `browser-check.mjs`, `bible-check.mjs`,
  `listen-check.mjs`, `cleanup-check.mjs`, and `uv run pytest` in `review/`.
  - The one allowed edit is a check line that asserts the old position or text of something the spec moves.
  - Note each such edit, with the reason, in the task report.
- Colours come from the CSS variables only:
  - the accent marks the next action and unsaved work;
  - `--conflict` (red) marks a problem and nothing else;
  - Night film (the dark stage) is for video, frames and timelines.
- Exactly one `.btn.p` (accent primary) per page. When it can't be used, it is `disabled` and the reason is in `.why`.
- Plain text into HTML always goes through `esc()` (already imported in `pages.py`).
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- Run the narrow test first, the full `scripts/check.sh` once at the end of each task.
- Footage frames are never viewed by an agent. Screenshots come only from `fleet-review demo` (invented data).

## Review Focus

1. **Narrow window (<900 px):** the rail moves above the work area, and nothing overflows horizontally. Pinned by
   Task 1's `browser-check` width step.
2. **Rail taller than the window:** the rail scrolls itself and never hides the page's work. Pinned by Task 1's CSS
   (`max-height` + `overflow:auto`) and its pytest on the class.
3. **Keys while typing:** `S`/`E` in a text box, select or the listening room's text areas must not move a border.
   Pinned by Task 3's check.
4. **Mark texts reviewed with unsaved room edits** must not mark the old texts reviewed. It is disabled with a reason.
   Pinned by Task 5's check.
5. **A bible with zero cards to do:** Confirm is enabled, and the To do list says "Nothing left to do". Pinned by
   Task 2's pytest.

---

### Task 1: The page frame, its building blocks and CSS; every page wrapped

**Files:**
- Modify: `review/src/fleet_review/pages.py`: add the helpers after `_page`, and wrap each page body.
- Modify: `review/src/fleet_review/static/review.css`: add a `/* ---- page frame (ADR 0083) ---- */` section at the end.
- Test: `review/tests/test_frame.py` (new).
- Modify: `review/tools/browser-check.mjs`: add one narrow-width step.

**Interfaces:**
- Produces, all in `pages.py`, used by every later task:
  - `pill(kind: str, text: str) -> str`, where kind is one of `"todo" | "ok" | "bad" | "plain"`;
  - `todo_list(items: list[tuple[str, str, str]]) -> str`, with items `(href, text, mark)`;
  - `rail_section(title: str, html: str) -> str`;
  - `fold(summary: str, html: str) -> str`;
  - `kbd(key: str) -> str`;
  - `frame(*, kicker, title, status: tuple[str, str], summary, primary="", primary_why="", work, rail="") -> str`.
- The CSS classes produced: `.phead .primary .why .cols .rail .todo .sect .btn.p .pill.todo .pill.ok .pill.bad`
  `.card-rule .card-rule.needs`.

- [ ] **Step 1: Write the failing tests** in `review/tests/test_frame.py`:

```python
from fleet_review.pages import fold, frame, kbd, pill, rail_section, todo_list


def test_frame_renders_header_work_and_rail_in_order():
    html = frame(
        kicker="Chapter d1",
        title="Story bible",
        status=("todo", "draft"),
        summary="6 of 9 saved",
        primary="<button class='btn p' id=confirm>Confirm bible</button>",
        primary_why="Save the 3 cards first",
        work="<p id=w>work</p>",
        rail="<p id=r>rail</p>",
    )
    assert html.index("class=phead") < html.index("id=w") < html.index("id=r")
    assert html.count("class='btn p'") == 1 and "Save the 3 cards first" in html
    assert "class='pill todo'" in html and "Story bible" in html


def test_frame_escapes_plain_text_but_not_the_html_slots():
    html = frame(
        kicker="<k>",
        title="<t>",
        status=("plain", "<s>"),
        summary="<m>",
        primary_why="<w>",
        work="<b>work</b>",
    )
    for raw in ("<k>", "<t>", "<s>", "<m>", "<w>"):
        assert raw not in html
    assert "<b>work</b>" in html


def test_frame_without_a_rail_has_one_column():
    assert "class='cols no-rail'" in frame(
        kicker="", title="t", status=("plain", ""), summary="", work="w"
    )


def test_todo_list_links_each_item_and_says_when_empty():
    html = todo_list([("#c3", "Bram: needs placing", "1")])
    assert "href='#c3'" in html and "Bram: needs placing" in html
    assert "Nothing left to do" in todo_list([])


def test_small_blocks():
    assert pill("bad", "x<") == "<span class='pill bad'>x&lt;</span>"
    assert "<details" in fold(
        "How this page works", "<p>h</p>"
    ) and "<summary>How this page works</summary>" in fold("How this page works", "")
    assert "<h2>Keys</h2>" in rail_section("Keys", "")
    assert kbd(",") == "<kbd>,</kbd>"


def test_rail_scrolls_itself_when_taller_than_the_window():
    from fleet_review.pages import asset

    css = asset("review.css").decode()
    rail = css[css.index(".rail {") :]
    assert (
        "position: sticky" in rail[:400]
        and "overflow: auto" in rail[:400]
        and "max-height" in rail[:400]
    )
```

- [ ] **Step 2: Run them to see them fail**
  - Run: `cd review && uv run pytest tests/test_frame.py -q`
  - Expected: FAIL with `ImportError: cannot import name 'fold'`.

- [ ] **Step 3: Write the helpers** in `pages.py`, right after `_page`:

```python
PILLS = {"todo", "ok", "bad", "plain"}


def pill(kind: str, text: str) -> str:
    """A status pill (ADR 0083): todo = accent (work waiting), ok = done, bad = a problem (red), plain = muted."""
    return f"<span class='pill {kind if kind in PILLS else 'plain'}'>{esc(text)}</span>"


def todo_list(items: list[tuple[str, str, str]]) -> str:
    """The rail's To do: what is left on this page, each a link to where it is."""
    if not items:
        return "<p class='todo-none'>Nothing left to do.</p>"
    rows = "".join(
        f"<li><a href='{esc(href)}'><span>{esc(text)}</span><span class=n>{esc(mark)}</span></a></li>"
        for href, text, mark in items
    )
    return f"<ul class=todo>{rows}</ul>"


def rail_section(title: str, html: str) -> str:
    return f"<section><h2>{esc(title)}</h2>{html}</section>"


def fold(summary: str, html: str) -> str:
    return f"<details><summary>{esc(summary)}</summary>{html}</details>"


def kbd(key: str) -> str:
    return f"<kbd>{esc(key)}</kbd>"


def frame(
    *,
    kicker: str,
    title: str,
    status: tuple[str, str],
    summary: str,
    primary: str = "",
    primary_why: str = "",
    work: str,
    rail: str = "",
) -> str:
    """The shared page layout (ADR 0083): a header (kicker, title, status pill and summary, the page's one primary
    action and why), then the work area and the rail. kicker/title/summary/primary_why are plain text (escaped);
    primary/work/rail are HTML built by the caller."""
    why = f"<span class=why>{esc(primary_why)}</span>" if primary_why else ""
    head = (
        "<div class=phead><div>"
        f"<p class=kick>{esc(kicker)}</p><h1>{esc(title)}</h1>"
        f"<div class=pstat>{pill(*status)}<span>{esc(summary)}</span></div></div>"
        f"<div class=primary>{primary}{why}</div></div>"
    )
    cols = "cols" if rail else "cols no-rail"
    side = f"<aside class=rail aria-label='To do and help'>{rail}</aside>" if rail else ""
    return f"{head}<div class='{cols}'><div class=work>{work}</div>{side}</div>"
```

- [ ] **Step 4: Add the CSS** at the end of `review.css`. Use the existing variables; check their names at the top of
  the file.

```css
/* ---- page frame (ADR 0083) ---- */
.phead { display: grid; grid-template-columns: 1fr auto; gap: 0.4rem 2rem; align-items: end;
  padding-bottom: 1.1rem; border-bottom: 1px solid var(--rule); margin-bottom: 1.5rem; }
.phead h1 { margin: 0; }
.kick { font-size: 0.8rem; font-weight: 600; letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted);
  margin: 0 0 0.3rem; }
.pstat { display: flex; gap: 0.6rem; align-items: center; flex-wrap: wrap; margin-top: 0.6rem; }
.primary { display: flex; gap: 0.5rem; justify-content: flex-end; flex-wrap: wrap; text-align: right; }
.why { flex-basis: 100%; font-size: 0.82rem; color: var(--muted); max-width: 22rem; margin-left: auto; }
.cols { display: grid; grid-template-columns: minmax(0, 1fr) 18rem; gap: 2rem; align-items: start; }
.cols.no-rail { grid-template-columns: minmax(0, 1fr); }
.rail { position: sticky; top: 1rem; max-height: calc(100vh - 2rem); overflow: auto; display: grid; gap: 1.25rem;
  font-size: 0.92rem; }
.rail h2, .sect { font: 600 0.78rem var(--font-text); letter-spacing: 0.1em; text-transform: uppercase;
  color: var(--muted); margin: 0 0 0.45rem; }
.sect span { text-transform: none; letter-spacing: 0; font-weight: 400; }
.todo { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--rule-soft); }
.todo li { border-bottom: 1px solid var(--rule-soft); }
.todo a { display: flex; justify-content: space-between; gap: 0.5rem; padding: 0.5rem 0; color: var(--ink);
  text-decoration: none; }
.todo a:hover { color: var(--accent); }
.todo .n, .todo-none { color: var(--muted); }
.rail details { border-top: 1px solid var(--rule-soft); padding-top: 0.5rem; }
.rail summary { cursor: pointer; font-weight: 600; color: var(--ink); }
.btn.p, button.p { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
.pill { display: inline-block; padding: 0.08em 0.65em; border: 1px solid currentColor; border-radius: 999px;
  font-size: 0.8rem; font-weight: 600; color: var(--muted); white-space: nowrap; }
.pill.todo { color: var(--accent); } .pill.ok { color: var(--done); } .pill.bad { color: var(--conflict); }
.card-rule { border-top: 3px solid var(--ink); padding-top: 1rem; }
.card-rule.needs { border-top-color: var(--accent); }
@media (max-width: 900px) {
  .cols { grid-template-columns: minmax(0, 1fr); }
  .rail { position: static; max-height: none; order: -1; }
  .phead { grid-template-columns: 1fr; } .primary { justify-content: flex-start; } .why { margin-left: 0; }
}
```

If `--font-text`, `--done` or `--conflict` has another name in `review.css`, use that name. Do not add new colour
values.

- [ ] **Step 5: Run the frame tests**
  - Run: `cd review && uv run pytest tests/test_frame.py -q`
  - Expected: PASS (6).

- [ ] **Step 6: Wrap every page without changing its inner layout.** In each page function, build the body with
  `frame(...)` and keep the existing body as `work=`.

  | Page | kicker | title | status | primary |
  |---|---|---|---|---|
  | `queue_page` | `"fleet-review"` | `"Review queue"` | `("todo", f"{len(items)} waiting")`, or `("ok", "all caught up")` | the existing `Start with the first →` link, made `class='btn p'`, or none |
  | `scene_page` | `f"Scene {s.scene} · {s.event} · {s.kind}"` | `"Borders"` | `status_of(view)` mapped `new→todo`, `done→ok`, `conflict→bad`, else `plain` | none yet (Task 3) |
  | `chapter_page` | `f"Chapter {chapter}"` | `f"Chapter {chapter}"` | `("plain", "")` | none yet (Task 4) |
  | `history_page` | `f"Scene {scene}"` | `"History"` | `("plain", f"{len(corrections)} saves")` | none |
  | `listen_page` | `f"Scene {scene}"` | `"Listening room"` | `("plain", "")` | none yet (Task 5) |
  | `pass2_page` | `f"Scene {scene}"` | `"Pass 2 texts"` | `("plain", "")` | none yet (Task 6) |
  | `bible_page` | `f"Chapter {chapter}"` | `"Story bible"` | `("todo", status)`, or `("ok", "confirmed")` | none yet (Task 2) |

  Remove each page's own `<h1>` only when the frame's h1 replaces it, and only if no JS or check reads that `<h1>`
  (grep first). Keep every id and `data-*`.

- [ ] **Step 7: Add the narrow-width step** to `browser-check.mjs`. After its existing steps, resize to 800 px wide,
  load `/`, `/scene/d1-s006` and `/chapter/d1/bible`, and assert on each that
  `document.documentElement.scrollWidth <= innerWidth` and that the `.rail`, where present, comes before `.work`
  in the layout:

```js
await b.send("Emulation.setDeviceMetricsOverride", { width: 800, height: 900, deviceScaleFactor: 1, mobile: false });
for (const path of ["/", "/scene/d1-s006", "/chapter/d1/bible"]) {
  await b.go(`${demo.base}${path}`);
  await b.until("document.readyState === 'complete'");
  check(`narrow ${path}: no sideways scroll`, await b.js("document.documentElement.scrollWidth <= innerWidth"));
  check(`narrow ${path}: rail above the work`, await b.js(
    "(() => { const r = document.querySelector('.rail'), w = document.querySelector('.work');" +
    " return !r || r.getBoundingClientRect().top < w.getBoundingClientRect().top; })()"));
}
```

  Use the file's own assertion helper and `demo` handle names. Read the file's top to find them; it may call them
  `ok(...)` or `step(...)`.

- [ ] **Step 8: Run the page tests and every check**
  - Run: `cd review && uv run pytest -q && cd tools && node js-check.mjs && node browser-check.mjs && node bible-check.mjs && node listen-check.mjs && node cleanup-check.mjs`
  - Expected: all pass. If an existing check fails because an `<h1>` text moved, keep the old text in the frame
    title instead of editing the check.

- [ ] **Step 9: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/static/review.css review/tests/test_frame.py review/tools/browser-check.mjs
git commit -m "feat(review): one page frame for every page (ADR 0083)"
```

---

### Task 2: The bible page in the frame

**Files:**
- Modify: `review/src/fleet_review/pages.py`: `bible_page` (lines ~572-752 on main).
- Modify: `review/src/fleet_review/static/bible.js`: card state pill, Save as the accent button, unsaved items in the
  To do list, `Ctrl+S`.
- Modify: `review/src/fleet_review/static/review.css`: bible card layout.
- Test: `review/tests/test_bible.py` (add tests), `review/tools/bible-check.mjs` (add steps).

**Interfaces:**
- Consumes: `frame`, `pill`, `todo_list`, `rail_section`, `fold` from Task 1.
- Produces: `bible_todo(st, shotless: list[str], moved: list[str]) -> list[tuple[str, str, str]]` in `pages.py`. Each
  item is `(href, text, mark)` with href `#card-{entity id}`. Order: needs placing, placed again (`moved`), no shots.
- Card elements: `<article class='entity card-rule ...' id='card-{id}' data-id=...>`.

**Layout per card** (the spec's "Bible" section; see the mockup):
- **header:** h3, id, `.state` pill, count, then `.card-actions` holding `.split`, `.merge` and `.save`. All the
  existing classes stay. The `footer` content moves here, and `.merge-choices` stays a sibling inside the header.
- **frames:** the existing `.cands`, `.place-offer` and `.compare > .strip` and `aside.speaker-frames` stay. Put them
  under `<p class=sect>Frames <span>…</span></p>`, before the fields.
- **fields:** the existing `.fields`, after the frames.
- A card with `needs_place` gets class `needs` and the line `<p class=ask><b>Click the speaker</b> in one of these
  frames. Then run <code>fleet-pass2 bible --placed</code> and reload: the description fills in here.</p>` above
  its frames.

**Page-level changes:**
- The `skipped`, needs-place, `stale_placed`, `shotless` and `moved` paragraphs:
  - `stale_placed` and the skipped-scenes alert (with `#ack-skipped`) stay as notes at the top of the work area,
    because they block Confirm;
  - the needs-place, shotless and moved notes become To do items (`bible_todo`) and are removed as paragraphs.
- `intro` and `how` move into `fold("How this page works", ...)` in the rail.
- `#confirm` becomes the primary `<button id=confirm class='btn p'>Confirm bible</button>`. The server disables it
  when `bible_todo(...)` is not empty or `cards is None`, and the reason text is: `f"Finish the {n} item(s) in To do
  first. Confirm locks the bible for pass 2."`, or the script-table note when `cards is None`. `bible.js` keeps its
  own checks on top: it may disable it further, never enable it past the server.
- In `bible.js`:
  - when a card has unsaved changes (the existing `card._saved` comparison), add class `needs` to the card, set the
    card's `.state` pill to `unsaved` (class `pill todo`), give `.save` the class `p` and the text `Save`, and add a
    To do row `"{name}: not saved"` linking `#card-{id}`;
  - when saved, set the pill to `saved` (`pill ok`), make `.save` disabled with the text `Saved`, remove class `p`
    and remove the To do row;
  - `Ctrl+S`, or `Cmd+S` on a Mac, inside a card clicks that card's `.save` and prevents the browser's save dialog;
  - `fillPlaced(card)` (ADR 0080) additionally adds class `filled` to each box it filled, and puts
    `<p class=flag>filled from your click, not saved</p>` directly after it. The page-level note it shows today goes.

- [ ] **Step 1: Write the failing pytest tests** (append to `review/tests/test_bible.py`). Use the file's existing
  fixtures for a drafted bible: read how the existing `test_*bible_page*` tests build `st`.

```python
def test_bible_todo_lists_placing_then_moved_then_shotless():
    from fleet_review.pages import bible_todo

    class St:
        entities = [
            {"id": "char-02", "needs_place": True, "speaker": "Bram", "label": "x"},
            {"id": "char-01", "speaker": "Ilse", "label": "y"},
        ]

    items = bible_todo(St(), shotless=["char-01 has no shots"], moved=["char-01"])
    assert [i[0] for i in items] == ["#card-char-02", "#card-char-01", "#card-char-01"]
    assert (
        "needs placing" in items[0][1]
        and "placed again" in items[1][1]
        and "no shots" in items[2][1]
    )


def test_confirm_is_disabled_with_the_reason_while_there_is_work(bible_client_with_place_me):
    html = bible_client_with_place_me.get("/chapter/ch1/bible").text
    assert (
        "id=confirm class='btn p' disabled" in html
        and "Finish the 1 item(s) in To do first" in html
    )


def test_confirm_is_enabled_when_nothing_is_left(bible_client_all_done):
    html = bible_client_all_done.get("/chapter/ch1/bible").text
    assert "id=confirm class='btn p'>" in html and "Nothing left to do" in html
```

  If `test_bible.py` has no fixtures with those names, add them next to the existing bible fixtures:
  - `bible_client_with_place_me` is a drafted bible with one entity `needs_place: True`;
  - `bible_client_all_done` is one where no entity needs placing, none is shotless, and none was moved.

  Build both from the fixture the existing place-me tests use.

- [ ] **Step 2: Run them to see them fail**
  - Run: `cd review && uv run pytest tests/test_bible.py -q -k "todo or confirm_is"`
  - Expected: FAIL (`bible_todo` not defined).

- [ ] **Step 3: Implement `bible_todo` and the page layout** as described above, in `pages.py`.

- [ ] **Step 4: Run the pytest file**
  - Run: `cd review && uv run pytest tests/test_bible.py -q`
  - Expected: PASS.

- [ ] **Step 5: Add the browser steps** to `bible-check.mjs`, after its existing flow that edits a label:
  - an edited card shows `.state` with the text `unsaved`, has class `needs`, its `.save` has class `p`, and the rail
    To do list has a row containing `not saved`;
  - after Save, the row is gone and `.save` is disabled with the text `Saved`;
  - `Ctrl+S` in a card saves it: dispatch `new KeyboardEvent('keydown', {key: 's', ctrlKey: true, bubbles: true})` on
    the card's label input, then wait for the `Saved` text.

- [ ] **Step 6: Implement the `bible.js` changes** above, then run the checks
  - Run: `cd review/tools && node js-check.mjs && node bible-check.mjs && node browser-check.mjs`
  - Expected: PASS.

- [ ] **Step 7: Full check and commit**
  - Run: `bash scripts/check.sh`
  - Expected: exit 0.

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/static/bible.js review/src/fleet_review/static/review.css review/tests/test_bible.py review/tools/bible-check.mjs
git commit -m "feat(review): the bible page in the frame: Confirm on top, To do rail, Save in each card's header (ADR 0083)"
```

---

### Task 3: The borders page in the frame, plus `S`/`E`

**Files:**
- Modify: `review/src/fleet_review/pages.py`: `scene_page`.
- Modify: `review/src/fleet_review/static/review.js`: primary-button swap, `S`/`E`.
- Test: `review/tests/test_pages.py`, `review/tools/browser-check.mjs`.

**Interfaces:**
- Consumes: `frame`, `pill`, `rail_section`, `fold`, `kbd`.
- Keeps: `#save`, `#confirm`, `#dirty`, `#status`, `#snap`, `#listen-btn`, `#listen-hint`, `[data-goto]`,
  `[data-set]`, `#borders` and its data attributes, `#video`, `#timeline` and its children, `#start`, `#end`,
  `#start-label`, `#end-label`.

**Layout:**
- **frame primary:** `<button id=confirm class='btn p'>Looks right</button><button id=save class=btn disabled>Save
  borders</button>`, with `primary_why` "Looks right keeps the machine's borders.".
- **`review.js`:** whenever the existing dirty state turns on, swap them: `#save` gets class `p` and loses
  `disabled`, `#confirm` loses `p`, and `.why` reads `You moved the {start|end} by N frames: Save keeps it.` (N from
  the existing frame math). When it turns off, swap back.
- **work:** the existing `stage` HTML (video, readout, timeline, legend, border rows). In each border row, add
  `<span class=moved hidden></span>` after the output; `review.js` fills it with `moved ±N frames` while dirty.
- **rail:**
  - `rail_section("Keys", ...)` with `,` `.` step a frame, `S` set start, `E` set end, `Space` play, and the
    existing `#snap` label;
  - `rail_section("This scene", ...)` with `#listen-btn`, now a plain link `class=''` with the text "Listen to it",
    plus History, Widen and Skip;
  - the conflict and stale notes stay at the top of the work area;
  - `fold("How this page works", ...)`.

- [ ] **Step 1: Write the failing pytest test**

```python
def test_borders_page_has_one_primary_and_the_keys_in_the_rail(data, store):
    from fleet_review.pages import scene_page
    from fleet_review.sources import load_scenes
    from fleet_review.state import scene_views

    view = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(view, None, widen=False)
    assert html.count("class='btn p'") == 1 and "id=confirm class='btn p'" in html
    rail = html[html.index("class=rail") :]
    assert "<kbd>S</kbd>" in rail and "<kbd>E</kbd>" in rail and "id=listen-btn" in rail
```

- [ ] **Step 2: Run it to see it fail**
  - Run: `cd review && uv run pytest tests/test_pages.py -q -k borders_page_has_one_primary`
  - Expected: FAIL.

- [ ] **Step 3: Implement the layout** in `scene_page`.

- [ ] **Step 4: Add the browser steps** to `browser-check.mjs` on `/scene/d1-s006`:
  - seek the video to 105.0 s, press `S` (dispatch keydown `s` on `document.body`), and assert that `#start`'s value
    equals the video's time in window units, the same way the existing "Set start here" step checks it. Also assert
    that `#save` now has class `p` and `#confirm` does not;
  - press `E` likewise for the end;
  - focus `#snap`'s label input is not a text field, so focus a text field instead: inject
    `<input type=text id=__t>` into `.rail`, focus it, press `S`, and assert `#start` did not change. Remove the
    input afterwards.

- [ ] **Step 5: Implement `S`/`E` in `review.js`** inside the existing capture-phase keydown listener, after the `,`
  `.` branch, using the existing `typing(e.target)` guard and no modifier keys:

```js
    if (!e.ctrlKey && !e.altKey && !e.metaKey && !typing(e.target) && (e.key === "s" || e.key === "S" || e.key === "e" || e.key === "E")) {
      e.preventDefault();
      setHere(e.key.toLowerCase() === "s" ? "start" : "end");
    }
```

  `setHere` and `typing` already exist in `review.js`. If `typing` is defined after the listener, move its definition
  above it.

- [ ] **Step 6: Run the checks**
  - Run: `cd review && uv run pytest tests/test_pages.py -q && cd tools && node js-check.mjs && node browser-check.mjs`
  - Expected: PASS.

- [ ] **Step 7: Full check and commit**
  - Run: `bash scripts/check.sh`
  - Expected: exit 0.

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/static/review.js review/tests/test_pages.py review/tools/browser-check.mjs
git commit -m "feat(review): the borders page in the frame; S and E set the borders (ADR 0083)"
```

---

### Task 4: The chapter view in the frame

**Files:**
- Modify: `review/src/fleet_review/pages.py`: `chapter_page` gains `summary: dict`.
- Modify: `review/src/fleet_review/app.py`: the `/chapter/{chapter}` route passes the summary.
- Modify: `review/src/fleet_review/static/chapter.js`: the scene list becomes table rows with a status pill and a
  "Mark choices" button.
- Modify: `review/src/fleet_review/static/review.css`: the `.strip .fill.*` colours.
- Test: `review/tests/test_pages.py`, `review/tools/browser-check.mjs`.

**Interfaces:**
- Produces: `chapter_summary(scenes: list[dict]) -> dict` in `pages.py`.
  - Input: `data["scenes"]` exactly as the `/api/chapter/{chapter}` handler builds it, where each scene has `scene`
    and `state` (`conflict`, `neighbour`, `stale`, `low`, `new`, `done` or `muted`).
  - Output: `{"total": int, "done": int, "to_review": int, "problems": int, "next": str | None}`.
    - `to_review` counts `new`, `low`, `neighbour` and `stale`.
    - `problems` counts `conflict`.
    - `next` is the first scene in list order whose state is not `done` or `muted`.
- `chapter_page(chapter: str, has_table: bool, summary: dict) -> str`.

**Layout:**
- **frame:**
  - status: `("todo", f"{to_review + problems} to review")`, or `("ok", "all confirmed")` when 0;
  - summary: `f"{total} scenes · {done} confirmed · {problems} with a problem"`;
  - primary: `<a class='btn p' href='/scene/{next}'>Review {next} →</a>`. When `next` is None, it is a disabled
    `<button class='btn p' disabled>Review next →</button>` with the reason "Every scene is confirmed".
- **work:** the existing `rows` and `panel` markup. Rename the visible h2 texts to `.sect` style by adding class
  `sect` to each `h2.row-title` (keep the ids). The second "Scenes" title becomes "Scenes in order".
- **rail:**
  - To do: one row per scene in `problems`, then one per scene in `to_review`, with href `/scene/{scene}`. Build it
    server-side from the same `scenes` list;
  - links: the story bible (`/chapter/{chapter}/bible`);
  - `fold("How this page works", ...)` holding the old `.sub` sentence and the `#alignment-keys` sentence. Keep
    `id=alignment-keys` on that `<p>`, because `aria-describedby` points at it.
- **CSS strip colours:**
  - `.fill.done` and `.fill.muted`: fill `var(--ink-soft)`;
  - `.fill.new`, `.fill.low`, `.fill.neighbour`, `.fill.stale`: fill `transparent` with `stroke: var(--ink-soft)`,
    `stroke-width: 1.5`;
  - `.fill.conflict`: fill `transparent`, `stroke: var(--conflict)`, `stroke-width: 2`.

  They are SVG rects, so use `fill`/`stroke`, not `background`.
- **`chapter.js` scene list:** keep `#scene-list` as the container. Render, still per scene, the cells scene link,
  state pill (`pill ok` for done/muted, `pill bad` for conflict, else `pill todo`, with the text from
  `STATE_WORDS`), and the choices cell. The choices cell shows:
  - `none` when `markOf(scene).none`;
  - `N choice lines` when keys exist;
  - otherwise a `<button type=button class=btn>Mark choices</button>`, which, when clicked, replaces itself with the
    existing `sceneChoiceControls(sc)` element.

  After the choices cell comes the Listen link. Keep each row an `li` inside `#scene-list`, laid out as a 5-column
  grid in CSS (`.scene-list li { display: grid; grid-template-columns: 8rem 10rem 1fr auto; }`), so `browser-check`'s
  existing selectors on `#scene-list li` keep working.

- [ ] **Step 1: Write the failing tests**

```python
def test_chapter_summary_counts_and_picks_the_next_scene():
    from fleet_review.pages import chapter_summary

    s = chapter_summary(
        [
            {"scene": "a", "state": "done"},
            {"scene": "b", "state": "conflict"},
            {"scene": "c", "state": "new"},
            {"scene": "d", "state": "muted"},
        ]
    )
    assert s == {"total": 4, "done": 1, "to_review": 1, "problems": 1, "next": "b"}


def test_chapter_summary_with_everything_confirmed_has_no_next():
    from fleet_review.pages import chapter_page, chapter_summary

    s = chapter_summary([{"scene": "a", "state": "done"}])
    html = chapter_page("d1", True, s)
    assert s["next"] is None and "Every scene is confirmed" in html and "disabled" in html
```

- [ ] **Step 2: Run them to see them fail**
  - Run: `cd review && uv run pytest tests/test_pages.py -q -k chapter_summary`
  - Expected: FAIL.

- [ ] **Step 3: Implement** `chapter_summary`, the new `chapter_page` signature, and the route change. The route
  gets the scene list the same way `/api/chapter/{chapter}` does: call the same helper, don't copy its logic. Then
  update any other caller of `chapter_page` (`grep -rn "chapter_page(" review/`).

- [ ] **Step 4: Implement the CSS and `chapter.js` changes.**

- [ ] **Step 5: Add a browser step** on `/chapter/d1`:
  - the primary `.btn.p` links to a `/scene/` that is not in a `done` state;
  - `#scene-list li .pill` exists for every scene;
  - clicking a "Mark choices" button shows the existing choice inputs (`.choice-marks`) in that row;
  - no `.strip .fill` has a computed `fill` other than `none`/transparent or the ink-soft colour, except a conflict's
    stroke.

- [ ] **Step 6: Run the checks**
  - Run: `cd review && uv run pytest -q && cd tools && node js-check.mjs && node browser-check.mjs`
  - Expected: PASS.

- [ ] **Step 7: Full check and commit**
  - Run: `bash scripts/check.sh`
  - Expected: exit 0.

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.css review/tests/test_pages.py review/tools/browser-check.mjs
git commit -m "feat(review): the chapter view in the frame: next scene on top, ink and one red in the band (ADR 0083)"
```

---

### Task 5: The listening room in the frame, plus Mark texts reviewed

**Files:**
- Modify: `review/src/fleet_review/pages.py`: `listen_page`.
- Modify: `review/src/fleet_review/static/listen-panel.js` and/or `listen.js` (wherever the room's settings and
  texts live: grep for `sw-` and `speech-log`).
- Modify: `review/src/fleet_review/static/review.css`.
- Test: `review/tests/test_pages.py` or the existing listen tests file (`grep -ln listen_page review/tests`),
  `review/tools/listen-check.mjs`.

**Interfaces:**
- Consumes: `frame`, `pill`, `rail_section`, `fold`, `kbd`. The existing endpoint `POST /api/scene/{s}/pass2v2` with
  body `{"action": "texts", "entries": [{"id", "brief", "full", ...}]}`. Read `save_pass2v2` in `app.py` for the
  exact entry shape it validates, and send the same shape the pass 2 page's Save texts sends (`pass2.js`).
- Produces: `#mark-reviewed` (the primary button). JS state `room.dirty`, true while a text in the room is edited and
  not saved. If the room already tracks this under another name, use that.

**Layout:**
- **frame primary:**
  - `<button id=play-start class=btn>Play from start</button>`;
  - `<button id=mark-reviewed class='btn p'>Mark texts reviewed</button>`;
  - `primary_why` "Play the scene through once with a voice first: reviewed means you heard every text in place.";
  - the server renders `#mark-reviewed` disabled with the reason "No pass 2 draft for this scene yet" when the scene
    has no pass2-v2 draft. Use the same check the pass 2 page uses: `load_v2(scene)` in `app.py`. Pass a
    `has_v2: bool` into `listen_page`.
- **work:** the stage (video, readout, overlap track and legend), then "Spoken, in order" (`#speech-log`, unchanged
  id), then "Not placed". Each section gets a `.sect` label.
- **rail:**
  - `rail_section("Pacing", ...)` (open) and `rail_section("Voice", ...)` (open): voice, rate, Save speech rate;
  - `rail_section("Keys", ...)`;
  - `fold(f"The mod's open choices ({n})", ...)` holding every other `sw-*` control with its ADR note;
  - `fold("How this page works", ...)` holding the box-close-times sentence.

  Every `sw-*` id stays.
- **JS:**
  - `#mark-reviewed` posts the room's current texts with `action: "texts"`. On 2xx it shows the toast "Texts marked
    reviewed", and the header pill becomes `reviewed` (`pill ok`). On an error it shows the server's message in the
    toast;
  - while `room.dirty`, the button is disabled and `.why` reads "Save your text edits first.";
  - `#play-start` seeks to 0 and plays.

- [ ] **Step 1: Write the failing pytest tests**

```python
def test_listen_page_has_mark_reviewed_as_its_one_primary():
    html = _listen_html(has_v2=True)
    assert html.count("class='btn p'") == 1 and "id=mark-reviewed class='btn p'>" in html


def test_mark_reviewed_is_disabled_without_a_pass2_draft():
    html = _listen_html(has_v2=False)
    assert (
        "id=mark-reviewed class='btn p' disabled" in html
        and "No pass 2 draft for this scene yet" in html
    )
```

  `_listen_html(has_v2)` is a small helper in the test file. It builds a `SceneView` the way the existing
  `listen_page` test does (`grep -n "listen_page(" review/tests`) and returns `listen_page(view, has_v2=has_v2)`.

- [ ] **Step 2: Run them to see them fail**
  - Run: `cd review && uv run pytest -q -k mark_reviewed`
  - Expected: FAIL.

- [ ] **Step 3: Implement the layout, the `has_v2` parameter and the route change.**

- [ ] **Step 4: Add the browser steps** to `listen-check.mjs` on `d1-s003`, which has the demo's pass2-v2 draft:
  - edit one text (the file's `type(...)` helper) and assert that `#mark-reviewed` is disabled and `.why` contains
    "Save your text edits first";
  - save the edit the way the room saves, then click `#mark-reviewed`. Assert the toast says "Texts marked reviewed"
    and the pass 2 page `/scene/d1-s003/pass2` now shows the texts as reviewed. Use the same marker the existing
    pass 2 checks read; grep `listen-check.mjs` and `browser-check.mjs` for `reviewed`.

- [ ] **Step 5: Implement the JS** and run the checks
  - Run: `cd review && uv run pytest -q && cd tools && node js-check.mjs && node listen-check.mjs && node browser-check.mjs`
  - Expected: PASS.

- [ ] **Step 6: Full check and commit**
  - Run: `bash scripts/check.sh`
  - Expected: exit 0.

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/ review/tests/ review/tools/listen-check.mjs
git commit -m "feat(review): the listening room in the frame; texts are marked reviewed where they are heard (ADR 0083)"
```

---

### Task 6: Pass 2, queue and history primaries; screenshots

**Files:**
- Modify: `review/src/fleet_review/pages.py`: `pass2_page`, `queue_page`, `history_page`.
- Modify: `review/tools/capture.mjs`: capture every page, with `d1-s003` for pass 2 and the listening room.
- Test: `review/tests/test_pages.py`.

**Layout:**
- **pass 2:** the primary is the existing `#save-texts`, made `class='btn p'`. `#save-importance` and
  `#save-verdicts` stay as plain buttons in the work area.
- **queue:** the primary is `<a class='btn p' href='/next'>Next scene →</a>` when items exist. The rail lists the
  chapter links (moved from `.chapters`) and the agreement table, as `rail_section("Model agreement", ...)`.
- **history:** no primary.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("which", ["queue", "pass2"])
def test_page_has_exactly_one_primary(which, data, store):
    html = _render(which, data, store)
    assert html.count("class='btn p'") == 1
```

  `_render` builds the page the way the existing tests in this file do:
  - queue: `queue_page([QueueItem(...)], {})`;
  - pass2: copy the existing pass 2 page test's setup (`grep -n "pass2_page(" review/tests`).

- [ ] **Step 2: Run it to see it fail, implement, and run it to see it pass**
  - Run: `cd review && uv run pytest tests/test_pages.py -q -k exactly_one_primary`

- [ ] **Step 3: Update `capture.mjs`** so it writes, for light and dark at 1440 and 900 px wide, these pages:
  - `queue`
  - `scene-d1-s006`
  - `chapter-d1`
  - `bible-d1`
  - `pass2-d1-s003`
  - `listen-d1-s003`
  - `history-d1-s003`

  Use the file's existing `shot()` and theme helper (`b.theme`).

- [ ] **Step 4: Run the capture** into the session scratchpad
  - Run: `node review/tools/capture.mjs "$SCRATCH/after"`
  - Then on main (`git stash` is forbidden: use a second worktree of `origin/main`), run the same into
    `"$SCRATCH/before"` with main's own `capture.mjs`.
  - Report both folder paths. Do not commit the images.

- [ ] **Step 5: Full check and commit**
  - Run: `bash scripts/check.sh`
  - Expected: exit 0.

```bash
git add review/src/fleet_review/pages.py review/tools/capture.mjs review/tests/test_pages.py
git commit -m "feat(review): pass 2, queue and history in the frame; capture every page (ADR 0083)"
```

---

## After the tasks (controller)

1. A fresh UI review against the two mockups and the spec, using the Task 6 screenshots. The `ui-reviewer` agent's
   Playwright MCP is configured for another project only, so use a fresh general-purpose agent with the screenshot
   paths instead.
2. The final whole-branch review (most capable model).
3. The PR `feat/review-design` → main, held for the maintainer, merged with a merge commit.
4. A `docs/learning-log.md` entry: what changed, the before/after, and any check that needed editing and why.
