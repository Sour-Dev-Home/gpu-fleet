# Borders page in the design system: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The scene border editor (`/scene/{scene}`) follows the approved "After" board: an invalid border shows one
red line on the row that caused it, a disabled Save shows only its blocker, no consequence line, 40px stage buttons
with 3:1+ edges, "moved" in words at 4.5:1+, game events in one amber on both pages, and times as `1:30.00` with frame
numbers in a closed "Exact frames" fold (ADR 0093, Borders items 1-7).

**Architecture:** No server change. A new pure script `borders-plan.js` (global `BordersPlan`) holds the clock
format, the "moved" words and the save/error state, tested in Node by `review/tools/js-check.mjs`. `pages.py` renders
the new markup (header, how fold, border rows with an error slot, Exact frames fold, rail without counts);
`review.js` `borders()` draws it through `BordersPlan`. `review.css` gets the few rules the markup needs.

**Tech Stack:** Python 3.11, FastAPI, plain browser JavaScript (no npm), pytest, Node 22 (`node:test`), headless
Edge through `review/tools/cdp.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-07-pages-redesign-design.md`, section "Borders (`/scene/{scene}`)"
(items 1-7, "Controls, old → new", "Data and endpoints", "Keyboard and narrow screens") and the Verification line
"`browser-check.mjs`: borders error on the End row; save returns to the queue with Undo". The approved board is
outside the repo (the controller has it); its live mockup is the visual reference. Design rules:
`.claude/skills/fleet-design/SKILL.md`.

## Global Constraints

- Python tests from `review/`: `uv run pytest tests/<file>.py -q`. Node pure checks: `node review/tools/js-check.mjs`.
  Browser checks (`browser-check.mjs`) only in Task 3, and **never two browser runs at once**. `scripts/check.sh`
  runs once, by the controller, at the end.
- Every behaviour change has a test that is red without it.
- No server or API change: `POST /api/scene/{scene}/borders` (`confirm`, `save`) and `POST /api/scene/{scene}/card`
  unchanged. Saves keep returning to `/` through `backToQueue(said, recorded)` (the queue shows the toast with Undo).
- Exact copy: reasons `No border moved`, `Fix the end first`, `Fix the start first`; row errors `Before the start`
  (End row), `After the end` (Start row); dirty `Not saved`; moved `6.00 s earlier` / `6.00 s later`; summary
  `Machine borders`, `Your borders`, `Proposed borders`, mixed `Start yours, end machine` (words machine / yours /
  proposed); fold `Exact frames` with rows `Playhead`, `Start`, `End`, `Machine confidence`; card while blocked
  `Confirm the borders to open the scene card.`; kicker `Scene d1-s006`; rail link `History` (no count); tick titles
  `cut` / `game event`; ghost titles `machine start` / `machine end`; slider `aria-valuetext` `start 1:30.00`.
- Clock: `m:ss.ss` from rounded centiseconds (59.999 s → `1:00.00`, never `0:60.00`); the window readout is
  `window 0:00 – 1:00` (whole seconds, `leftovers.clock`).
- Design rules: one enabled `.btn.p`; a disabled control's reason visible and linked by `aria-describedby`, shown only
  while disabled; no line saying what a button will do; controls 40px; text 4.5:1, edges 3:1 in both themes and on
  the stage; no pulse; `--fleet-conflict` is the stage's problem colour; `--fleet-event` / `--event` are game events.
- The leftover page (ADR 0090) shares `_stage` and `borders()`: it keeps its `#dirty` reason under the stage
  ("the start must be before the end", read by `leftover.js`) and shows no row error; it gets the clock, the moved
  words and the Exact frames fold (without the confidence row) like the scene page.
- Invented demo data only; no absolute user paths; never read footage.
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- ADR 0093 stays **Proposed**.

## Review Focus

1. A border moved and moved back to its saved value: Save disabled again, "No border moved", no moved words, no
   "Not saved" (pinned in Task 1 `state` test and Task 3 browser check).
