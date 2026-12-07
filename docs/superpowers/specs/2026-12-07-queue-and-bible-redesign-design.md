# Review queue as one card in dependency order; story bible as one character at a time

Approved by the maintainer 2026-12-07.

**Date:** 2026-12-07 · **ADR:** [0092](../../adr/0092-queue-one-card-in-dependency-order-and-bible-one-character.md)
(Proposed) · **Amends:** ADR 0046 (the queue order in its spec, section 3), 0069 (rank 6 "not run"), 0091 (three
additions to the canonical set) · **Builds on:** ADR 0083 (page frame), 0084 (work first), 0088 (names card), 0090
(leftover clips), 0091 (design system)

**Decided by the maintainer, 2026-12-07:**
- Queue: concept C, "one at a time". Stages in dependency order (1 two saves disagree, 2 borders, 3 time in no scene,
  4 describe / run again), chapter order inside each stage. A stage strip, a chapter-position bar on the card, "Skip
  for now" to the end of the card's own stage, a stage-change line, a progress bar ("12 of 21 done in d1"), an Undo
  toast after each action, a calm all-clear state, reasons as plain one-line sentences, and a closed "Why this order?"
  fold.
- Bible: concept C, "one character at a time". Fixed-height frame tiles with a Keep | Drop segmented control and a
  "Splits off" toggle; Keep's feedback is a grease-pencil circle that draws itself (instant under reduced motion); a
  header "Wren · 3 of 31" with ← Previous, Next → and "All characters (31)", which opens a searchable list (To mark on
  top, Done folded); at most 8 frames, then "Show N more" (hidden frames are not silently kept: see "Show more"); a progress bar "12 of 31 characters done"; "Confirm bible"
  on the last character, disabled before that with a reason ("19 characters still to mark"). It must fix every problem
  in the bible audit (P1-P11).

