# Chapter page in the design system: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The chapter view (`/chapter/{chapter}`) follows the approved re-mock: two columns (the strip and the scenes
list, beside one sticky detail panel for the selection: a scene, a leftover, a skipped stretch or a line), the whole
row as the click target with ▶ Listen on hover/focus/selection/touch, Mark choices as a form in the panel with Undo,
no To do/Links rail, no acceptance plot (its flag becomes the scene's note), the alignment plot in a closed Timing
details fold, time ranges in rows, green confirmed blocks, and a selected leftover showing the queue's gap-card
decision block (ADR 0093, Chapter section; ADR 0090; ADR 0092).

**Architecture:** No API change: `GET /api/chapter/{chapter}` already carries scenes, lines, acceptance, leftovers and
skipped. A new pure script `chapter-plan.js` (global `ChapterPlan`) holds the words, the time ranges, the acceptance
note, the story-order items, the URL hash and the narrow-screen anchor, tested in Node by `js-check.mjs`. `pages.py`
renders the new shell, and one `<template>` per leftover holding the **same** decision block the queue card renders
(`leftover_block` + `leftover_choices` + Skip for now). The queue's leftover wiring (choices, 409, quotes) and its
pending-toast restore move from `queue.js` into shared functions in `review.js`, used by both pages. `chapter.js` is
rewritten to draw the strip as HTML buttons, the rows, the panel kinds and the plot in the fold. A new browser check
`chapter-check.mjs` replaces the chapter part of `browser-check.mjs`.

**Tech Stack:** Python 3.11, FastAPI, plain browser JavaScript (no npm), pytest, Node 22 (`node:test`), headless
Edge through `review/tools/cdp.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-07-pages-redesign-design.md`, sections "Shared pieces" (the player, the
toast with Undo, the chapter rows of the Undo table) and "Chapter (`/chapter/{chapter}`)" (items 1-5, The panel,
Controls old → new, Data and endpoints, Keyboard and narrow), and the Verification lines "chapter shell: no rail;
Queue and Story bible in the nav; no `#acceptance` element" and "a chapter check". The approved mockup lives outside
the repo; the controller gives its path in each brief. Design rules: `.claude/skills/fleet-design/SKILL.md`.

## Global Constraints

- Python tests from `review/`: `uv run pytest tests/<file>.py -q`. Node pure checks: `node review/tools/js-check.mjs`.
  Browser checks only in Tasks 3 and 5, **never two browser runs at once**. `scripts/check.sh` runs once, by the
  controller, at the end.
- Every behaviour change has a test that is red without it.
- No server API change. Endpoints used: `GET /api/chapter/{ch}`, `GET /api/chapter/{ch}/runs`,
  `GET /api/chapter/{ch}/line/{event}/{order}`, `POST /api/chapter/{ch}/choices` (`{scene, keys, none}`),
  `GET /media/{scene}/frame?t=`, `GET /media/leftover/{ch}/{address}/preview`, `POST /api/leftover/{ch}/{address}`
  (`{action}`: before/after/scene/skip), `POST /api/queue/skip` (`{key, on}`), `POST /api/correction/{id}/revert`.
- `chapter.js` never uses `innerHTML`, `outerHTML`, `insertAdjacentHTML` or `document.write` (test_pages enforces
  it); every string goes in with `textContent`. Cloning a server-rendered `<template>` is allowed.
- `chapter.js` keeps `const GOOD = 0.6;` and `const BAND = 2;` at line start (test_pages compares them to Python).
- Exact copy:
  - header: kicker `Chapter`; title `Chapter d1`; pill `N to review` (todo) or `all confirmed` (ok); muted count
    `1 with a problem` / `2 with a problem` only when there is one; primary `Review next →` (a link to the next scene,
    or to the first leftover when no scene is left); while nothing is left a disabled button with the visible reason
    `Every scene is confirmed` linked by `aria-describedby`; no reason line while enabled.
  - nav: `Queue` (`/`) and `Story bible` (`/chapter/<ch>/bible`), no `Next →` on this page.
  - fold `How this page works`: the help sentences, then the facts `8:40 of footage; scenes cover 95% of it.`,
    `1 leftover (8 s).` when there are leftovers, `Story bible: <state>.` when known.
  - strip head `Scenes`, `Whole chapter` disabled with `Not zoomed`; legend `to review`, `confirmed`, `problem`,
    `leftover`, `skipped`, `game event`, `cut`; fold `Timing details`; plot title `Alignment` with
    `video time against script order; hollow: weak match`; list heading `In story order`.
  - ranges `1:24 to 4:12` (whole seconds, floored like `leftovers.clock`).
  - row status words: conflict → `problem` (pill bad); new, low → `to review` (todo); neighbour →
    `neighbour changed` (todo); stale → `stale` (stale); leftover → `to review` (todo); done → a quiet ✓ with
    screen-reader text `confirmed`; anything else → nothing.
  - acceptance note (one per flagged scene, `note conflict`): `The run moved the start 0.07 s from your border.`,
    `The run moved the end 0.07 s from your border.`, both: `The run moved the start 0.05 s and the end 0.07 s from
    your border.` (frames / 60, two decimals, absolute value; only sides with `*_out` true).
  - scene panel: heading = range + pill; `<p class=sub-id>` = scene id; buttons `Open scene`, `▶ Listen`,
    `Mark choices` (unmarked) or `Edit choices` (marked) with the fact `No choices` / `1 choice line` /
    `2 choice lines`; `✓ Confirmed` fact when done; `Lines N` list, each line `0:14` + script-free label
    `Line 3` + `weak match` when its score < GOOD (the payload has no text; the panel never fetches a text per row).
  - Mark choices form: checkbox `No choices`; text field label `Choice lines`, placeholder
    `event:order, comma separated`, disabled with reason `No choices is ticked` while ticked; button
    `Save choice lines` (disabled with the same reason). Toasts: `No choices in 1:24 to 4:12.` /
    `Choices cleared in 1:24 to 4:12.` / `Saved 2 choice lines in 1:24 to 4:12.`, each with Undo; Undo posts the
    previous mark and says `Undone.`.
  - line panel: heading `Line 4`; sub `0:52 in 0:38 to 1:24`; frame; `Script`, `Heard` (fetched); checkbox
    `This line leads to a choice` (disabled with reason `No choices is ticked for this scene` while the scene is
    marked none); toasts `Line 4 marked as a choice.` / `Line 4 unmarked.` with Undo; link `Open at 0:52`
    (`/scene/<s>?at=52.000`); link `▶ Listen`; button `← Back to 0:38 to 1:24`; closed fold `Match details` with
    `Score 0.47, a weak match.` / `Score 0.88.`.
  - leftover panel: heading `Leftover 2:08 to 2:16` with the hatched swatch and pill `to review`; sub
    `In no scene yet`; then the cloned decision block and choices (exact queue markup); then a plain link
    `Open leftover` to its page.
  - skipped panel: heading = range with the muted swatch; sub `Skipped`; frame; fact `Nothing to describe.`; link
    `History` to `/history/<id>`.
  - strip tick titles `cut` and `game event` (no event code).
- Hash: `#s=<scene id or skipped id>`, `#l=<event>:<order>`, `#x=<leftover address>`, values `encodeURIComponent`d.
- Design rules: one enabled `.btn.p` per screen; a disabled control's reason visible and linked, shown only while
  disabled; no line saying what a button will do; controls 40px; text 4.5:1, edges 3:1 both themes; no pulse;
  colours: accent = act here, `--done` = confirmed, `--conflict` = problem, `--event` = game events.
- Invented demo data only; no absolute user paths in the repo; never read footage or view footage frames.
- Commit trailers on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- ADR 0093 stays **Proposed**.

## Review Focus

1. **A selection that no longer exists after a reload** (a leftover made into a scene, a skipped stretch reverted, a
   line from a re-run): the page selects the item covering the old range's midpoint, else the header's next scene,
   else the first item; never a blank panel or a thrown error (Task 1 `resolve` tests; Task 5 leftover walk).
2. **Undo of a choice mark after another mark changed the same scene**: Undo posts the mark captured before *its*
   save, and the panel and row redraw from the answer (Task 4 code; Task 5 check marks twice, undoes once).
3. **Narrow screens** (390 px): the panel sits under the selected row, moves when the selection changes, comes back
   to its column when widened; no sideways scroll (Task 1 `anchorOf` tests; Task 5 narrow checks).
4. **A chapter without a run** (no lines.json, no report.json): no Timing details dots, `Lines 0`, no acceptance note,
   notes shown above the strip, no error (Task 2 test of the shell; Task 4 empty states; Task 5 is demo-only, so the
   pure `acceptanceNote(null)` test in Task 1 pins the null case).
5. **Two clicks on leftover choices, or a 409**: one request at a time; 409 says `This stretch changed` and reloads
   (the shared wiring from Task 3, kept by the queue's existing browser checks).

---

## File map

- Create `review/src/fleet_review/static/chapter-plan.js`: pure `ChapterPlan` (Task 1).
- Modify `review/tools/js-check.mjs`: `ChapterPlan` tests (Task 1).
- Modify `review/src/fleet_review/pages.py`: `_page(nav=)`, `leftover_acts`, `chapter_page` shell, asset list
  (Task 2).
- Modify `review/src/fleet_review/app.py`: the chapter route passes decisions and skip keys (Task 2).
- Modify `review/tests/test_pages.py`, `review/tests/test_chapter.py`, `review/tests/test_bible.py` (Task 2).
- Modify `review/src/fleet_review/static/review.js` and `static/queue.js`: shared leftover wiring and toast restore
  (Task 3).
- Rewrite `review/src/fleet_review/static/chapter.js`; modify `static/review.css` chapter rules (Task 4).
- Create `review/tools/chapter-check.mjs`; modify `review/tools/browser-check.mjs`, `scripts/check.sh`,
  `review/src/fleet_review/styleguide.py` (DRIFT), `docs/learning-log.md` (Task 5).

---

### Task 1: `ChapterPlan`, the pure part

**Files:**
- Create: `review/src/fleet_review/static/chapter-plan.js`
- Test: `review/tools/js-check.mjs` (append a section at the end, before any final summary code)

**Interfaces:**
- Produces (global `ChapterPlan`):
  - `clock(t: number) → "m:ss"` (floor seconds; `clock(59.9)` is `"0:59"`, `clock(252)` `"4:12"`).
  - `range(a, b) → "1:24 to 4:12"`.
  - `word(state) → [pillKind, word] | null` per Global Constraints (`done` → null).
  - `acceptanceNote(row) → string | null`; `row` is an `acceptance` entry
    `{scene, start_frames, end_frames, start_out, end_out}` or `null`/`undefined` → null.
  - `items(data) → Item[]` in story order: `{kind: "scene"|"leftover"|"skipped", key, start, end, ref}` where key is
    the scene id, the skipped id, or the leftover address (`url` after `/leftover/<ch>/`); `ref` is the payload
    object. Ties: leftover, then skipped, then scene (the old strip's order).
  - `address(url) → "128.000-136.000"` (the last path segment of a leftover url).
  - `parseHash(hash) → {kind: "s"|"l"|"x", value} | null`; `formatHash({kind, value}) → "#s=d1-s003"`.
  - `resolve(sel, items, lines, next) → {kind, value}`: keeps `sel` if it names a current item (or line, by
    `event:order`); else for `x` the item (any kind) containing the midpoint of the old address range; else
    `{kind: "s", value: next}` when `next` names a scene; else the first item's selection; `null` when there are no
    items.
  - `anchorOf(items, key) → key | null`: the list row the narrow panel goes under: the item itself if it has a row
    (scene, leftover), else the nearest earlier item with a row, else null (top of the list).
  - `parseKeys(text) → string[]`: split on commas, trim, drop empties, dedupe, keep order.
  - `choiceFact(mark) → "No choices" | "1 choice line" | "N choice lines" | ""` (`{keys, none}`; unmarked → `""`).

- [ ] **Step 1: Write the failing tests** (append to `review/tools/js-check.mjs`)

```js
// chapter-plan.js: the chapter view's words, ranges, hash and anchors (ADR 0093)
const CP = load("chapter-plan.js").ChapterPlan;
test("ChapterPlan.clock and range floor whole seconds", () => {
  assert.equal(CP.clock(59.9), "0:59");
  assert.equal(CP.clock(252), "4:12");
  assert.equal(CP.range(84, 252), "1:24 to 4:12");
});
test("ChapterPlan.word: a word only when the scene needs you", () => {
  assert.deepEqual(plain(CP.word("conflict")), ["bad", "problem"]);
  assert.deepEqual(plain(CP.word("new")), ["todo", "to review"]);
  assert.deepEqual(plain(CP.word("low")), ["todo", "to review"]);
  assert.deepEqual(plain(CP.word("neighbour")), ["todo", "neighbour changed"]);
  assert.deepEqual(plain(CP.word("stale")), ["stale", "stale"]);
  assert.deepEqual(plain(CP.word("leftover")), ["todo", "to review"]);
  assert.equal(CP.word("done"), null);
  assert.equal(CP.word("muted"), null);
});
test("ChapterPlan.acceptanceNote words only the sides outside the band", () => {
  assert.equal(CP.acceptanceNote({ start_frames: -1, end_frames: 4, start_out: false, end_out: true }),
    "The run moved the end 0.07 s from your border.");
  assert.equal(CP.acceptanceNote({ start_frames: -3, end_frames: 4, start_out: true, end_out: true }),
    "The run moved the start 0.05 s and the end 0.07 s from your border.");
  assert.equal(CP.acceptanceNote({ start_frames: 1, end_frames: 0, start_out: false, end_out: false }), null);
  assert.equal(CP.acceptanceNote(null), null);
});
const DATA = {
  scenes: [{ scene: "d1-s001", start: 0, end: 12 }, { scene: "d1-s002", start: 12, end: 34 },
           { scene: "d1-s003", start: 40, end: 58 }],
  leftovers: [{ start: 34, end: 38, url: "/leftover/d1/34.000-38.000" }],
  skipped: [{ id: "d1-x001", start: 38, end: 40 }],
};
test("ChapterPlan.items are in story order with their keys", () => {
  assert.deepEqual(plain(CP.items(DATA).map(i => [i.kind, i.key])),
    [["scene", "d1-s001"], ["scene", "d1-s002"], ["leftover", "34.000-38.000"], ["skipped", "d1-x001"],
     ["scene", "d1-s003"]]);
  assert.equal(CP.address("/leftover/d1/34.000-38.000"), "34.000-38.000");
});
test("ChapterPlan hash round-trips and rejects junk", () => {
  assert.deepEqual(plain(CP.parseHash("#s=d1-s003")), { kind: "s", value: "d1-s003" });
  assert.deepEqual(plain(CP.parseHash("#l=Wp__%3A4")), { kind: "l", value: "Wp__:4" });
  assert.equal(CP.parseHash("#q=1"), null);
  assert.equal(CP.parseHash(""), null);
  assert.equal(CP.formatHash({ kind: "l", value: "Wp__:4" }), "#l=Wp__%3A4");
});
test("ChapterPlan.resolve keeps, re-finds by midpoint, or falls back", () => {
  const items = CP.items(DATA), lines = [{ event: "E", order: 4, t: 14 }];
  assert.deepEqual(plain(CP.resolve({ kind: "s", value: "d1-x001" }, items, lines, "d1-s002")), { kind: "s", value: "d1-x001" });
  assert.deepEqual(plain(CP.resolve({ kind: "l", value: "E:4" }, items, lines, null)), { kind: "l", value: "E:4" });
  // a leftover made into a scene: its old range now lies in d1-s002
  assert.deepEqual(plain(CP.resolve({ kind: "x", value: "20.000-30.000" }, items, lines, null)), { kind: "s", value: "d1-s002" });
  assert.deepEqual(plain(CP.resolve({ kind: "x", value: "34.000-38.000" }, items, lines, null)), { kind: "x", value: "34.000-38.000" });
  assert.deepEqual(plain(CP.resolve({ kind: "s", value: "gone" }, items, lines, "d1-s003")), { kind: "s", value: "d1-s003" });
  assert.deepEqual(plain(CP.resolve(null, items, lines, null)), { kind: "s", value: "d1-s001" });
  assert.equal(CP.resolve(null, [], [], null), null);
});
test("ChapterPlan.anchorOf puts the narrow panel under a row", () => {
  const items = CP.items(DATA);
  assert.equal(CP.anchorOf(items, "d1-s002"), "d1-s002");
  assert.equal(CP.anchorOf(items, "34.000-38.000"), "34.000-38.000");
  assert.equal(CP.anchorOf(items, "d1-x001"), "34.000-38.000");
  assert.equal(CP.anchorOf([{ kind: "skipped", key: "k" }], "k"), null);
});
test("ChapterPlan.parseKeys and choiceFact", () => {
  assert.deepEqual(plain(CP.parseKeys(" E:4, ,E:5,E:4 ")), ["E:4", "E:5"]);
  assert.equal(CP.choiceFact({ keys: [], none: true }), "No choices");
  assert.equal(CP.choiceFact({ keys: ["E:4"], none: false }), "1 choice line");
  assert.equal(CP.choiceFact({ keys: ["E:4", "E:5"], none: false }), "2 choice lines");
  assert.equal(CP.choiceFact({ keys: [], none: false }), "");
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `node review/tools/js-check.mjs 2>&1 | tail -5`
Expected: FAIL (`chapter-plan.js` not found).

- [ ] **Step 3: Write `chapter-plan.js`**

```js
// The chapter view's pure part (ADR 0093): words, time ranges, the acceptance note, story order, the URL hash and
// where the narrow panel goes. chapter.js does the DOM; review/tools/js-check.mjs tests this file in Node.
"use strict";
(function (root) {
  const FPS = 60; // the longplay's frame rate (review.js FPS)
  const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const range = (a, b) => `${clock(a)} to ${clock(b)}`;
  const WORDS = { conflict: ["bad", "problem"], new: ["todo", "to review"], low: ["todo", "to review"],
                  neighbour: ["todo", "neighbour changed"], stale: ["stale", "stale"], leftover: ["todo", "to review"] };
  const word = state => WORDS[state] || null;
  const s2 = f => (Math.abs(f) / FPS).toFixed(2);
  function acceptanceNote(row) {
    if (!row) return null;
    const parts = [];
    if (row.start_out) parts.push(`the start ${s2(row.start_frames)} s`);
    if (row.end_out) parts.push(`the end ${s2(row.end_frames)} s`);
    return parts.length ? `The run moved ${parts.join(" and ")} from your border.` : null;
  }
  const address = url => url.slice(url.lastIndexOf("/") + 1);
  function items(data) {
    return [
      ...data.leftovers.map(r => ({ kind: "leftover", key: address(r.url), start: r.start, end: r.end, ref: r, k: 0 })),
      ...data.skipped.map(r => ({ kind: "skipped", key: r.id, start: r.start, end: r.end, ref: r, k: 1 })),
      ...data.scenes.map(r => ({ kind: "scene", key: r.scene, start: r.start, end: r.end, ref: r, k: 2 })),
    ].sort((p, q) => p.start - q.start || p.k - q.k);
  }
  function parseHash(hash) {
    const m = /^#([slx])=(.+)$/.exec(hash || "");
    if (!m) return null;
    try { return { kind: m[1], value: decodeURIComponent(m[2]) }; } catch { return null; }
  }
  const formatHash = sel => `#${sel.kind}=${encodeURIComponent(sel.value)}`;
  const selOf = it => ({ kind: it.kind === "leftover" ? "x" : "s", value: it.key });
  function resolve(sel, list, lines, next) {
    if (!list.length) return null;
    if (sel && sel.kind === "l" && lines.some(l => `${l.event}:${l.order}` === sel.value)) return sel;
    if (sel && sel.kind !== "l") {
      const hit = list.find(i => i.key === sel.value && (sel.kind === "x") === (i.kind === "leftover"));
      if (hit) return selOf(hit);
      if (sel.kind === "x") {
        const [a, b] = sel.value.split("-").map(Number);
        const mid = (a + b) / 2;
        const cover = Number.isFinite(mid) && list.find(i => i.start <= mid && mid < i.end);
        if (cover) return selOf(cover);
      }
    }
    if (next && list.some(i => i.kind === "scene" && i.key === next)) return { kind: "s", value: next };
    return selOf(list[0]);
  }
  function anchorOf(list, key) {
    const i = list.findIndex(x => x.key === key);
    for (let j = i; j >= 0; j--) if (list[j].kind !== "skipped") return list[j].key;
    return null;
  }
  const parseKeys = text => [...new Set(text.split(",").map(s => s.trim()).filter(Boolean))];
  function choiceFact(m) {
    if (m.none) return "No choices";
    const n = m.keys.length;
    return n ? `${n} choice line${n === 1 ? "" : "s"}` : "";
  }
  root.ChapterPlan = { clock, range, word, acceptanceNote, address, items, parseHash, formatHash, resolve, anchorOf,
                       parseKeys, choiceFact };
})(globalThis);
```

- [ ] **Step 4: Run to verify it passes**

Run: `node review/tools/js-check.mjs 2>&1 | tail -5`
Expected: every test passes (the summary line shows 0 failed).

- [ ] **Step 5: Mutation check** — run `python scripts/mutate.py` on `acceptanceNote` (drop the `start_out` test) and
  on `resolve` (drop the midpoint branch) if the script supports a file/pattern; otherwise make each mutation by hand,
  see a test fail, and revert. Record both in the report.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/static/chapter-plan.js review/tools/js-check.mjs
git commit -m "feat(chapter): ChapterPlan words, ranges, acceptance note, hash and anchors (ADR 0093)"
```

---

### Task 2: The chapter shell and the leftover templates (server)

**Files:**
- Modify: `review/src/fleet_review/pages.py` (`_page`, `assets`, a new `leftover_acts`, `_queue_card`,
  `chapter_page`)
- Modify: `review/src/fleet_review/app.py` (route `chapter_page`, ~line 612)
- Test: `review/tests/test_pages.py`, `review/tests/test_chapter.py`, `review/tests/test_bible.py`

**Interfaces:**
- Consumes: `leftover_block(d, player=True)`, `leftover_choices(lo)`, `Decision`, `decision_of(lo, scenes, views)`
  (app.py), `state.leftover_item(lo, first_scene).key`, `chapter_summary(...)` (unchanged).
- Produces:
  - `_page(title, body, crumb="", scripts=(), nav=None)`: `nav` is HTML for the `<nav>` element's inside; `None`
    keeps today's `Queue` + `Next →`.
  - `leftover_acts(lo) -> str`: `"<div class=acts>" + leftover_choices(lo) + "<button type=button class=linkish
    data-skip>Skip for now</button></div>"`; `_queue_card` uses it for a leftover card (its other cards keep their
    current acts markup), so both pages render byte-identical choice rows.
  - `chapter_page(chapter, has_table, summary, scenes, bible="", leftovers=(), decisions=())` where `decisions` is a
    sequence of `(Decision, key: tuple[str, str, str])`. Shell ids used by Task 4: `#chapter` (data-chapter,
    data-table, data-next, data-first), `#notes`, `#strip-title`, `#axis-range`, `#whole`, `#whole-why`, `#strip`,
    `#zoom-band`, `#cticks`, `.clegend`, `#timing` (details, closed), `#al-title`, `#alignment` (tabindex=0,
    role=application, aria-describedby=alignment-keys), `#axis`, `#scene-list-title`, `#scene-list`, `#selection`
    (sr-only, aria-live=polite), `#panel-col`, `#panel` (`<aside class=dpanel aria-label=Selected>`), and one
    `<template class=lo-tpl data-address='…' data-key='[json]'>` per leftover.

- [ ] **Step 1: Write the failing tests** (replace the chapter shell tests in `test_pages.py` that name removed
  pieces: `test_chapter_page_carries_its_rows_and_scripts`, `test_disabled_whole_chapter_states_its_reason_linked`
  keeps its assertion, the `p-listen` assertion in `test_the_scene_page_and_the_chapter_panel_link_the_room`, and
  `test_chapter_page_lists_every_scene_with_a_listen_link`'s JS assertions move to Task 4's strings). Add:

```python
def test_chapter_shell_has_two_columns_no_rail_and_no_acceptance():
    html = chapter_page("ch1", has_table=False, summary=_SUM, scenes=_SC)
    for needle in [
        "id=strip",
        "id=zoom-band",
        "id=cticks",
        "id=timing",
        "id=alignment",
        "id=axis",
        "id=scene-list",
        "id=panel",
        "class=dpanel",
        "id=panel-col",
        "/static/chapter-plan.js?v=",
        "/static/chapter.js?v=",
    ]:
        assert needle in html, needle
    assert "class=rail" not in html and "id=acceptance" not in html
    assert "At the run" not in html and "To do" not in html
    assert "<details class=timing id=timing>" in html  # closed: no open attribute
    assert "<summary>Timing details</summary>" in html


def test_chapter_nav_is_queue_and_story_bible():
    html = chapter_page("ch1", has_table=False, summary=_SUM, scenes=_SC)
    nav = html[html.index("<nav>") : html.index("</nav>")]
    assert "href='/'>Queue</a>" in nav and "href='/chapter/ch1/bible'>Story bible</a>" in nav
    assert "/next" not in nav


def test_chapter_header_has_one_pill_one_count_and_review_next():
    html = chapter_page(
        "ch1", False, {**_SUM, "problems": 1, "to_review": 2, "next": "ch1-s002"}, _SC
    )
    head = html[html.index("class=phead") : html.index("</h1>") + 400]
    assert "<p class=kick>Chapter</p>" in head
    assert "3 to review" in head  # to_review + problems + leftovers (none in _SUM)
    assert "1 with a problem" in head
    assert "href='/scene/ch1-s002'>Review next →</a>" in html
    assert "class=why" not in head  # the reason only while disabled


def test_chapter_review_next_disabled_says_why():
    html = chapter_page("ch1", False, {**_SUM, "next": None, "to_review": 0, "problems": 0}, _SC)
    assert (
        "<button class='btn p' disabled aria-describedby=next-why>Review next →</button>"
        "<span class=why id=next-why>Every scene is confirmed</span>"
    ) in html


def test_chapter_how_fold_carries_footage_coverage_and_bible():
    html = chapter_page(
        "ch1",
        False,
        {**_SUM, "coverage": 95, "leftovers": 1, "leftover_secs": 8.0},
        _SC,
        bible="draft",
    )
    fold = html[html.index("How this page works") :]
    assert "1:30 of footage; scenes cover 95% of it." in fold
    assert "1 leftover (8 s)." in fold and "Story bible: draft." in fold
```

(`_SC`'s last scene ends at 90.0 s, hence `1:30`.) In `test_chapter.py`, change
`test_chapter_page_counts_coverage_and_leftovers` to assert the fold sentences
(`"scenes cover 90% of it."`, `"1 leftover (5 s)."`) and that `"1 to review"` is in the pill; keep the 404/token
tests. Add, using the existing `_shorten` helper:

```python
def test_chapter_page_carries_the_queue_decision_block_per_leftover(make_client, data, store):
    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    text = make_client().get("/chapter/ch1").text
    tpl = text[text.index("<template class=lo-tpl") : text.index("</template>")]
    assert "data-address='25.000-30.000'" in tpl
    assert "src='/media/leftover/ch1/25.000-30.000/preview'" in tpl
    assert "data-choice=before" in tpl and "data-choice=skip" in tpl and "data-skip" in tpl
    assert "class='btn p'" not in tpl  # four equal choices, none primary
    assert "&quot;leftover&quot;" in tpl  # the skip key, JSON in an attribute
```

In `test_bible.py`, `test_chapter_header_shows_the_bible_state` asserts the state now in the How fold
(`"Story bible: <state>."`) instead of the summary line. Also add in `test_pages.py`:

```python
def test_queue_and_chapter_share_the_leftover_acts(data, store):
    from fleet_review import pages

    assert pages.leftover_acts.__doc__  # one helper, used by both pages
    src = Path(pages.__file__).read_text(encoding="utf-8")
    assert src.count("data-skip>Skip for now") == 1
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_chapter.py tests/test_bible.py -q 2>&1 | tail -15`
Expected: the new tests FAIL (rail present, no template, …).

- [ ] **Step 3: Implement**
  - `assets()`: add `"chapter-plan.js"`.
  - `_page(..., nav=None)`: `nav_html = nav if nav is not None else "<a href='/'>Queue</a><a class=next
    href='/next'>Next &rarr;</a>"`.
  - `leftover_acts(lo)` (docstring: "The leftover's choices and Skip for now, as the queue card and the chapter panel
    show them (ADR 0090, 0092).") and `_queue_card` uses it when `i.panel == "leftover" and q.decision`; otherwise
    `<div class=acts>{_card_actions(i, q)}<button type=button class=linkish data-skip>Skip for now</button></div>` —
    build that one string through a tiny `_acts(inner)` helper so the skip button text appears once in the file.
  - `chapter_page`: build with `frame(kicker="Chapter", title=f"Chapter {chapter}", status=..., summary=count_line,
    primary=..., primary_why=why_if_disabled, why_id="next-why", work=..., rail="", how=how_html)`. Check `frame()`
    renders `<span class=why id=next-why>` and that the disabled primary carries `aria-describedby=next-why`; the
    count line is `"N with a problem"` or `""` (make the summary span render nothing extra when empty: give it
    `class=dim` via a small change in `frame` only if needed — the pill and one muted count, nothing else).
    Work markup (in this order): `<section id=chapter data-chapter data-table data-next data-first>`, `#notes`,
    `<div class=cols2><div class=cwork>` strip head (`<div class=chapter-tools><h2 class=sect id=strip-title>Scenes
    <span id=axis-range class=num></span></h2><span id=whole-why class=reason>Not zoomed</span><button id=whole
    disabled aria-describedby=whole-why>Whole chapter</button></div>` — keep the exact string the existing
    `test_disabled_whole_chapter_states_its_reason_linked` asserts by updating that test to this order),
    `<div id=strip class=cstrip aria-labelledby=strip-title><div id=zoom-band class=zband hidden></div></div>`,
    `<div id=cticks class=cticks aria-hidden=true></div>`, the legend `<ul class=clegend>` (seven items, exact
    words), `<details class=timing id=timing><summary>Timing details</summary><div class='stage plot'><h3
    class=row-title id=al-title>Alignment <span>video time against script order; hollow: weak match</span></h3><div
    id=alignment class=alignment tabindex=0 role=application aria-labelledby=al-title
    aria-describedby=alignment-keys></div><div id=axis class=axis></div></div></details>`, `<div class=list-head><h2
    class=sect id=scene-list-title>In story order</h2></div><ul id=scene-list class=slist
    aria-labelledby=scene-list-title></ul><span id=selection class=sr-only aria-live=polite></span></div>` then
    `<div id=panel-col><aside id=panel class=dpanel aria-label=Selected></aside></div></div>`, then the templates,
    then `</section>`. `data-first` is the chapter's first scene id (for the skipped stretch's frame URL).
    Templates: for each `(d, key)`: `<template class=lo-tpl data-address='{esc(addr)}'
    data-key='{esc(json.dumps(list(key)))}'>{leftover_block(d)}{leftover_acts(d.leftover)}<p><a
    href='{esc(lo.url)}'>Open leftover</a></p></template>`.
    How fold (`how=`): the mockup's sentences (`Every scene on one time axis. Pick a block or a row to see it beside
    the list. Drag across the strip to zoom; Whole chapter zooms out.`, `Review next opens a scene with a problem
    first, then story order.`, `<p id=alignment-keys>In Timing details, click a dot, or focus the plot: the arrow
    keys move between lines in time order and Enter opens one.</p>`), then the facts paragraph (Global Constraints).
    Nav: `<a href='/'>Queue</a><a href='/chapter/{quote(chapter)}/bible'>Story bible</a>` (escaped).
  - `app.py` `chapter_page`: `found = leftovers.find(...)`; `first = next(s.scene for s in scenes if s.chapter ==
    chapter)` in story order (use the `listed` order or the views' start); `decisions = [(decision_of(lo, scenes,
    views), leftover_item(lo, first).key) for lo in found]`; pass `decisions=decisions`. Import `leftover_item` from
    `.state`. Check `leftover_item`'s `first_scene` matches what `queue()` passes so the key equals the queue's key
    (read `state.py` where `leftover_item` is called and use the same value); add a test asserting the template's key
    equals the matching `/api/queue` item's `key`:

```python
def test_the_chapter_template_key_is_the_queue_key(make_client, data, store):
    import html as h, json as j

    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    c = make_client()
    text = c.get("/chapter/ch1").text
    raw = text.split("<template class=lo-tpl")[1].split("data-key='")[1].split("'")[0]
    key = j.loads(h.unescape(raw))
    assert key in [i["key"] for i in c.get("/api/queue").json() if i["panel"] == "leftover"]
```

- [ ] **Step 4: Run to verify they pass**

Run: `cd review && uv run pytest tests/test_pages.py tests/test_chapter.py tests/test_bible.py tests/test_queue_app.py tests/test_leftover_app.py -q 2>&1 | tail -5`
Expected: all pass. Then the whole Python suite once: `uv run pytest -q 2>&1 | tail -3` (fix any test that asserted
the old chapter header, updating it to the new copy, never deleting a behaviour check without its replacement).

- [ ] **Step 5: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/tests
git commit -m "feat(chapter): two-column shell, header nav, leftover decision templates shared with the queue (ADR 0093)"
```

---

### Task 3: Shared leftover wiring and toast restore (`review.js`, `queue.js`)

**Files:**
- Modify: `review/src/fleet_review/static/review.js` (add three functions near `backToQueue`)
- Modify: `review/src/fleet_review/static/queue.js` (use them; behaviour unchanged)
- Test: `review/tests/test_pages.py` (source-text test), `review/tools/browser-check.mjs` run (queue parts)

**Interfaces:**
- Produces (globals in `review.js`):
  - `keepToast(note)`: `sessionStorage.setItem("fleet-toast", JSON.stringify(note))`, storage errors ignored.
  - `takeToast() → note | null`: reads and removes `fleet-toast`; `null` on junk.
  - `undoFor(note, reload) → (() => Promise) | null`: `note.kind === "skip"` with an array `key` → posts
    `/api/queue/skip {key, on:false}` then `reload()`; an array `recorded` → reverts each id newest first, once
    (guard against a second click), keeping `{said: e.message, error: true}` on failure, then `reload()`; else null.
    (Moved verbatim from queue.js section 1.)
  - `wireLeftover(root, done)`: `root` contains `.decision[data-chapter][data-address]` and `[data-choice]` buttons;
    wires one-request-at-a-time POSTs to `/api/leftover/<ch>/<address>` `{action}`, `aria-busy` on `.acts`, 409 →
    `toast("This stretch changed", true)` and reload after 1500 ms, other errors → error toast and re-enable; on
    success calls `done(body)` with the parsed answer (or `{}` when unreadable); also fills the neighbours' quotes
    (`q[data-event]`, one request per line). Moved verbatim from queue.js section 5 and 7.
- Consumes: nothing new.

- [ ] **Step 1: Failing test** (`test_pages.py`):

```python
def test_leftover_wiring_and_toast_restore_live_in_review_js_once():
    from fleet_review.pages import asset

    review = asset("review.js").decode("utf-8")
    queue = asset("queue.js").decode("utf-8")
    for name in (
        "function keepToast(",
        "function takeToast(",
        "function undoFor(",
        "function wireLeftover(",
    ):
        assert name in review, name
    assert "wireLeftover(" in queue and "takeToast()" in queue and "undoFor(" in queue
    assert "This stretch changed" not in queue and "/revert`" not in queue
```

- [ ] **Step 2:** `cd review && uv run pytest tests/test_pages.py -q -k leftover_wiring` → FAIL.
- [ ] **Step 3:** Move the code. `queue.js` keeps its stage line, focus, `s`/`u` keys, Skip and Run; it calls
  `takeToast()`, `undoFor(note, reload)`, `wireLeftover(card, body => { keepToast({said: body.said, recorded:
  body.recorded}); reload(); })`. `leftover.js` is untouched (its page leaves for `/`). Keep `js-check`'s
  top-level-name test green (no global name clash: check `review/tools/js-check.mjs` ~line 916 for the rule).
- [ ] **Step 4:** `uv run pytest tests/test_pages.py -q` and `node review/tools/js-check.mjs` pass; then the one
  browser run of this task: `node review/tools/browser-check.mjs 2>&1 | grep -E "FAIL|ALL PASS|SOME FAILED" | head
  -40`. The queue and leftover checks (the whole walk: choices, 409, Undo, skip) must pass. Chapter checks in it may
  already fail if Task 2 changed the shell: list them in the report as expected (Task 5 replaces them); any non-chapter
  failure is a bug to fix.
- [ ] **Step 5: Commit** `refactor(queue): leftover wiring and toast restore shared in review.js (ADR 0093)`.

---

### Task 4: `chapter.js` rewrite and the chapter CSS

**Files:**
- Rewrite: `review/src/fleet_review/static/chapter.js`
- Modify: `review/src/fleet_review/static/review.css` (replace the chapter rules: `.chapter-grid`, `.line-panel`,
  `.strip*`, `.acceptance*`, `.scene-list*`, `.strip .ring`; keep `.alignment`/`.axis` plot rules, restyled)
- Modify: `review/src/fleet_review/pages.py` only if a shell id is missing
- Test: `review/tests/test_pages.py` (source-text tests)

**Interfaces:**
- Consumes: `ChapterPlan` (Task 1); the shell ids and templates (Task 2); `post`, `toast`, `keepToast`, `takeToast`,
  `undoFor`, `wireLeftover` (Task 3); `RunPlan.dots(runs, scene)` (run-plan.js, already loaded before chapter.js).
- Produces: the DOM Task 5 checks: strip `button.sb` per item (`data-key`, `data-kind`, class = state or
  `leftover`/`skipped`, `aria-current`), ticks `#cticks i.cut` / `i.evt` with `title` `cut` / `game event`; rows
  `#scene-list li.srow[data-key]` (scenes and leftovers, story order) each with `button.row-open` (aria-current) and,
  for scenes, `a.btn.listen` (`/scene/<s>/listen`, aria-label `Listen to <range>`); panel `#panel` with `#p-title`
  (h2, tabindex=-1) and per kind: scene `#p-open`, `#p-listen`, `#p-mark` (aria-expanded), `#p-choices` fact,
  `#p-marks` form (`#p-none`, `#p-keys`, `#p-save`, `#p-why`), `#p-note` notes, `.plines button[data-line]`; line
  `#p-order`, `#p-script`, `#p-heard`, `#p-frame`, `#p-choice`, `#p-choice-why`, `#p-at`, `#p-back`; leftover: the
  cloned `.decision` + `.acts`; skipped `#p-history`. Narrow host `li.panel-host`.

Behaviour (follow the approved mockup's script for layout and the rules below):
1. Load: fetch the payload and runs as today (keep the `could not load the chapter: …` error toast). Then
   `const note = takeToast()`: an error note → `toast(note.said, true)`; a note → `toast(note.said, false,
   undoFor(note, () => location.reload()))`. Notes from `data.notes` go in `#notes` as `p.note`.
2. Items = `ChapterPlan.items(data)`; selection = `ChapterPlan.resolve(parseHash(location.hash), items, data.lines,
   sec.dataset.next)`; write it back with `history.replaceState(null, "", formatHash(sel))` on every change.
3. Strip: one `button.sb` per item in view, positioned in % of `view` (left `calc(l% + 1px)`, width `calc(w% -
   2px)`), aria-label `"<range>, <word or confirmed>"`, `leftover <range>, to review`, `skipped <range>`; click
   selects (unless a drag just ended: keep `swallowClick`); scene blocks carry the run dots as `<i class="rdot
   <d.cls>" title>` (keep their colours from the old SVG classes, translated to `background`). Ticks: cuts and events
   of scenes in view as `<i class=cut|evt style=left:%>` with `title` `cut` / `game event`. Drag to zoom: keep the
   old mouse logic and the 0.5 s minimum, the band `#zoom-band`; `#whole` and `#whole-why` as today;
   `#axis-range` shows `1:24 to 4:12` only while zoomed (empty otherwise).
4. Rows: `li.srow` with `button.row-open` holding the mark (✓ svg + `<span class=sr-only>confirmed</span>` for done;
   the hatched swatch for a leftover; an empty span otherwise), `.t` range, `.id` scene id or `leftover, in no scene
   yet`, `.st` pill from `ChapterPlan.word`; scenes get `a.btn.listen` (`▶ Listen`, the ▶ as an inline svg
   `aria-hidden`). The whole row is the target (`.row-open::after { inset: 0 }`); the Listen link sits above it
   (`z-index: 1`).
5. Panel kinds as Global Constraints say. Scene notes: the state's `reason` as `p.note <kind>` when
   `ChapterPlan.word(state)` is not null (kind `conflict` for conflict, `stale` for stale, `todo` otherwise), and
   `ChapterPlan.acceptanceNote(row)` as `p.note.conflict` (row = `data.acceptance?.find(a => a.scene === id)`).
   Scene frame `/media/<scene>/frame?t=<mid, 3 decimals>`; skipped frame
   `/media/<data-first>/frame?t=<mid>`; every `img` has `alt` (`frame at 1:24`). A leftover clones
   `template.lo-tpl[data-address="<key>"]` (use `CSS.escape`), then `wireLeftover(panel, body => { keepToast({said:
   body.said, recorded: body.recorded}); location.reload(); })` (the hash keeps the place; `resolve` re-finds it),
   and Skip for now posts `/api/queue/skip {key: JSON.parse(tpl.dataset.key), on: true}` then
   `toast("Skipped <range> for now.", false, () => post(skip, {key, on:false}).then(() => toast("Undone."))
   .catch(e => toast(e.message, true)))`, staying on the page. Focus the `video` (`preventScroll`) when a leftover is
   selected by a click or key. A missing template (stale page) shows the heading and the `Open leftover` link only.
6. Mark choices: `#p-mark` toggles the form (aria-expanded). `#p-none` change → save `{keys: [], none: checked}`;
   `#p-save` click → save `{keys: ChapterPlan.parseKeys(#p-keys.value), none: false}`; `#p-keys` and `#p-save`
   disabled while `#p-none` is checked, with `#p-why` (`No choices is ticked`) shown and linked by
   `aria-describedby`, hidden and emptied otherwise. `save(scene, mark)`: `const before = data.choices[scene]`;
   `post`; `data.choices[scene] = {keys: [...new Set(keys)].sort(), none}`; redraw panel and row; toast (copy in
   Global Constraints) with Undo → `post` of `before`, set it back, redraw, `toast("Undone.")`. Errors: error toast,
   nothing changed. The line checkbox saves the same way with the line's key added/removed.
7. Line view from the panel list or a plot dot: as Global Constraints; script/heard fetched as today with the stale
   guard; `#p-back` returns to the scene and focuses `#p-title`.
8. Timing details: draw the plot when the fold opens (`toggle` event) and on resize while open; same SVG code as
   today for dots and axis (keep GOOD, `.dot.good/.weak`), the selected dot drawn as an extra circle `class=dot-ring`
   (r 9, stroke `--fleet-head`, no fill) instead of `.dot.sel`; ← → move, Enter opens, a click opens (focus the
   plot first, as today). Empty: `No matched lines from a segmenter run yet.`
9. Keyboard: rows and strip blocks are buttons (Enter/Space for free). Esc inside `#panel` focuses the selected row's
   `.row-open` (or its strip block for a skipped stretch). `u` (not while typing, no modifiers) clicks
   `#toast.show .undo`.
10. Narrow: `matchMedia("(max-width: 60rem)")`; when it matches, move `#panel` into an `li.panel-host` inserted after
    the row `ChapterPlan.anchorOf(items, key)` (for a line: its scene's key), or at the list's top for null; when it
    stops matching, move it back into `#panel-col`. Re-place on every selection and on the media query's `change`.
11. Live region `#selection`: `<range> selected`, `leftover <range> selected`, `line N open`.

CSS: follow the mockup's `<style>` block (two columns `minmax(0,1fr) 23rem`, one column at 60rem; `.sb` states with
`--done` fill for done, 2px `--conflict` for conflict, hatched leftover, muted skipped, `aria-current` ink outline,
focus-visible accent; `.cticks`, `.clegend`; `.timing` summary 40px; `.slist/.srow/.row-open/.listen` with Listen
hidden until hover/focus-within/current-row and always under `@media (hover: none)`; `.dpanel` sticky; `.acts`,
`.choice-marks`, `.plines`, `.panel-host`; the 600px row layout). Rename the mockup's `.vh` to the existing
`.sr-only`. Use only tokens that exist in `review.css`. Transitions use `--dur-fast` (zero under reduced motion: check
how existing rules do it). Delete the old chapter rules that no element uses any more (`.strip .ring`,
`.acceptance*`, `.line-panel*`, `.chapter-grid*`, `.scene-list*`, `.stage.plot .sect`).

- [ ] **Step 1: Failing source-text tests** (`test_pages.py`; replace the old `p-listen` JS assertion):

```python
def test_chapter_js_draws_the_new_page():
    from fleet_review.pages import asset

    js = asset("chapter.js").decode("utf-8")
    for needle in (
        "ChapterPlan.items(",
        "ChapterPlan.resolve(",
        "wireLeftover(",
        "takeToast()",
        "lo-tpl",
        "/api/queue/skip",
        "No choices is ticked",
        "panel-host",
        "(max-width: 60rem)",
        '"game event"',
        "/listen`",
        "history.replaceState",
    ):
        assert needle in js, needle
    assert (
        "ev.code" not in js
        and 'getElementById("acceptance")' not in js
        and "drawAcceptance" not in js
    )
```

- [ ] **Step 2:** run it → FAIL.
- [ ] **Step 3:** write `chapter.js` and the CSS.
- [ ] **Step 4:** `uv run pytest tests/test_pages.py -q`, `node review/tools/js-check.mjs` pass. Start the demo
  yourself only if you need to look (`uv run fleet-review demo` from `review/`, stop it after; never two browsers):
  the browser check is Task 5's.
- [ ] **Step 5: Commit** `feat(chapter): rows, strip, panel kinds, Mark choices with Undo, Timing details (ADR 0093)`.

---

### Task 5: `chapter-check.mjs`, check.sh, drift list, learning log

**Files:**
- Create: `review/tools/chapter-check.mjs` (pattern: `names-check.mjs` / `bible-check.mjs`; own demo folder
  `startDemo("fleet-review-chapter-check")`)
- Modify: `review/tools/browser-check.mjs` (remove the chapter view's section and the chapter Listen-links check;
  keep `/chapter/d1` in the PAGES frame loops; change the walk's last chapter checks to the new header: pill
  `all confirmed`, the fold's `scenes cover 100% of it.` and no leftover sentence)
- Modify: `scripts/check.sh` (add `chapter-check` to the `review_js` loop after `browser-check`)
- Modify: `review/src/fleet_review/styleguide.py` (delete chapter drift: D16 entirely; from D5 the selectors
  `.strip .ring` and `.alignment .dot.sel` and the word `chapter` from its page list)
- Modify: `docs/learning-log.md` (one entry: what was built, a failure if any, the numbers)

The check, against the demo (d1: scenes d1-s001..d1-s008, a leftover at 128-136 s at start, acceptance d1-s003 end
4 frames out), each a `check(name, ok, detail)`:
1. Shell: no `.rail`, no `#acceptance`; nav has Queue and Story bible; exactly one `.btn.p` (`Review next →`)
   linking the payload's first conflict scene, else first to-review scene; `#timing` closed.
2. Rows: one `li.srow` per scene plus one per leftover, in story order; done rows have the ✓ and `confirmed`
   sr text and no pill; a non-done row's pill word matches `ChapterPlan.word`; every scene row has `a.listen` to
   `/scene/<s>/listen`; Listen opacity 0 on an unselected, unhovered row and 1 on the selected row.
3. Strip: done blocks' background is `--done`; conflict blocks' border is `--conflict`; tick titles are only `cut`
   and `game event`; a click on a block selects it (`aria-current=true`, hash `#s=`), Tab reaches a block.
4. Scene panel: clicking a row's text selects it, `#p-title` reads its range; d1-s003's panel has the note
   `The run moved the end 0.07 s from your border.`; Open scene and Listen hrefs; a scene's `Lines N` count equals
   the payload's lines in it.
5. Mark choices on a scene: open the form, tick No choices → the payload's mark is `none`, toast `No choices in …`
   with Undo, `#p-keys` disabled with `No choices is ticked` linked; Undo → the mark is back to unmarked, toast
   `Undone.`; type `E:1, E:2`, Save → `Saved 2 choice lines in …`, fact `2 choice lines`; `u` undoes it.
6. Timing details: open it, one dot per line, `.dot.good` 13 and `.dot.weak` 4; click the dot of order 3 → line view
   `Line 3`, script `Morning came late to the square.`, heard text, frame loads, `#p-at` href
   `/scene/d1-s002?at=14.000`; the line checkbox toast with Undo; ← → and Enter on the plot open a line; `#p-back`
   returns to the scene; Esc in the panel focuses the selected row.
7. Hash: reload with `#l=<event>%3A3` opens line 3; reload with `#s=d1-s005` selects it.
8. Leftover: select the leftover row → the panel shows one `.decision` with a `video` whose src is
   `/media/leftover/d1/<address>/preview`, the choice buttons (same `data-choice` list as the queue card would show),
   Skip for now, `Open leftover`, no `.btn.p` inside the panel, focus on the video; Skip for now → toast
   `Skipped … for now.` with Undo; Undo → `Undone.`; choose `Nothing to describe here` → the page reloads on
   `/chapter/d1`, toast `Marked … as nothing to describe.` with Undo, a skipped block covers the range and the
   selection is that skipped stretch (panel sub `Skipped`, `#p-history` link); Undo → after the reload the leftover
   row is back.
9. Drag to zoom and Whole chapter: as the old browser-check did (range changes, `#whole` enabled and its reason
   hidden; Whole chapter restores and says `Not zoomed`).
10. Narrow 390 px: no sideways scroll; `#panel` sits inside `li.panel-host` directly after the selected row;
    selecting another row moves it; back to 1280 → `#panel` is in `#panel-col`.
11. A failed `/api/chapter/d1` request shows the error toast `could not load the chapter…` (role alert).
12. Nothing fetched from outside the app.

- [ ] **Step 1:** write `chapter-check.mjs`; run `node review/tools/chapter-check.mjs 2>&1 | tail -40` (it must fail on
  something before Task 4's code? It runs against the finished page: instead prove it can fail by mutating one thing,
  e.g. comment out the acceptance note in chapter.js, see check 4 fail, revert).
- [ ] **Step 2:** edit `browser-check.mjs`, `check.sh`, `styleguide.py`; run `node review/tools/design-check.mjs`
  (passes with the shorter drift list), `node review/tools/browser-check.mjs` (ALL PASS), `node
  review/tools/chapter-check.mjs` (ALL PASS), one after another, never at once.
- [ ] **Step 3:** learning-log entry; commit `test(chapter): chapter-check in the browser, drift entries gone (ADR
  0093)`.

The controller then runs `scripts/check.sh` once, takes the screenshots, and does the final review.