2. An invalid pair made by the **start** (start dragged past the end): the error on the Start row ("After the end"),
   the reason "Fix the start first" (Task 1 and Task 3).
3. Times near a minute boundary and sub-centisecond moves: `clock(59.999)` is `1:00.00`; a move below half a frame
   shows no words (Task 1).
4. Narrow screen (390): the header's buttons, reason and "Not saved" wrap without overflow; the border row's tools
   wrap under the times (Task 3 browser check at 390 and the controller's screenshots).
5. The leftover page still works: its reason under the stage, no row error, trimming shows "2.00 s later" (Task 3
   leftover checks).

---

### Task 1: `borders-plan.js`, the pure rules

**Files:**
- Create: `review/src/fleet_review/static/borders-plan.js`
- Modify: `review/src/fleet_review/pages.py` (`assets()` lists it; `_page` loads it before `review.js`)
- Test: `review/tools/js-check.mjs` (new tests), `review/tests/test_frame.py` (load order)

**Interfaces:**
- Produces `BordersPlan` (global, classic script, same IIFE shape as `toast-plan.js`):
  - `clock(t: number) -> string`: `m:ss.ss`, from `Math.round(t * 100)` centiseconds.
  - `moved(delta: number) -> string`: `""` when `Math.abs(delta) < 1 / 120` (half a frame), else
    `` `${Math.abs(delta).toFixed(2)} s ${delta < 0 ? "earlier" : "later"}` ``.
  - `state({start, end, savedStart, savedEnd, last}) -> {bad, dirty, why, error}` where `last` is `"start"` or
    `"end"` (the border moved last); `bad = start >= end`; `dirty` = either border differs from its saved value by
    more than 0.0005; `why` = `bad ? "Fix the <last> first" : dirty ? "" : "No border moved"`;
    `error` = `bad ? {row: last, text: last === "end" ? "Before the start" : "After the end"} : null`.

- [ ] **Step 1: Write the failing tests** in `review/tools/js-check.mjs`, after the toast-plan tests:

```js
// borders-plan.js: the border editor's clock, moved words and save state (ADR 0093)
const BP = load("borders-plan.js").BordersPlan;
test("the clock reads m:ss.ss and never shows 60 seconds", () => {
  assert.equal(BP.clock(90), "1:30.00");
  assert.equal(BP.clock(5.5), "0:05.50");
  assert.equal(BP.clock(59.999), "1:00.00");
  assert.equal(BP.clock(0), "0:00.00");
  assert.equal(BP.clock(754.126), "12:34.13");
});
test("moved is in words, empty below half a frame", () => {
  assert.equal(BP.moved(-6), "6.00 s earlier");
  assert.equal(BP.moved(0.25), "0.25 s later");
  assert.equal(BP.moved(0.004), "");
  assert.equal(BP.moved(0), "");
});
test("the save state: untouched, moved, moved back, invalid by end and by start", () => {
  const base = { start: 10, end: 30, savedStart: 10, savedEnd: 30, last: "end" };
  assert.deepStrictEqual(plain(BP.state(base)), { bad: false, dirty: false, why: "No border moved", error: null });
  assert.deepStrictEqual(plain(BP.state({ ...base, end: 25 })), { bad: false, dirty: true, why: "", error: null });
  assert.deepStrictEqual(plain(BP.state({ ...base, end: 30.0002 })).dirty, false);
  assert.deepStrictEqual(plain(BP.state({ ...base, end: 8 })),
    { bad: true, dirty: true, why: "Fix the end first", error: { row: "end", text: "Before the start" } });
  assert.deepStrictEqual(plain(BP.state({ ...base, start: 31, last: "start" })),
    { bad: true, dirty: true, why: "Fix the start first", error: { row: "start", text: "After the end" } });
  assert.equal(BP.state({ ...base, start: 30, savedStart: 30, savedEnd: 30 }).bad, true); // equal is invalid
});
```

Also add `"borders-plan.js"` to the list in the test "every static script of the toast and the leftover page parses".

In `review/tests/test_frame.py`, next to the toast-plan load-order assertion (line ~340), add:

```python
    assert html.index("/static/borders-plan.js") < html.index("/static/review.js")
    assert "borders-plan.js" in assets()
```

- [ ] **Step 2: Run them and see them fail**

Run: `node review/tools/js-check.mjs 2>&1 | tail -15` (check the `# fail` line) and
`cd review && uv run pytest tests/test_frame.py -q`. Expected: the borders-plan tests fail (file missing), the
frame test fails.

- [ ] **Step 3: Write `borders-plan.js`**

```js
// The border editor's pure rules (ADR 0093), so review/tools/js-check.mjs can test them; review.js does the DOM.
"use strict";
(function (root) {
  const HALF_FRAME = 1 / 120; // the previews are 60 fps
  // m:ss.ss from rounded centiseconds, so 59.999 s reads 1:00.00, not 0:60.00
  function clock(t) {
    const cs = Math.round(t * 100), m = Math.floor(cs / 6000), rest = cs - m * 6000;
    return `${m}:${String(Math.floor(rest / 100)).padStart(2, "0")}.${String(rest % 100).padStart(2, "0")}`;
  }
  function moved(delta) {
    return Math.abs(delta) < HALF_FRAME ? "" : `${Math.abs(delta).toFixed(2)} s ${delta < 0 ? "earlier" : "later"}`;
  }
  // last: the border moved last ("start" or "end"); the error sits on its row
  function state({ start, end, savedStart, savedEnd, last }) {
    const bad = start >= end;
    const dirty = Math.abs(start - savedStart) > 0.0005 || Math.abs(end - savedEnd) > 0.0005;
    const why = bad ? `Fix the ${last} first` : dirty ? "" : "No border moved";
    const error = bad ? { row: last, text: last === "end" ? "Before the start" : "After the end" } : null;
    return { bad, dirty, why, error };
  }
  root.BordersPlan = { clock, moved, state };
})(typeof window !== "undefined" ? window : globalThis);
```

In `pages.py`: add `"borders-plan.js"` to `assets()` (the line with `"leftover.js"`), and in `_page` load it right
after `toast-plan.js`:
`f"<script src='{asset_url('borders-plan.js')}'></script>"`.

- [ ] **Step 4: Run the tests and see them pass**

Same commands; expected all pass (`# fail 0`, pytest green). Also `uv run pytest tests/test_pages.py -q` stays green.

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/static/borders-plan.js review/src/fleet_review/pages.py review/tools/js-check.mjs review/tests/test_frame.py
git commit -m "feat(borders): borders-plan.js, the clock, moved words and save state (ADR 0093)"
```

### Task 2: the page's markup (`pages.py`), the styleguide entries and the D7 word

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`frame`, `_border_row`, `_stage`, `_border_keys`, `scene_page`,
  `_card`, `leftover_page`), `review/src/fleet_review/app.py` (`scene_page` stops passing `saves`)
- Modify: `review/src/fleet_review/styleguide.py` (D7 page list `"bible, names, queue"`; R2 page list `"pass 2"`;
  the "moved" sample `6.00 s earlier`)
- Test: `review/tests/test_pages.py`, `review/tests/test_leftover_app.py` if a needle there changes,
  `review/tests/test_styleguide*.py` if one pins those strings (grep first)

**Interfaces:**
- Consumes: nothing from Task 1 at render time.
- Produces (Task 3's `review.js` relies on these ids and classes):
  - header `.primary`: `#confirm` (`btn p`), `#save` (`btn`, disabled, `aria-describedby=save-why`),
    `<span id=save-why class=reason>No border moved</span>`, `<span id=dirty class=dirty hidden>Not saved</span>`;
    no `.why` span on the scene page.
  - `frame(..., how: str = "")`: when given, `<details class=how><summary>How this page works</summary>{how}</details>`
    right after `.phead`, before the columns.
  - each border row: `<div class=border-row id=row-{name}>` with `<span class=border-name>`,
    `<output id={name}-label for={name} class=num>`, `<span class=state><span id={name}-moved class=moved hidden>
    </span><span id={name}-bad class=invalid hidden></span></span>`, then the `.tools` buttons (unchanged).
  - stage readout: `<span>Playhead <b id=playhead class=num></b></span><span class=dim>window 0:00 &ndash; 1:00</span>`.
  - after the rows, inside `.stage`: `<details class=frames><summary>Exact frames</summary><dl><dt>Playhead</dt>
    <dd id=f-head class=num></dd><dt>Start</dt><dd id=f-start class=num></dd><dt>End</dt><dd id=f-end class=num></dd>`
    plus, on the scene page only, `<dt>Machine confidence</dt><dd>{confidence}</dd>`, then `</dl></details>`.

- [ ] **Step 1: Write the failing tests** in `review/tests/test_pages.py` (keep the `_view`, `scene_views`,
  `load_scenes` helpers already used there):

```python
def test_borders_header_says_whose_borders_and_no_consequence(data, store):
    view = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(view, None, False)
    head = html[: html.index("class=cols") if "class=cols" in html else html.index("class='cols")]
    assert "<p class=kick>Scene ch1-s002</p>" in head  # no event id, no kind words
    assert "<span>Machine borders</span>" in head
    assert "confidence" not in head and "start from" not in head
    assert "class=why" not in head and "keeps" not in html
    assert "<span id=dirty class=dirty hidden>Not saved</span>" in head
    assert "<details class=how><summary>How this page works</summary>" in html
    assert (
        html.index("<details class=how>") < html.index("class=cols")
        if "class=cols" in html
        else True
    )


def test_borders_summary_follows_the_origins(data, store):
    sha = load_scenes(data)[0].source_sha256
    store.add("ch1-s002", "border.start", "set", 11.0, based_on=sha)
    view = scene_views(load_scenes(data, store), store)["ch1-s002"]
    assert "<span>Start yours, end machine</span>" in scene_page(view, None, False)
    store.add("ch1-s002", "border.end", "set", 29.0, based_on=sha)
    view = scene_views(load_scenes(data, store), store)["ch1-s002"]
    assert "<span>Your borders</span>" in scene_page(view, None, False)


def test_border_rows_have_an_error_slot_and_frames_sit_in_a_closed_fold(data, store):
    html = scene_page(scene_views(load_scenes(data), store)["ch1-s002"], None, False)
    for n in ("start", "end"):
        assert f"<div class=border-row id=row-{n}>" in html
        assert (
            f"<span id={n}-moved class=moved hidden></span><span id={n}-bad class=invalid hidden></span>"
            in html
        )
    assert "<details class=frames><summary>Exact frames</summary>" in html
    assert "<details class=frames open" not in html
    assert "<dt>Machine confidence</dt>" in html
    assert "window 0:00 &ndash; 1:00" in html
    assert "id=f-head" in html and "id=f-start" in html and "id=f-end" in html


def test_borders_rail_history_has_no_count_and_the_card_waits_for_confirm(data, store):
    # import card_state and draft the way the test at line ~839 does (local imports)
    view = scene_views(load_scenes(data), store)["ch1-s002"]
    html = scene_page(view, card_state(view, draft(), store), widen=False)
    assert ">History</a>" in html and "saves)" not in html
    rail = html[html.index("class=rail") :]
    assert "How this page works" not in rail
```

For the card: find the existing test that builds a blocked card (grep `Confirm the borders first` in tests; if none,
add one using `card_state` on an unconfirmed view, as `test_pages.py:846` does) and assert
`"<p class=empty>Confirm the borders to open the scene card.</p>"`.

Update the existing tests this changes, keeping their intent:
- `test_borders_header_has_origin_and_confidence_and_history_has_a_count` (line ~399): delete it (replaced above).
- `test_scene_page_kicker_words` (line ~958): keep the `KIND_WORDS` assertion (the chapter neighbour lines still use
  it); assert the kicker is `Scene ch1-x001</p>` and `Scene ch1-s002</p>` (no kind words).
- `test_scene_page_carries_the_slider_data`: the `"15.0"` needle, if it came from the window readout, becomes the
  clock form; check what it matched before changing it.
- Leftover tests: the leftover's Exact frames fold has no `Machine confidence` row; its `#dirty` stays under the stage.

In `review/tests/test_styleguide*.py` (grep for `D7`, `R2`, `moved +12`): if nothing pins them, add to the styleguide
test file:

```python
def test_drift_page_lists_name_every_page_they_reach():
    from fleet_review.styleguide import DRIFT

    pages_of = {d.id: d.page for d in DRIFT}
    assert pages_of["D7"] == "bible, names, queue"  # ul.todo a:hover reaches the bible rail
    assert pages_of["R2"] == "pass 2"  # the borders page lost its consequence line (ADR 0093)
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_styleguide*.py -q`. Expected: the new tests fail.

- [ ] **Step 3: Implement**

`frame()`: add the keyword `how: str = ""`; after `head`, insert
`f"<details class=how><summary>How this page works</summary>{how}</details>" if how else ""` before the columns div.

`_border_row(name, label, goto)`:

```python
    return (
        f"<div class=border-row id=row-{name}><span class=border-name>{label}</span>"
        f"<output id={name}-label for={name} class=num></output>"
        f"<span class=state><span id={name}-moved class=moved hidden></span>"
        f"<span id={name}-bad class=invalid hidden></span></span>"
        f"<span class=tools><button data-goto={name}>{goto} {name}</button>"
        f"<button data-set={name}>Set {name} here</button></span></div>"
    )
```

`_stage(src, lo, hi, *, leftover, confidence: str = "")`: readout
`f"<div class=readout><span>Playhead <b id=playhead class=num></b></span><span class=dim>window {clock(lo)} &ndash; {clock(hi)}</span></div>"`
(`clock` from `leftovers`, already imported or import it); after the two rows append

```python
"<details class=frames><summary>Exact frames</summary><dl>"

"<dt>Playhead</dt><dd id=f-head class=num></dd><dt>Start</dt><dd id=f-start class=num></dd>"
"<dt>End</dt><dd id=f-end class=num></dd>"
+(f"<dt>Machine confidence</dt><dd>{esc(confidence)}</dd>" if confidence else "")
+"</dl></details>"
```

`_border_keys()`: `S` line reads "set the start at the playhead".

`scene_page`: drop the `saves` parameter (and `saves=` in `app.py`); kicker `f"Scene {s.scene}"`; summary from a
helper

```python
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
    w = lambda o: _ORIGIN_WORD.get(o, o)  # noqa: E731
    return f"Start {w(start)}, end {w(end)}"
```

primary = `#confirm`, `#save`, `#save-why` (as today) + `"<span id=dirty class=dirty hidden>Not saved</span>"`; no
`primary_why`; `how=` the existing how text minus its last sentence ("The header says where each border came
from."), reworded without consequence lines:
`"<p>Move a border with its slider, a Set button or the S and E keys, then save. If the machine's borders already fit, confirm them.</p><p>Snap pulls a border to the nearest cut or game event.</p>"`;
rail = Keys + This scene (History link text `History`, no count; listen-hint unchanged); the borders section no
longer holds `<p><span id=dirty ...>`; keep `<span id=status class=sr-only aria-live=polite></span>` in the
section. Pass `confidence=s.confidence` to `_stage`. Keep the work order `borders + runs + card`.

`_card` blocked: `"<section id=card class=card><h2>Scene card</h2><p class=empty>Confirm the borders to open the scene card.</p></section>"`.

`leftover_page`: unchanged apart from what `_stage` and `_border_row` now render (no confidence row; its
`<p><span id=dirty class=dirty hidden></span></p>` stays under the stage).

`styleguide.py`: D7 `"bible, names, queue"`; R2 `"pass 2"`; the "moved" cell text `6.00 s earlier`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_leftover_app.py tests/test_frame.py tests/test_styleguide*.py tests/test_app*.py -q`, then the whole Python suite once: `uv run pytest -q -x` (expect all green; fix any test that pinned the old copy, keeping its intent).

- [ ] **Step 5: Commit**

```bash
git add -A review/src review/tests
git commit -m "feat(borders): rows with an error slot, Exact frames fold, plain kicker and summary, no consequence line (ADR 0093)"
```

### Task 3: `review.js` draws it, the CSS, and the browser checks

**Files:**
- Modify: `review/src/fleet_review/static/review.js` (`borders()`)
- Modify: `review/src/fleet_review/static/review.css`
- Test: `review/tools/browser-check.mjs` (the scene and leftover sections, lines ~93-330)

**Interfaces:**
- Consumes: `BordersPlan.clock/moved/state` (Task 1); the ids and classes from Task 2.
- Produces: nothing later tasks use.

- [ ] **Step 1: Update `browser-check.mjs` first (red against today's `review.js`)**

In the `/scene/d1-s006` section:
- `state()` reads `endLabel` and `playhead`: assert `/^\d+:\d\d\.\d\d$/` (clock) instead of `frame N (...)`; the
  per-focus playhead check compares `f-head`'s text to `String(Math.round((s.from + s.t) * 60))`.
- "a screen reader hears the end slider": `spoken === "end " + BordersPlan.clock(s.end)` (evaluate `BordersPlan`
  in the page).
- The invalid case (Set end at 20): expect `save` and `confirm` disabled, `why === "Fix the end first"`,
  `#end-bad` shown with text `Before the start`, `#start-bad` hidden, `#dirty` **hidden**, both `.moved` hidden, and
  no element under `#borders` with text `the start must be before the end`.
- New: drag the start past the end by slider (`start.value = end + 2; dispatch input`) with Snap off: `#start-bad`
  shows `After the end`, `why === "Fix the start first"`, `#end-bad` hidden; then put it back.
- The S-key primary check: `prim.why` is gone; assert `!document.querySelector('.phead .why')`, `#dirty` shown with
  text `Not saved`, and `#start-moved` matches `/^\d+\.\d\d s (earlier|later)$/`.
- Moved back: set the start back to its saved value by slider: Save disabled, `why === "No border moved"`, `#dirty`
  hidden, `#start-moved` hidden.
- After the Save → queue check, add Looks right: go to `/scene/d1-s007`, click `#confirm`, expect `/` and the toast
  starting `Confirmed the borders of d1-s007.` with `#toast .undo`; press `u` and expect the scene not confirmed again
  (`fetch('/scene/d1-s007').then(r => r.text()).then(t => !t.includes(">confirmed<"))`, or the pill class the page
  uses for an unreviewed scene).
- The History link check becomes `text === "History"`.
- Stage buttons: for `[data-set=start]`, `getBoundingClientRect().height >= 40`.
- Tick titles: every `#ticks .tick` title is `cut` or `game event`; the ghosts' titles are `machine start`,
  `machine end`.
- The Exact frames fold is closed on load (`!document.querySelector('details.frames').open`).

In the leftover section: the trimmed check expects `trimmed.moved === "2.00 s later"`; add: with the start past the
end, `#dirty` under the stage reads `the start must be before the end` and `#start-bad`/`#end-bad` stay hidden.

Run `node review/tools/browser-check.mjs 2>&1 | tail -40` (it starts its own demo; check its summary line, not the
exit of `tail`; use `set -o pipefail`). Expected: the new and changed checks fail.

- [ ] **Step 2: Rewrite the drawing in `borders()`**

Keep everything else in `borders()` (keys, snap, goto, setHere, send, beforeunload). Changes:
- `let last = "end";` — the slider `input` handler sets `last = name`; `setHere(name)` sets `last = name`.
- Ticks: `d.title = t.kind === "cut" ? "cut" : "game event";` ghosts: `g.title = "machine " + n;`.
- `show()`:

```js
  function show() {
    for (const n of ["start", "end"]) {
      const t = +sliders[n].value;
      document.getElementById(n + "-label").textContent = BordersPlan.clock(t);
      sliders[n].setAttribute("aria-valuetext", `${n} ${BordersPlan.clock(t)}`);
      document.getElementById("f-" + n).textContent = frameOf(t);
    }
    const a = Math.min(+sliders.start.value, +sliders.end.value), b = Math.max(+sliders.start.value, +sliders.end.value);
    range.style.left = pct(a); range.style.width = `calc(${pct(b)} - ${pct(a)})`;
    const st = BordersPlan.state({ start: +sliders.start.value, end: +sliders.end.value,
                                   savedStart: +sec.dataset.start, savedEnd: +sec.dataset.end, last });
    for (const n of ["start", "end"]) {
      const m = document.getElementById(n + "-moved");
      m.textContent = st.bad ? "" : BordersPlan.moved(+sliders[n].value - +sec.dataset[n]);
      m.hidden = !m.textContent;
      const e = document.getElementById(n + "-bad");
      const mine = !leftover && st.error?.row === n;
      e.hidden = !mine; e.textContent = mine ? st.error.text : "";
    }
    if (leftover) { // no Save here: only the reason for Make it a scene (leftover.js listens for "trim")
      dirtyNote.hidden = !st.bad;
      dirtyNote.textContent = st.bad ? "the start must be before the end" : "";
      sec.dispatchEvent(new Event("trim"));
      return;
    }
    save.disabled = !st.dirty || st.bad; confirm.disabled = st.bad;
    saveWhy.hidden = !save.disabled; saveWhy.textContent = save.disabled ? st.why : "";
    if (st.bad) confirm.setAttribute("aria-describedby", "save-why"); else confirm.removeAttribute("aria-describedby");
    save.classList.toggle("p", st.dirty); confirm.classList.toggle("p", !st.dirty);
    dirtyNote.hidden = !st.dirty || st.bad;
  }
```

- Remove `why`/`whyText` and the `You moved …` line. `dirty()` (used by `beforeunload`) stays.
- `showPlayhead`: `playhead.textContent = BordersPlan.clock(t); document.getElementById("f-head").textContent = frameOf(t);`.
- `send`: `status.textContent` stays; the `.then` keeps `backToQueue(...)`.

- [ ] **Step 3: CSS in `review.css`** (next to `.border-row`, `.stage button`, `.tick-evt`):

```css
.border-row .state { min-width: 8rem; }
.border-row output { min-width: 5rem; }       /* was 12rem for "frame N (s)"; the clock is short */
.invalid { color: var(--conflict); font-weight: 600; font-size: var(--step--1); }
.stage .invalid { color: var(--fleet-conflict); }
.stage button { min-height: 40px; }           /* canonical size, stated on the stage too */
.stage details.frames { border-top: 1px solid var(--fleet-line); font-size: var(--step--1); }
.stage details.frames > summary { min-height: 40px; display: flex; align-items: center; cursor: pointer;
  color: var(--fleet-ink); font-weight: 600; }
.stage details.frames dl { display: grid; grid-template-columns: auto 1fr; gap: var(--space-1) var(--space-4);
  margin: 0 0 var(--space-3); color: var(--fleet-dim); }
.stage details.frames dd { margin: 0; color: var(--fleet-ink); }
.phead .dirty { flex-basis: auto; }
```

and change `.tick-evt { stroke: var(--accent); }` (the chapter strip) to `stroke: var(--event);`. `.border-name` stays
`--fleet-scene` (the scene colour, a legend meaning). If `--space-1` does not exist, use `var(--space-2)`.

- [ ] **Step 4: Run the checks and see them pass**

`node review/tools/js-check.mjs` (fail 0), then `node review/tools/browser-check.mjs` (its summary: 0 failed). Then
`node review/tools/design-check.mjs` (0 failed; the borders pages are in its list). Never two browser runs at once.

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/static/review.js review/src/fleet_review/static/review.css review/tools/browser-check.mjs
git commit -m "feat(borders): the error on its row, moved in words, clock times, frames in a fold, one amber for events (ADR 0093)"
```

## After the tasks (controller)

`scripts/check.sh` once; screenshots with `review/tools/capture.mjs` (light/dark, 1280/390) compared against the
board; a learning-log entry; merge `--no-ff` into `feat/rebuild`.
