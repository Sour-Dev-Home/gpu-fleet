# Review app design pass: one page frame, the next action where you look

**Date:** 2026-12-05 · **ADR:** [0083](../../adr/0083-one-page-frame-review-where-heard.md) · **Builds on:** ADR 0047 (the
review app's look)

**Approved by the maintainer, 2026-12-05:**
- Option A: a shared page frame, each page reworked inside it ("A").
- The bible mockup ("approve") and the borders, chapter and listening room mockups ("looks good").
- Texts are marked reviewed in the listening room, and `S`/`E` set the borders ("yes to both").

**Mockups** (invented data):
- bible page: https://claude.ai/artifact/YKGosNj6PhEfP3LRbk1SKL
- other pages: https://claude.ai/artifact/57WisHBz3sqwkGbygvHaad

## Why
The pages were built one at a time and each found its own layout. The action that matters is not where the eye goes:
- the bible's Save is at the bottom of each tall card;
- the borders page's loudest button is Listen;
- a placed description was missed because it sat in a dim line under the frames.

The look itself (fonts, paper, ink, accent) already follows the design system (ADR 0047). This pass is about **layout
and where you look**.

## Goals
1. Every page uses one frame: a **page header** (kicker, title, status pill and summary, the page's one **primary
   action** at top right with its reason under it), a **work area**, and a **rail** on the right that stays in view.
2. **Every page's primary action is a single accent button.** When it can't be used, it is disabled with the reason
   written under it.
3. **Work still to do is listed in the rail's To do list, which links to it.** The server works the list out from the
   page's state.
4. **Help and rarely used settings fold away** (`<details>`); the page never opens with a paragraph of instructions.
5. **Colours follow the design system:**
   - the accent marks the next action and unsaved work;
   - red marks a problem and nothing else;
   - Night film (`fleet-*`) is used for video, frames and timelines only;
   - no rainbow scene band.

## Non-goals
- No new framework, template engine or build step: HTML stays in `pages.py` (strings), JS stays vanilla.
- No change to what any endpoint accepts or stores, except that the listening room calls an existing one (below).
- No change to the queue and history pages beyond adopting the frame. Their content stays.

## The frame: `pages.py`
Today `_page(title, body, crumb, scripts)` gives the top bar, `<main>` and the toast. Add one helper that every page
body is built with:

```python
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
    """The shared page layout (ADR 0083): header (kicker, title, status pill + summary, the primary action and its
    reason), then the work area and the rail. All arguments except the plain-text ones are trusted HTML built here."""
```

- `status` is `(kind, text)`, where kind is one of `todo`, `ok`, `bad` or `plain`. It maps to the `.pill` classes.
- `primary` is the button HTML, made by the existing ids' builders, so the JS keeps finding its elements.
- `primary_why` is plain text, escaped.

Small building blocks, next to `frame`:
- `pill(kind, text)`
- `todo_list(items)`, where each item is `(href, text, count_or_mark)` and an empty list renders "Nothing left to do".
- `rail_section(title, html)`
- `fold(summary, html)` for `<details>`
- `kbd(key)`

**Every element id, `data-*` attribute and class that the page JS or the checks read stays as it is.** The JS and the
checks read about 200 ids and attributes across `browser-check.mjs`, `bible-check.mjs` and `listen-check.mjs`. Before
editing a page, list that page's selectors from its JS file and the checks, and keep each one on the same kind of
element.

## CSS: `review.css`
The tokens already exist (`--paper`, `--ink`, `--accent`, ...). Add:
- `.phead` / `.primary` / `.why`
- `.cols` (`1fr 18rem`)
- `.rail` (sticky, `top: 1rem`)
- `.todo`
- `.sect` (the small uppercase section label)
- `.btn.p` (the one accent fill)
- `.pill.todo|ok|bad`
- the card rule (`border-top: 3px solid var(--ink)`, accent when the card needs work)

Under 900 px, the work area comes first and the rail moves below it (ADR 0084, which supersedes the earlier "rail
above"), and the header becomes one column. Light and dark both follow
`prefers-color-scheme`, as today.

## Page by page

### Bible (`/chapter/{c}/bible`)
**Header**
- Kicker: chapter.
- Status:
  - draft or confirmed;
  - "N of M cards saved";
  - the prompt version and the date.
  - (final review, 2026-12-06) The draft has no prompt_version, so the header shows the model and the draft file's date (its last write).
- Primary: **Confirm bible**, disabled until every card is saved. Its reason names the count ("Save the 3 cards in the
  list first").

**Rail**
- To do, in this order:
  1. needs placing;
  2. filled in, not saved;
  3. no shots;
  4. unsaved edits.
- Shortcuts: click a frame to see it large; `Ctrl+S` saves the card the focus is in.
- "How this page works" (folded): today's opening paragraph and the split/merge note.

**Card:** always header, then frames, then texts.
- **Header:**
  - the name, id, a state pill (`saved`, `unsaved`, `needs placing`, `no shots`) and the count of shots and scenes;
  - on the right, Split…, Merge into… and **Save**;
  - Save is the accent button when the card has unsaved changes, otherwise it is disabled and reads "Saved".
- **Frames:**
  - one grid on the Night film stage, each frame with a caption: scene and shot, then the dialogue line;
  - an add/kept toggle;
  - (final review, 2026-12-06) The toggle says "add"/"remove", with "kept", "not added" or "removed" beside it.
  - this replaces today's two separate groups (shot grid, scene strip) and the evidence column;
  - "not this one" per scene stays, as a checkbox in the scene's caption.
- **Place-me card:**
  - "**Click the speaker** in one of these frames…" above larger frames (`minmax(19rem, 1fr)`);
  - the click is shown as an accent ring.
- **Filled-in description (ADR 0080):**
  - the boxes get `.filled` (accent edge);
  - the note "filled from your click, not saved" sits directly under each filled box, replacing the page-level line.
- **Card rule:** ink when saved, accent when the card needs work.

### Borders (`/scene/{s}`)
**Header**
- Kicker: scene · clip · kind.
- Status: review state, where the borders came from, confidence.
- Primary:
  - **Save borders** is the accent button once a border was moved, and its reason says by how much;
  - **Looks right** is a plain button beside it;
  - with nothing moved, **Looks right** is the accent button and Save is disabled.

**Work**
- The stage (video, the window line, the timeline, the legend), then the Start and End rows.
- A moved border shows "moved ±N frames" in the accent.

**Rail**
- Keys: `,` `.` step a frame; **`S` set start, `E` set end (new)**; Space plays; the Snap toggle.
- "This scene": Listen, History (with its count), Widen the window, Skip.
- (final review, 2026-12-06) The count is always shown, so a scene with no corrections reads "History (0 saves)".
- "How this page works" (folded).

**New keys:** `S` and `E` act like the Set buttons. They do nothing while focus is in a text field, `select` or
`button`, the same guard `,` and `.` use.

### Chapter (`/chapter/{c}`)
**Header**
- Kicker: chapter · footage length.
- Status: "N to review", plus scenes, confirmed, moved at the run, bible state.
- Primary: **Review {next scene} →**, the first scene in story order that needs the maintainer. If there is none, it
  is disabled with "Every scene is confirmed".
- (final review, 2026-12-06) The primary goes to the first scene with a problem, then story order, matching the To do list.

**Scene band**
- Confirmed: `--ink-soft` fill.
- To review: outlined.
- Moved at the run: `--conflict` outline.
- The scene open in the queue: accent focus ring.
- This replaces the six colours.

**The rest of the work area**
- The acceptance check and the alignment plot stay. Each is labelled with a `.sect` label, on the Night film stage.
- The scenes table has columns Scene, Status pill, Lines, Choices, Listen.
  - Choices shows "none" or "N choices", or a **Mark choices** button that opens today's choice inputs for that row
    inline.
  - It replaces the grid of inputs.

**Rail**
- To do: scenes moved at the run first, then borders to review.
- Links: story bible, whole chapter.
- "How this page works" (folded).

### Listening room (`/scene/{s}/listen`)
**Header**
- Kicker: scene · clip · kind.
- Status: draft state, plus texts, unplaced lines, whether the voice was measured.
- Primary:
  - **Mark texts reviewed** (accent);
  - **Play from start** (plain) beside it;
  - the reason: "reviewed means you heard every text in place".

**Mark texts reviewed (new here)**
- It sends the room's current texts to the existing `POST /api/scene/{s}/pass2v2` with `action: "texts"`, exactly as
  the pass 2 page's Save texts does. It uses the same validation and the same stored review, with no new endpoint.
- It is disabled with a reason when:
  - the scene has no pass2-v2 draft;
  - the room has unsaved text edits (save them first).
- The pass 2 page keeps Save texts, Confirm importance and Save verdicts.

**Work**
- The stage (video, the overlap track with "talks over a voice" in `--conflict`, the legend).
- **Spoken, in order:** one row per text, with time, type, text and a pill (`ok`, `talks over line N` in red, `F only`).
- **Not placed:** with its Speak buttons.

**Rail**
- Pacing (open).
- Voice and Rate with Save speech rate (open).
- Keys.
- **The mod's open choices (N)** (folded), each control with its ADR note under it.
- "How this page works" (folded).
- (final review, 2026-12-06) The rail adds a "This scene" section (Borders, History).
- (final review, 2026-12-06) The work area keeps its "← Review" link at the top.

### Pass 2 (`/scene/{s}/pass2`), queue, history
These pages adopt `frame()`, with a header, a status and a primary action:
- **pass 2:** Save texts;
- **queue:** Next scene →;
- **history:** none.

Their content keeps its current layout.

## Verification
- **The existing checks pass unchanged:**
  - `browser-check`, `bible-check`, `listen-check`, `js-check`, `cleanup-check`;
  - the review pytest suite.
- **A check that has to change is a finding to report, not a test to edit.** The exceptions are a check that asserts
  the old position of something this spec moves, or the new `S`/`E` keys.
- **New tests, each red first:**
  - `frame()` renders the primary action once, and the reason escaped;
  - each page has exactly one `.btn.p`;
  - the bible To do list comes from the state, as `(needs placing, unsaved, no shots)` counts;
  - Confirm is disabled with its reason;
  - borders: `S`/`E` set the start and end in `browser-check`, and are ignored in a text field;
  - listening room: Mark texts reviewed posts the room's texts and the scene shows as reviewed;
  - it is disabled without a draft.
- **Before and after screenshots** from `review/tools/capture.mjs`, demo data only:
  - light and dark, at 1440 px and 900 px;
  - every page, with `d1-s003` for pass 2 and the listening room.
- A fresh UI review against the two mockups and this spec.

## Order (each a PR into a `feat/review-design` branch, merged to main at the end with a merge commit)
1. `frame()` plus its building blocks plus the CSS, with every page wrapped in the frame and no layout change inside.
2. Bible page.
3. Borders page plus `S`/`E`.
4. Chapter page.
5. Listening room plus Mark texts reviewed.
6. Pass 2, queue and history headers; screenshots; UI review.

## Risks
- **Moving an element can break the check that reads it.** Mitigation: keep every id, `data-*` attribute and read
  class (above), and run the checks after each page.
- **The rail's sticky position on short screens.** Mitigation: the rail scrolls itself when it is taller than the
  window (`max-height: calc(100vh - 2rem); overflow: auto`).
- **Two places mark texts reviewed** (the listening room and the pass 2 page). Mitigation: both call the same endpoint
  with the same action, so there is one stored truth.