**Decided later on 2026-12-07 (cards show what's needed to decide):**
- The leftover card offers five choices: Add to the scene before, Add to the scene after, Make it a scene, Nothing to
  describe here, Skip for now. It shows a player over the leftover plus about 2 s each side, one line about each
  neighbour scene, and whether the leftover holds spoken lines (from the script table). ADR 0090 records how each
  choice is saved.
- The border card's primary is **Check this scene →**, which opens the border page. A border is never confirmed
  blind from the card.
- The rules still hold: nothing pre-selected, the result after the click as a toast with Undo, no text explaining
  what a button will do, only what is needed to act.

**Approved as a whole, 2026-12-07,** with one change: frames behind "Show N more" no longer keep the model's pick
silently (see "Show more"). Items once marked proposed now read **(approved 2026-12-07)**. ADR 0092 stays Proposed.
**Queue C and Bible C mockups approved 2026-12-07 (border card primary: "Check this scene →").** The implementation
plan comes next; nothing is built before it is approved.

**Mockups:** the concept boards (kept outside the repo): `queue-c.html` and `bible-c.html`, approved 2026-12-07, matching the
decisions above. `queue-a`, `queue-b`, `bible-a` and `bible-b` are the rejected directions. Inputs, also local only:
the design-system census and the story-bible page audit (problems P1-P11), both on demo data.

## Why

**Rule (maintainer, 2026-12-07): show only what is needed to act; hide information that is not needed.** It applies
to both pages; "Hidden or dropped" below lists what it changed.

**The queue.** Today `/` is a list of every open item, sorted by six urgency ranks (`state.build_queue`: 1 conflict,
2 neighbour changed, 3 stale, 4 low confidence, 5 not reviewed, 6 job not run), each row a scene id, a panel word and
a pill holding a log-like reason ("neighbour changed: d1-s004 border.end moved +2.2 s", up to 434px wide). Below it,
an "All scenes" table and the model-agreement table. Three problems:
1. **Rank order fights the work's dependencies.** Fixing d1-s004's end makes d1-s005 "neighbour changed" (rank 2),
   which jumps ahead of every stale and low-confidence scene, so the next item hops around the chapter. Leftovers
   (ADR 0090) would sit at rank 5 beside "not reviewed" borders, although a leftover only exists once the borders
   around it settle: shortening a scene creates one and stretching one can remove it. Runs need confirmed borders.
2. **A list asks the maintainer to choose.** Every row is a link; nothing says which one to do or why it is next.
3. **The pills say nothing actionable** (the census's D9): whole sentences inside a chip.

**The bible.** `/chapter/<chapter>/bible` renders every entity card at once (31 for ch1's speakers), each with all
its frames, Split / Merge / Save, three fields, and below them every "Characters in the script" card. The audit
measured eleven problems (P1-P11): toggles that jump 80px on click, three tile states for one action, ticked tiles at
2.26:1, headers that change height, a 2px "view large" button, 1.48:1 tile edges, add and remove looking alike, a
misaligned select, mixed chips, uneven tiles and a faded disabled Confirm. And at 31 characters the page is a scroll
of several thousand pixels with no sense of how far along the review is.

## Goals
1. The queue shows one thing to do, why it is next, and how much is left, in an order where finishing one card never
   makes an earlier finished stage wrong.
2. The bible shows one character, its frames at one fixed size, and how many characters are left; every audit problem
   is gone.
3. Both pages use only ADR 0091's canonical components and colour meanings, plus the three additions this spec asks
   for (see "Design system").

## Non-goals
- **No change to what is saved or how it is checked.** Border saves, leftover actions (ADR 0090), runs (ADR 0069),
  bible edits, splits, merges, placing (ADR 0080) and confirm keep their endpoints and checks. The new things stored
  are the bible's tile marks and nothing else (see "Data and state").
- **No resolving a conflict, trimming a leftover or reviewing borders on the queue card.** A border or conflict card
  opens the border page ("Check this scene →"); nothing on it confirms or moves a border. The leftover card is the
  one card that decides on the queue (its five choices, ADR 0090), and the only one with a player; trimming stays on
  the leftover page.
- **No schema change** to `corrections.db`.
- **No new pages besides the queue's list view** (`/?view=all`).
- The names, pass 2, listen, history and chapter pages are not redesigned here (ADR 0091's migration order); the
  chapter page only gains the "All scenes" links (see "What the All scenes table becomes").
- Keys beyond the few listed; no swipe gestures.

## The queue

### Order
Each `QueueItem` gets a **stage**; the queue sorts by `(stage, skipped, chapter order, panel order)`, where chapter
order is today's `order[i.scene]` (the scene list's order: chapters in story order, scenes by start).

| Stage | Name on the strip | Items (today's reasons) |
|---|---|---|
| 1 | Disagree | conflict (two saves overlap). Marked **needs you**: a `bad` pill. |
| 2 | Borders | never checked ("not reviewed"), neighbour changed, low confidence, stale (borders) |
| 3 | Leftovers | time in no scene (ADR 0090's `panel="leftover"` items) |
| 4 | Describe | a job not run on a confirmed scene (ADR 0069's `run-<type>` items); also a scene grown by a leftover join that already had pass 1 output, because its descriptions do not cover the added seconds (ADR 0090, decided 2026-12-07) |
| 5 | Check | **(approved 2026-12-07)** the review of what ran or was drafted: the scene card (`card`), names (`names`), the story bible (`bible`), pass 2 (`pass2`). Panel order inside it: card, names, bible, pass2 (names feed the bible, the bible feeds pass 2). |

Within stage 2 the four reasons are equal: only chapter order decides. This is what makes a border fix's
"neighbour changed" item the very next card: d1-s005 follows d1-s004 in chapter order.

**Items that are a file problem, not a decision** ("bible skipped: … does not parse", pass 2 "unreadable", "names
skipped: …"): **(approved 2026-12-07)** they leave the card deck and show as one `bad` note above the
strip ("Can't read: d1/bible.draft.json does not parse"), with a link to the page that explains it. A card's Skip and
Undo mean nothing for them, and nothing on a card can fix them. The names item "names.json out of date: Rewrite" is a
decision (the Rewrite button) and stays a Check card.

**Across chapters:** the order is stage first, so with two chapters loaded every d1 and d2 border comes before any
leftover. The progress bar and strip describe the current card's chapter (see below).

### The card
One work card (ADR 0091: the card that holds the next action, `--accent` top rule) in the work area, under the strip:

1. **Kicker** (`.sect` caps label): the stage name, "Borders".
2. **Title** (`h2`): the scene id, "d1-s005" (the event id is dropped; see "Hidden or dropped"). For a leftover: "41 s after
   d1-s004"; for a chapter item: "Chapter d1 story bible".
3. **Pill**: only on stage 1, `bad` "needs you" (rule 7: a pill only when it changes what the user does next).
4. **Reason**: one plain sentence (`p`, `--step-0`). The mapping, in `state.py` next to the item:

   | Today | The sentence |
   |---|---|
   | `conflict: d1-s003 now ends at 412.500 s, after this start 410.000 s` | Two saves disagree: d1-s003 now ends at 6:52, after this scene starts at 6:50. |
   | `neighbour changed: d1-s004 border.end moved +2.2 s` | You moved d1-s004's end by +2.2 s, so this start may need to follow. |
   | `not reviewed` | Nobody has checked these borders yet. |
   | `low confidence: <reasons>` | The machine is unsure here: <reasons>. |
   | `stale: the machine borders changed since your correction` | The machine borders changed after you confirmed them; check them again. |
   | `leftover: 41.0 s in no scene, after d1-s004` | 41 s after d1-s004 are in no scene. |
   | `pass 1 not run` | The borders are confirmed; pass 1 has not run on this scene yet. |
   | `card not reviewed` / card stale | The scene card draft is waiting for you. / The card draft changed after you reviewed it. |
   | `bible not confirmed` | The story bible for d1 is not confirmed yet. |
   | pass 2 reasons, names reasons | one sentence each, same pattern (the plan lists them) |

   The `low confidence` reasons come from the segmenter (`borders.json` `reasons`) and keep their wording.
5. **Chapter-position bar**: a thin bar (8px) the width of the card; each scene of the chapter a segment with a 1px
   `--rule` divider, the card's span filled `--ink` (selected/current), a leftover's span the same. Under it, muted:
   "6:52 to 7:41 of 38:40". `role="img"` with that sentence as its label. A chapter item (bible, names) has no bar.
6. **The leftover's decision block** (Leftovers only, decided), between the bar and the actions; the same block the
   leftover page shows (ADR 0090, "The leftover page", which holds the details):
   - a player over the leftover plus about 2 s on each side (ADR 0090's leftover preview), with the video's own
     controls and no autoplay **(approved 2026-12-07)**;
   - one line per neighbour scene, `Before: d1-s004 · in-engine scene · 32 s · "…"` and `After: …`, the quote being
     the script-table text of that scene's nearest placed line; a side with no scene has no line;
   - one line on spoken lines: "No spoken lines", "2 spoken lines, from d1-s005's event", or "Spoken lines not
     known".
   Nothing else: no times beyond the bar's sentence, no explanation of the choices.
7. **Actions**: one primary, then "Skip for now" as a link button (`.linkish`) at the right. The leftover card is the
   exception: four choices of equal weight and no primary (below).

   | Stage | Primary (`.btn.p`) | Where it goes |
   |---|---|---|
   | Disagree, Borders | Check this scene → (decided) | `/scene/d1-s005#borders`; the card never confirms a border |
   | Leftovers | none: Add to the scene before · Add to the scene after · Make it a scene · Nothing to describe here (`.btn` each, decided) | `POST /api/leftover/<chapter>/<start>-<end>` (ADR 0090), stays on the queue |
   | Describe | Run pass 1 **(approved 2026-12-07: runs from the card)** | `POST /api/run/<scene>`, stays on the queue |
   | Check | Open the scene card → / Open names → / Open the story bible → / Open pass 2 → | the item's `url` or `#card` |

   **The leftover card's choices (approved 2026-12-07):**
   - No primary: a `.btn.p` on one choice would be a pre-selected answer. This is an exception to ADR 0091's "one
     primary per work card" **(approved 2026-12-07)**.
   - From the card, "Make it a scene" and "Nothing to describe here" take the whole leftover (there are no sliders);
     an Add button is absent on a side with no scene (ADR 0090's edge cases).
   - Trimming: the card's title, "41 s after d1-s004", links to the leftover page, where the sliders are **(approved 2026-12-07)**.
     No extra button or hint.
   - Each choice shows its result as the Undo toast (below) and the next card replaces this one.

8. **"Why this order?"**: a closed `details` under the actions (decided): the three reasons from the decision, in
   three short lines.

Behind the card, nothing: no "stack" edges **(approved 2026-12-07: the concept board draws two card
edges behind it; they are a new component and the progress bar already says more follow)**.

### The stage strip
Above the card, one line of meta text (muted, `·` separators, ADR 0091's glyph list): `Disagree ✓ · Borders 9 of 14 ·
Leftovers · Describe · Check`.
- A stage with nothing open shows `✓` after its name (screen readers get "done").
- The current card's stage is `--ink` 600 and shows **done of total** for that chapter; the others show only their
  name (open counts dropped, nobody acts on them; the page still keeps them for the stage-change line) **(approved 2026-12-07: what "3 of 5" counts)**. "Done" uses the same predicates as the
  progress bar.
- Stage names are plain text, not links **(approved 2026-12-07)**: a link would let the maintainer
  jump the order the stages exist to enforce; the list view is there for that.
- Disagree, Borders and Describe are always shown (Describe only when a runner is configured). Leftovers and Check
  are shown only when the chapter has an open or done unit of theirs, so before ADR 0090 lands Leftovers is absent.

### Progress
Under the page header, one line: "12 of 21 done in d1" and a bar (6px, track `--rule-soft`, fill `--done`,
`role="progressbar"` with `aria-valuenow`/`aria-valuemax`). The counts are derived per chapter, never stored
**(approved 2026-12-07)**:
- **open** = the chapter's queue items (deck cards; file problems excluded);
- **done** = one per finished unit: each scene whose borders are `confirmed()`, each leftover made a scene or skipped
  (ADR 0090's rows) or added to a neighbour (its live border row with the `leftover joined:` reason, ADR 0090)
  **(the join count approved 2026-12-07)**, each job type in state `done` or running on a runnable scene, each reviewed scene card and pass 2
  scene, a confirmed bible, decided names;
- **total** = done + open. It can grow (a leftover appears) and a unit can move back from done to open (a confirmed
  scene goes stale), which is the truth.

### Skip for now
"Skip for now" sends the card to the end of its own stage. **Where skips are kept (approved 2026-12-07): in the server's memory**, a set in `create_app` like the runner's runs (ADR 0069), keyed by the item's identity
`(panel, scene, url)`. Order among skipped cards: oldest skip first, so repeated skips cycle through the stage like a
deck.
- `POST /api/queue/skip {"key": …, "on": true|false}`; `on: false` is the toast's Undo.
- A skip ends when the item leaves the queue or changes stage (a "not reviewed" scene that becomes a conflict jumps
  to stage 1 and is not skipped there).
- A restart forgets skips. The alternatives: `sessionStorage` (per tab, so `/next` and `/api/queue`, which the server
  computes, would not honour it) and a `corrections.db` row (a log of decisions would carry non-decisions, and export
  and History would have to skip them). Memory is the only one where every page and `/next` agree, at the cost of a
  restart.
- Key `s` on the queue page **(approved 2026-12-07: `s` sets the start on the scene page, so the same
  key means two things on two pages; the alternative is `k`)**.

### After an action: Undo toast
Work happens on the scene, leftover, bible, names and pass 2 pages, and a leftover's choices also on its card.
**(approved 2026-12-07)** A save
on the scene page and an action on the leftover page return to `/` instead of jumping to the next item's page
(today's `r.next`), so the next card's reason and the stage strip are seen before each item. One extra click per item,
about a second.
- Before navigating, `review.js` puts `{said, recorded}` in `sessionStorage` (`said`: "Confirmed the borders of
  d1-s004."; `recorded`: the correction ids the save returned). The queue page shows ADR 0091's toast with **Undo**,
  which posts `/api/correction/<id>/revert` for each id (newest first) and reloads.
- Skip's toast: "Skipped d1-s004 for now." with Undo (unskip).
- A leftover choice on the card stays on the queue: its toast says the result, "Added 41 s to d1-s004.", "Made
  d1-x001 from 41 s.", "Marked 41 s as nothing to describe." **(wording approved 2026-12-07)**, with
  Undo reverting the ids the request returned, newest first (ADR 0090: a join is one border row, a new scene three,
  a skip one).
- Run's toast: "Started pass 1 on d1-s004." **without** Undo: a started run cannot be taken back (ADR 0091's rule 2
  exception); the run panel on the scene page shows its progress.
- Bible confirm returns to `/` with "Confirmed the d1 story bible.", no Undo (it writes `bible.json`).

### Stage-change line
When a stage of the current chapter empties, one line in the toast's place, `role="status"`: "Borders done · 2
leftovers appeared". **(approved 2026-12-07)** The page keeps the last strip counts per chapter in
`sessionStorage`; on load it compares: a stage that went from open to 0 is "<Stage> done", and a later stage that grew
says how many appeared. When both an Undo toast and this line apply, the line is the toast's second sentence, so one
toast carries both.

### All clear
No deck items: the header status is `ok` "All caught up"; the work area holds ADR 0091's empty state: "Nothing is
waiting ✓" as its first line, then "Every scene's borders are confirmed, no time sits outside a scene, and every job
has run." and "Open chapter d1 →" (the last chapter worked on). No animation **(approved 2026-12-07:
the concept board draws the check once; a static ✓ needs no new motion component)**. File problems still show their
note above it.

### URLs and keyboard
- `/`: the card for the first item. `/?view=all`: the list view (below). `/next` stays: a redirect to the first
  item's work page, honouring skips (the chapter page's "Review next →" and old bookmarks keep working).
- `/api/queue` gains `stage` and `skipped` on each item; `rank` goes.
- Keys: Enter on the focused primary (focus starts there; on a leftover card, which has no primary, focus starts on
  the player, so Enter picks nothing **(approved 2026-12-07)**); `s` skip (see above); `u` Undo while a toast shows
  **(approved 2026-12-07)**. Keys are ignored while focus is in a field.

### What the "All scenes" table becomes
**It leaves the queue page (approved 2026-12-07).** Each chapter page already lists its scenes in
order with state and a Listen link (`chapter.js`); it gains the one column the queue table had and it lacks, a
History link. The queue's rail keeps "Chapters" (links to those pages). The rail also gets "All items (N)", the
list view at `/?view=all`: the same ordered queue as today's list, grouped under the stage names, one canonical list
row per item (scene, the sentence, at most one pill), each row a link; skipped items are marked "skipped" in muted
text. The model-agreement table moves under the list view (reference data, not a next action). Why not keep the
table under the card: it would put 14+ rows of reference below the one thing to do and push the page past the fold
for no decision.

## The bible

### Header
The page header (ADR 0083's `.phead`) stays: kicker "Chapter d1", title "Story bible", the status pill
(`bible_status`), the summary line, and under it the progress line "12 of 31 characters done" with the same bar as the
queue. The header has no primary; the character card holds it (as the names card does, ADR 0091).

The character card, a work card, has a header of two fixed rows (audit P4):
- **Row 1** (`grid-template-columns: 1fr auto`): the title "Wren" (`h2`, the shown name as today's `shown`, or the
  label for an entity with no speaker) with " · 3 of 31" in muted text; on the right ← Previous (`.btn`), Next →
  (`.btn.p`), All characters (`.btn`, `aria-expanded`; no count, the title already says "of 31").
- **Row 2** (meta line, muted): "8 shots in 3 scenes" (the kind is shown only for a "place", the id `char-007` is
  dropped from the line and stays in the URL), and at most one pill: `todo` "to mark", `ok` "done", or `stale` "placed again" (audit P9: one pill, no `.badge`).

"3 of 31" is the position in the draft's entity order, which never changes while the page is open. Previous and Next
walk that order and wrap at neither end: on character 1 Previous is disabled with the reason "This is the first
character"; on the last, Next → is replaced (below).

**Which character opens first:** the first one still to mark in entity order. The URL keeps it:
`/chapter/d1/bible#c=char-007`, updated with `history.replaceState`, so a reload or a link returns to it
**(approved 2026-12-07)**. Navigation is client-side; the server still embeds every entity's data in
`data-entities`, and only the shown character's images are in the DOM.

Keys **(approved 2026-12-07)**: ← and → (or `[` and `]` when an image has focus) move between
characters while focus is not in a field; `/` opens All characters with the search focused. Ctrl+S saves the
character, as today.

### The character list
"All characters (31)" opens a reference panel (ADR 0091) **in place under the header**, not a dialog **(approved 2026-12-07:
a native dialog would be a new component kind)**:
- A search field (the canonical field box, visible label "Find a character"), matching the shown name and the label,
  case-insensitive (the id is not shown, so it is not searched).
- **To mark (19)**: list rows in entity order, each the name, the reason in muted text ("6 frames to mark", "needs
  placing", "not saved"), the open character marked with the current-row bar. A click opens it and closes the panel.
- **Done (12)**: a closed `details` with the same rows.
- Escape closes the panel and returns focus to the button.

### Tiles
Every tile has the same fixed shape (audit P1, P10), on the stage panel:
1. **The frame**, 16:9; the whole image is the lightbox button (`button.thumb`).
2. **The caption**, clamped to two lines with a reserved two-line height: the scene and shot link, then the line.
3. **The action row**, pinned to the bottom (`margin-top: auto`), `grid-template-columns: 1fr auto`:
   - left: before an answer, muted "Suggested: keep" or "Suggested: drop" (the model's current pick, so nothing is
     pre-selected, rule 4) **(approved 2026-12-07)**; after an answer, empty (the pressed segment says
     it once, rule 7);
   - right: the segmented choice **Keep | Drop** (`.seg`, stage variant: pressed `--fleet-head` fill and
     `--fleet-stage` text, edge `--fleet-dim`, 40px, `aria-pressed`, `data-decision`). Same size and place in every
     state, so a click moves only the pressed fill.
4. **"Splits off"**, its own line under the row, a toggle (`aria-pressed`, stage button) on every tile whose shot is in
   the card. It toggles the tile's scene: every tile of that scene in this character shows the state, since a split
   moves scenes, as "not this one" does today. Split ticks stay on the page until **Split off N scenes** (the
   character's action) sends today's `split`.
5. A card that needs placing (ADR 0080) shows **View large** as a stage button in the action row's left cell, in place
   of the collapsed 2px one (audit P5); a click on the frame places the speaker as today.

### Marks: the tile states
Two data states (audit P2): in the card or not; the old "removed" state and its dashed edge go. Each state has one
cue on the frame plus the segment:

| State | Frame | Segment | Other |
|---|---|---|---|
| unanswered | full colour, 1px `--fleet-dim` edge | neither pressed | "Suggested: …" |
| Keep | full colour, the grease-pencil circle | Keep pressed | |
| Drop | image at .45, 1px `--fleet-dim` edge (about 6:1, audit P6) | Drop pressed | |
| Splits off | image at .45 | (as answered) | a `stale` "Splits off" pill over the frame's corner; controls at full contrast (audit P3) |

Keep and Drop post today's `shot` action when the answer differs from the current pick, and always record the
answer (see "Data and state"). Unpicked candidates and removed shots both read "Drop", so a removed placed shot stays
listed after a reload: `bible.card_frames` will list every shot the entity was placed in on this draft, from the
draft and its edit rows, which ends `keepRemoved`'s page-only map.

### The circle
Keep's feedback (decided): an SVG ellipse drawn over the frame like a grease pencil.
- One hand-drawn-looking path (a slightly open, slightly tilted loop, about 92% of the frame's width, overshooting its
  start), stroke `--fleet-head` 3px with a 1px `--fleet-stage` halo underneath, so it keeps 3:1 against any image.
  It is the kept cue: it replaces the design system's 2px `--fleet-head` edge **(approved 2026-12-07)**.
- On the Keep click it draws itself once by `stroke-dashoffset`, over `--dur` (about 300ms), ease-out. Under
  `prefers-reduced-motion: reduce`, `--dur` is 0, so it appears drawn. On page load and on navigation, kept tiles show
  it drawn, without motion. Undo or Drop removes it without motion.
- `aria-hidden`; the pressed segment carries the state for screen readers and greyscale (rule 8).

### Show more
At most 8 tiles; the 8 are picked as `speaker_cards` picks frames today: the first frame of each scene, then the rest,
in story order. Beyond 8, a stage button "Show 4 more" under the grid reveals the rest in place; it does not
collapse again. **A character is done only when every frame has an answer, shown or not (changed by the maintainer,
2026-12-07).** Hidden frames never keep the model's pick on their own. While frames are unanswered, the action row
shows one secondary button (`.btn`), **"Keep the rest as suggested (N)"**, N being the unanswered frames, shown or
hidden. The user presses it themselves: it records each remaining frame's suggestion as its answer (the same writes as
pressing Keep or Drop on each) and shows an Undo toast ("Kept the rest as suggested (N).") that reverts them in one
step. With no unanswered frames the button is absent. A speaker with 40 frames needs 8 answers and one press, or 40
answers.

### Fields and actions
Under the tiles, the fields row (audit P8): Label, Full and **Name in the script** (renamed from "Who is this (name in
the script)"), one canonical field box each, one-line labels, `align-items: end`. Under it the character's action
row: **Save** (`.btn`, with `.dirty` "Not saved" beside it while dirty), **Split off N scenes** (disabled with its
reason, today's `splitProblem`), **Merge into…**. The audit's P9 duplicate ("saved" pill and a disabled Saved button)
goes: the row 2 pill says the state, Save keeps its label.

Unsaved text survives navigation: bible.js keeps each character's typed fields in memory, as it keeps them per card
today, and the character stays "to mark" ("not saved") until saved.

### When a character is done
Done = not needing placing, no unsaved fields, and every frame answered (hidden ones too). A character with no frames at all has
nothing to mark: it counts as done once its fields are saved on this draft, and the rail keeps today's "has no shots:
pass 2 will never see it" warning **(approved 2026-12-07)**.

### Confirm
On the last character in entity order, **Confirm bible** (`.btn.p`) takes Next →'s place (decided). Before every
character is done it is disabled, with the reason beside it (`aria-describedby`, rule 3): "19 characters still to
mark" (a character with unanswered hidden frames counts), followed by a link "Go to the next one →". Today's server blockers keep their reasons and come first (no script
table; a card to place). The skipped-scenes acknowledgement and `BIBLE_LOCK` move into "How this page works".
The server refuses a confirm while characters are still to mark, with the same sentence, **and while any frame of any character is unanswered** **(approved 2026-12-07)**, so a second tab cannot
get around it.

### What else moves
- **Characters in the script** (the speaker cards): a closed fold "Where <name> speaks (N frames)" under the
  character's fields shows that speaker's card; the full list of every speaker is a closed fold at the page's foot
  for linking a name on an entity-method draft **(approved 2026-12-07)**.
- The rail's **To do** keeps the server's items (needs placing, placed again, no shots), linking to `#c=<id>`.
- The intro paragraphs go into "How this page works" (ADR 0091), closed.

### The audit, problem by problem

| Audit | Fixed by |
|---|---|
| P1 toggle jumps sideways | the fixed action row, Keep \| Drop pinned right; the names page's `.cand` rules scoped to `.ncard`/`.nrow` |
| P2 one action, two results | two data states; "removed" and its dashed edge go |
| P3 ticked looks like removed, faded controls | "Splits off" pill, only the image fades |
| P4 header changes height | the two fixed header rows |
| P5 2px "view large" | a stage button "View large" |
| P6 1.48:1 tile edge | `--fleet-dim` edge; the circle for kept |
| P7 add and remove look alike | the Keep \| Drop segment |
| P8 misaligned select | one field box, "Name in the script", `align-items: end` |
| P9 mixed chips | one pill in the meta row; kind, id and count as muted text |
| P10 uneven tiles, pointer cursor | caption clamp, pinned row, no leaked `cursor: pointer` |
| P11 faded disabled Confirm | disabled at .45 with its reason beside it (ADR 0091's disabled rule); 900px and dark checked |

### Hidden or dropped
Applying the rule "show only what is needed to act" to both pages:
- **Dropped:** the event id (`EVT_0412`) from the queue card's title; the entity id (`char-007`) and the "character"
  kind word from the bible's meta line (kept in the URL; "place" still shows its kind); the open counts of the
  strip's other stages; the count on the "All characters" button; id matching in the character search.
- **Changed to a clock time:** raw seconds in the conflict sentence (412.5 s becomes 6:52). A duration ("41 s after
  d1-s004", "+2.2 s") stays, since it is the amount to act on.
- **Already behind a fold:** the three reasons ("Why this order?"), the intro paragraphs and the lock note ("How this
  page works"), each speaker's card, the model-agreement table (list view), the Done characters.

## Design system

Components used, all from ADR 0091: page frame (`.phead`), work card (one `--accent` rule), list row, current row,
reference panel, stage panel, frame tile, note, empty state, toast with Undo, primary, secondary, stage button, link
button, segmented choice (stage variant), image button, field box, pill (`todo`, `ok`, `bad`, `stale`), `.sect`
label, `details` fold, the glyphs → ← ✓ · …, and on the leftover card the scene page's video player. If ADR 0091's
inventory has no entry for the player, it joins the additions below as a fourth **(approved 2026-12-07)**.

Colour meanings used: `--accent` act here (the primary, the work card's rule, focus, links); `--conflict` the `bad`
"needs you" pill and file-problem note; `--done` the `ok` pills and the progress fill; `--stale` the "Splits off" and
"placed again" pills; `--ink-soft` the `todo` pill and "Not saved"; `--ink`/`--fleet-head` selected and current (the
pressed segment, the current-row bar, the card's span on the position bar, the circle); `--muted` meta text, the
strip, "Suggested: …".

**Three additions, which amend ADR 0091** (its rule 9: a new kind needs an ADR and an inventory entry first):
1. **Progress bar**: 6px, `--rule-soft` track, `--done` fill, always with its sentence.
2. **Chapter-position bar**: 8px, scene dividers `--rule`, the current span `--ink`, always with its time sentence.
3. **Keep circle**: the frame tile's kept cue, `--fleet-head` 3px stroke with a `--fleet-stage` halo, drawn over
   `--dur`.
Each gets an inventory entry on `/styleguide` and a `design-check.mjs` kind before a page uses it.

## Data and state

No schema change. `corrections.db` keeps its one table and three kinds.

- **`QueueItem`** (`state.py`): `rank` is replaced by `stage: int` (1-5) and `kind: str` (the short word for the
  chapter page's pill: "conflict", "stale", "to review", "leftover", "not run"); `reason` becomes the sentence. The
  producers set them: `build_queue`, `bible.queue_items`, `namecands.queue_items`, `pass2review.queue_items` and
  `verdict_items`, the not-run hook in `app.queue()`, and ADR 0090's leftover items (stage 3, not its proposed rank 5).
  File problems get `stage = 0` and render as the note.
- **Sort**: `build_queue` sorts by `(stage, skipped position, order[scene], panel order)`; skips are passed in from
  the app's set. The chapter page's `{i.scene: i for … if i.panel == "borders"}` keeps working; its pill reads `kind`.
- **`pages.py`**: `_RANK_PILL` and `BADGES` go; `queue_page` renders the card, the strip, the progress, the note, the
  all-clear and the list view.
- **Skips**: a set in `create_app`'s memory; two endpoints.
- **Progress counts**: a pure function beside `build_queue` (`progress(chapter, …) -> (done, total, per_stage)`),
  computed on each page build from the same views.
- **Bible marks**: one new correction target, `bible.marks` (beside `bible.PLACE`), scene = the chapter, `based_on` =
  the draft's SHA-256, value = the whole map `{entity id: {"<scene>:<shot>": "keep" | "drop"}}`, as the `bible` target
  stores the whole entity list. Each answer writes one row (and a `bible` row when the pick changes); Undo reverts
  them, newest first. A new draft makes old marks inapplicable (their `based_on` differs). Marks of an entity removed
  by a merge are ignored; a split's new entity starts unmarked. `bible.json` and pass 2 never see marks.
- **Bible state**: `bible_page` embeds each entity's frames (all, the first 8 flagged), its marks and its done state;
  `bible-plan.js` gains `doneOf(entity, marks, dirty)`, `firstToMark(entities)`, `tileState(choice, mark, ticked)`
  and drops `keepRemoved`; `cardState`'s "unsaved / needs placing / no shots / saved" become "to mark / done / placed
  again".
- **Export, History**: History lists `bible.marks` rows as "marked frames" lines; export ignores them.

## Dependencies and build order

- **ADR 0091 (design system) first.** Its foundation PR (inventory, `design-check.mjs`, the skill, `--step--2`) and
  its AA-failures PR must be merged; the three additions above join the inventory in this work's first PR.
- **ADR 0090 (leftover clips) before the queue's stage 3** has items. The queue redesign can merge first with stage 3
  empty (the strip hides Leftovers until a chapter has one), and ADR 0090's queue items then use `stage = 3`
  instead of its proposed rank 5.
- **Order** **(approved 2026-12-07)**:
  1. Mockups at high fidelity in the real `review.css`, approved (ADR 0091's skill, steps 1-4).
  2. **Queue PR**: `QueueItem.stage`/`kind`, the sort, the sentences, skips, progress, the card, strip, list view,
     Undo toast, stage-change line, all clear; the chapter page's History link; the three inventory additions.
  3. **Bible PR**: marks, one character at a time, the list, tiles, circle, show more, confirm; audit P1-P11.
  4. ADR 0090 lands its leftover items in stage 3 (or, if it merged first, a one-line change from rank to stage).

## Verification

**pytest** (`review/tests/`), each red without its change:
- `test_state.py`: the stage of every reason; chapter order inside a stage (a low-confidence d1-s002 comes before a
  stale d1-s009, where today's rank puts the stale one first); after a border save on d1-s004, d1-s005's "neighbour changed" item is first;
  a leftover after every border item; a not-run item after every leftover; Check items last with card, names, bible,
  pass2 order; a skipped item last in its stage and nowhere else; a skip that ends when the item changes stage.
- the sentences: one test per reason, exact text.
- progress: done + open = total; a stale confirmed scene moves a unit from done to open; a leftover adds one.
- `test_pages.py`: a border or conflict card has one enabled `.btn.p`, "Check this scene →", linking to
  `#borders`, and no control that posts a border; a leftover card has no `.btn.p`, the four choice buttons (an Add
  button missing on a side with no scene), a player whose window is the leftover ± about 2 s, the two neighbour lines
  and the spoken-lines line, and no text after the buttons before a click; a Describe or Check card has one enabled
  `.btn.p`; the strip shows `✓` for an empty stage; the all-clear page has
  no primary; the list view groups by stage; the queue page has no "All scenes" table; the chapter page's scene list
  links History.
- skip endpoints: skip, unskip, unknown key 400, `/next` honours a skip.
- `test_bible.py`: a `bible.marks` row is stored against the draft's hash and ignored for another draft; Keep on an
  unpicked candidate writes a `bible` row and a marks row, Keep on a picked one only a marks row; Undo reverts both;
  done needs every frame answered, hidden ones too (8 answered of 12 is not done); "Keep the rest as suggested"
  writes one answer per unanswered frame and its Undo reverts them all; confirm refused with "N characters still to
  mark" while any frame of any character is unanswered, even if every shown tile is answered; a removed placed shot
  is still listed after a reload.
- Mutation checks with `scripts/mutate.py` on the sort key, the stage map, `doneOf` and the confirm gate.

**Browser** (existing tools through `cdp.mjs`, demo data):
- `browser-check.mjs`: the queue card, skip and its Undo, a border card's "Check this scene →" opening the border
  page, a border save there that returns to the queue with the toast and Undo, each leftover choice from the card
  with its toast and Undo (the leftover is back after Undo), the stage-change line, the all-clear state.
- `bible-check.mjs`: Next/Previous, the list's search and Done fold, Keep/Drop with no element moving more than 0.5px
  (the audit's measure), the circle drawn and instant under emulated reduced motion, Show more and "Keep the rest as suggested" with its Undo (Confirm stays disabled until pressed), Splits off then Split,
  Confirm disabled with its reason and enabled on the last character once all are done; 1440 and 900, light and dark.
- `js-check.mjs`: the new `bible-plan.js` functions in Node.
- **`design-check.mjs`** passes on both pages with their drift entries removed: one primary (none on a leftover card),
  sizes per kind, colour meanings, disabled reasons, nothing pre-selected (the Keep | Drop groups, the leftover
  card's four choices), motion (the circle's duration is 0 under
  reduced motion), contrast (the circle's halo and the `--fleet-dim` edges).
- `scripts/check.sh` in full; `capture.mjs` screenshots of both pages in both themes for the PRs.

## Risks
- **Returning to the queue after each save costs a click per item** (about 1 s; ch1 has 14 scenes plus leftovers and
  runs, so well under a minute per chapter). If it feels slow, the scene page can jump straight to the next item and
  show the toast there; that is the alternative named in ADR 0092.
- **Skips vanish on restart.** Accepted: "for now" means this session; the item is still in the queue.
- **Stage-first order across chapters** moves the card between chapters within a stage; the progress line follows
  the card's chapter, so its denominator changes when the card does.
- **Undo of a full-snapshot row** (bible, bible marks) only works on the newest row; the toast's Undo lasts until the
  next action, so it is always the newest. Another tab's save in between makes the revert a no-op; the page reloads
  and shows the truth, as names does with its 409.
- **The circle over bright frames**: the halo keeps 3:1; `design-check` measures it on the demo frames, which are
  synthetic, so a real ch1 frame is checked by hand once.
- **"Suggested: keep" invites agreeing without looking.** It is muted text, not a pressed segment, and Keep is one
  click either way; the alternative (hiding the model's pick) would make a 31-character review start from nothing.
- **31 characters × every frame** could be hundreds of clicks per chapter, so "Keep the rest as suggested (N)" is
  the one-press way to accept the model for what the user has not looked at, chosen by the user and undoable. The
  real count of presses versus answers is measured on ch1 during the build and goes in the learning log. It is the
  cost of the page saying "done" honestly.
- **ADR 0090's spec proposed rank 5 for leftovers.** Whichever merges second changes one line.
