# fleet-review design system: one canonical set, an inventory page, and a design-rules skill

Approved by the maintainer 2026-12-07.

**Date:** 2026-12-07 · **ADR:** [0091](../../adr/0091-fleet-review-design-system-inventory-and-rules.md) (Proposed) ·
**Amends:** ADR 0047 (the look) · **Builds on:** ADR 0083 (page frame), 0084 (narrow screens, work first), 0088 (names
card), 0089 (`--field-edge`)

The choices that were open are marked **(approved 2026-12-07)**: the maintainer answered yes to each of them. ADR
0091 stays Proposed until its PR is approved.

**Inputs** (local only, not committed; demo data only): a component census of main `fa300a3` (every page at 1440 and
900 wide, light and dark, measured with `getComputedStyle` in headless Edge through `review/tools/cdp.mjs`) and a
story-bible page audit (problems P1-P11). Drift ids D1-D24 and failure numbers below are the census's.

## Why

The maintainer, after using the app: the pages are **"inconsistent"**, interactions feel like **"jank"**, and **"tags
don't tell me things I need to know"**. The census puts numbers on it:

- **8 pages, 11 component kinds, 115 variants in use, 24 drift cases** (differences with no stated reason).
- **Control heights 33, 36, 37, 40, 42, ~44 and 58px** (D1); five "selected" styles (D5); three disabled opacities
  (D3); four uppercase-label sizes (D15); six body sizes (D17); three empty states (D23).
- **`--accent` carries 14 meanings**: the primary action, focus, links, "needs you", the current answer, unsaved, an
  error, "moved", game events, selection, the open row, the in-effect row, the zoom band and the brand. `--stale`
  carries four.
- **7 contrast failures**: the stage button edge and unpicked tile edge 1.48:1, the segment dividers 1.32:1, image
  button edges 1.42:1, a collapsed button's text 1.04:1, "moved" on the stage 3.08:1, the dark error toast 3.03:1.
- **Tags that say nothing new**: queue pills hold whole sentences (up to 434px), a scene's state is said four times on
  the chapter page, history rows carry an accent bar and an "in effect" pill for one fact.

Per-page fixes (the bible audit, ADR 0089) work, but the next page drifts again because there is no shared reference.
This spec makes one: a canonical set, a page that shows it, a skill that applies it, and a check that holds it.

## The rules

The maintainer's rules, numbered so the rest of the spec, the skill and the check can cite them:

1. **One primary** action per view.
2. **Act, then confirm**: no explanation before a click unless the action is hard to undo; afterwards a toast with
   **Undo**. A line that says what a button will do ("Save keeps it") is removed; the result is shown afterwards in
   the toast. Long explanations go in a closed "How this page works" fold.
3. **No disabled control without a reason** next to it: one short line that states the blocker ("Start must be
   before end."), shown only while the control is disabled. This is not rule 2's consequence text: it says why the
   control cannot be used, not what it would do.
4. **Nothing pre-selected** for the user. A saved answer (from the server) shows as pressed and carries `data-saved`.
5. **Work first** on narrow screens (ADR 0084).
6. **WCAG AA**: text 4.5:1, control edges 3:1 (`--field-edge`, ADR 0089).
7. **Say each meaning once** (colour OR pill OR sentence); fewer tags, each one something the user needs.
8. **Calm motion**: motion respects `prefers-reduced-motion`, nothing flashes or pulses, meaning survives without
   colour. This is a tool for an accessibility mod.
9. **Only what's needed to act**: anything only occasionally useful goes behind a closed fold or a link, or is dropped, including internal ids, raw log text and counts nobody acts on (added 2026-12-07).

## The canonical set

Sizes are at 1440 wide (1rem = 17px, `--step--1` = 15.3px, `--step-0` = 17px). Tokens are in
`review/src/fleet_review/static/review.css`; the inventory page prints the measured values beside each sample.

### Scale

| What | Canonical | Folds |
|---|---|---|
| Single-line control height | **40px** min (button, segment, input, select, stage button) | 33, 36, 37, 42, ~44, 58 (D1) |
| Control text | buttons and segments `--step--1` 600 lh 1.2; fields `--step--1` 400 lh 1.5 | 14.5 seg, 13.3 pill-button, lh 1.4/normal (D2) |
| Small text | **one new token `--step--2` = 0.82rem (13.9px)** for `.why`, hints, pills and the caps label **(approved 2026-12-07)** | 0.78, 0.8, 0.82, 0.85, 0.92rem (D15, D17) |
| Body | `--step-0`; rail body `--step--1` | 0.92rem rail body |
| Padding | buttons `0.5em 0.9em`; fields `var(--space-2) var(--space-3)` | 6.1/11.5, 7.7/13.8, 8.5/11.1 |
| Radius | `--radius` (8px) for controls and boxes; 999px for pills only; 4px for `kbd` and frames | the pill-shaped button (D6) |
| Gap between adjacent buttons | `var(--space-2)`, always | 0, 4px, 8.5px (D22) |
| List and table row | min **44px**, `padding: var(--space-3) 0`, 1px `--rule-soft` below; head row 1px `--rule` | 41, 43, 50, 52 (R1-R4, R6) |
| Disabled | opacity .45 everywhere, plus a reason (rule 3) | .6 bible save, .7 bible select (D3) |

### Buttons (folds B1-B17)

| Kind | Class | Look | Folds |
|---|---|---|---|
| **Primary** | `.btn.p` | `--accent` fill, `--on-accent` text, 40px. **At most one enabled per screen** (rule 1), in `.phead .primary`, or in the names card's action row when the header has none. It follows the state (review.js already moves it). A dirty card's Save stays secondary; the "Not saved" line says it is dirty. | B2, the bible's dirty Save |
| **Secondary** | `.btn` | transparent, 1px `--rule`, 40px; hover fill `--rule-soft` (about 1.3:1, visible; fixes D7) | B1, B10 unlit answers, B16, B17 (Mark choices gets an `auto` cell and does not wrap) |
| **Stage button** | `.stage button` | 40px, `--fleet-stage-2` fill, 1px `--fleet-dim` edge (about 6:1, fixes failure 1), hover edge `--fleet-head` | B5, B6, B7, B8 (D4, D6) |
| **Link button** | `.linkish` | inherits type, accent underline, hover accent; pressed = ink 600 + 2px underline. Back links read "← Back to <place>" (D20). `.open-row` stays as the table's row title, no underline. | B11, B12, the listen and history back links |
| **Segmented choice** | `.seg` | any 2-5 way choice: 40px, outer edge and dividers `--field-edge` (fixes failure 3), pressed = `--ink` fill + `--paper` text with `aria-pressed`; on the stage pressed = `--fleet-head` fill + `--fleet-stage` text, edge `--fleet-dim` | B9, the names card's lit answer (was `.p`, D5), the bible tile Keep \| Drop (audit P7) |
| **Image button** | `button.thumb` | no edge of its own; the frame's container gives it. "View large" is a stage button, not a thumb (audit P5). | B13, B14, B15 |

### Pills (folds P1-P4, P7)

One component, `.pill`: `--step--2` 600, `padding: 0.08em 0.65em`, 1px currentColor, radius 999, **one to three
words**. The word carries the meaning and the colour repeats it, so it survives without colour (rule 8).

| Kind | Token | Says |
|---|---|---|
| `todo` | `--ink-soft` | still yours to do |
| `ok` | `--done` | done, confirmed, saved, in effect |
| `bad` | `--conflict` | a problem |
| `stale` | `--stale` | made against something that changed |

- **At most one pill per row or card header**, and only when the state changes what the user does next (rule 7).
- **The `plain` kind and `.badge` go**: a fact ("character", "sampled", "F only") is muted text in the meta line, not a
  chip **(approved 2026-12-07)**; the census kept `plain`, but it is the tag that tells the user
  nothing to act on.
- Queue reasons: the pill is the kind's word ("conflict", "stale", "to review"); the sentence is the row's text (D9).
- History kinds become sentence-case text, not chips (D10); the live row keeps only its `ok` "in effect" pill.
- The header says the state once: the pill, or the summary sentence, not both saying "3 to decide".
- `pill()`'s docstring is corrected (D24).

### Fields (folds F1-F5, F9, F12)

- **One box** for input, textarea and select: `--raised` fill, 1px `--field-edge`, radius 8, `var(--space-2)
  var(--space-3)`, `--step--1`/1.5, min-height 40px. Focus is the global accent outline only; the edge does not change
  (folds the double ring and the ink focus edge, D18). Select gets the same edge and padding and no top margin (D11).
- **Large field**: the names card's one guided field, `--step-0`. The only other size.
- **Natives**: `accent-color: var(--ink)` on paper and `var(--fleet-head)` on the stage, for every checkbox, radio and
  range; radios and checkboxes 1.1rem with a `var(--space-2)` label gap (fixes browser blue, D13).
- **Every field has a visible one-line label** above it (pass 2's brief and full fields; the bible's "Name in the
  script", audit P8). Side labels only in the names open row.

### Rows, cards and callouts

| Kind | Look | Folds |
|---|---|---|
| **List row** | 44px min, `--rule-soft` divider, at most one pill | R1-R4, R6 |
| **Current row** | one marker: a 3px inset `--ink` bar (`--fleet-head` on the stage) | R5, R7 open entry, R8, C7 selected (D19) |
| **Work card** | ADR 0083 card rule: 3px top `--ink`; `--accent` only on **the one card that holds the next action**; the names card's rule turns ink while a table row is open | C1, C2, C4 |
| **Reference panel** | `--raised` box, 1px `--rule-soft`, radius 8; read-only reference only (the bible's "Characters in the script") | C3; D14 becomes deliberate |
| **Stage panel** | `--fleet-stage`, 1px `--fleet-line`, radius 8 | C5 |
| **Frame tile** | the bible audit's proposal (one tile, one Keep \| Drop segment, two states), except **ticked** is the image at .45 plus a `stale` "Splits off" pill, no accent rule | C6 (audit P1-P10) |
| **Note** | 3px left bar in the meaning's token (`--conflict`, `--stale`, or `--ink` for a plain ask), `--raised` fill, bold first word | C9, C10 `.ask` |
| **Empty state** | one `p.empty`, muted, no rules, says what to do next | C11 (D23) |
| **How this page works** | a closed `details.how` directly under `.phead` (work first: it costs one line) **(approved 2026-12-07)** | long `.why` sentences and intro paragraphs |

### Headings and labels (folds H1-H12)

`.phead` unchanged (kicker, title, state, one primary, and its reason only while the primary is disabled: one line
that states the blocker, never what the button will do; for example the borders header keeps "Start must be before
end." while Confirm is disabled and drops any line describing what Confirm does). Section heading: Fraunces `h2` with the 1px ink
rule. Small heading: Fraunces `h3`, nothing inside it but text (pass 2's badge leaves, D8). **One caps label**,
`.sect` (`--step--2` 600, 0.1em, `--muted`), for the kicker, rail titles and column heads (folds `.kick`, `.nhead`,
`.kind`; D15). On the stage: sentence-case `.row-title` in Public Sans 600, `--fleet-dim` (D16). The names card name
uses the title's weight, 600.

### Toast and inline status

- **Toast** (`#toast`, `role="status"`): unchanged look. For an action that can be undone it carries an **Undo** link
  button and stays until the next action or 10 seconds after the pointer and focus leave it, whichever is later
  (WCAG 2.2.1) **(approved 2026-12-07)**. Each page wires its own Undo when it is migrated; the
  inventory shows the component.
- **Error toast** (`role="alert"`): text `--on-conflict` (#fff light, `--paper` dark, about 6:1; fixes failure 7).
- **Not saved**: one style, `.dirty`, the words "Not saved" (or "N changes not saved") in `--ink-soft`, no dot, no
  pulse (folds T3, T6, M2, M3; D12) **(approved 2026-12-07)**.
- **Validation error**: `--conflict` text next to the control that caused it; the primary's reason says why it is
  disabled (T3's accent error goes).
- **Moved**: `--fleet-ink` 600 on the stage (fixes failure 6).

## The colour vocabulary

**One meaning per colour** (rule 7). From now on **`--accent` means "act here": the next action and where a click or
key acts.** It is the primary fill, the focus outline, link underlines and hover, and the card rule of the one card
that holds the next action. Nothing else. (The census phrased it as "the next action only"; focus and links are kept
because they mark where acting happens.) **(approved 2026-12-07)**

| Meaning | Token | Where |
|---|---|---|
| act here | `--accent` | `.btn.p` fill, `:focus-visible` outline, link underline and hover, the work card that holds the next action, the names card (`.ncard`) while it holds the next step |
| a problem or an error | `--conflict` (`--fleet-conflict` on the stage, about 5.4:1 on `--fleet-stage-2`) | `bad` pill, conflict note, validation text, error toast, failed run dot, over-limit counter, the rail's "problem" mark, acceptance out of band |
| done | `--done` | `ok` pill, acceptance band, run done |
| made against something that changed | `--stale` | `stale` pill and note only |
| still yours to do (to review, or not saved) | `--ink-soft` | `todo` pill, `.dirty` "Not saved", strip outline of scenes to review, running run dot |
| selected, current, open | `--ink` (paper), `--fleet-head` (stage) | pressed segment, current row bar, strip ring, alignment dot, picked tile, place marker, zoom band (ink at 12%) |
| a secondary fact | `--muted` | meta text, `.why`, `.sect`, facts that used to be `plain` pills |
| a game event | `--event` (rename of `--neighbour`, same amber; `--fleet-event` on the stage) | chapter strip event ticks, stage event ticks |
| stage data | `--fleet-scene`, `--fleet-cut`, `--fleet-ghost` | scene range and speech, cuts and voices, machine border; each named in the stage legend |
| brand | `--accent` | the brand square only; identity, not state **(approved 2026-12-07)** |

`--low` is deleted (used nowhere). In dark, `--accent` equals `--fleet-scene`; that stays acceptable because the stage
is a bounded world and no stage control uses the accent fill.

**What replaces accent's other uses** (census numbering, 1-14; 15-16 named in the design check's first full run):

| # | Was accent for | Now |
|---|---|---|
| 1 | primary action fill | stays |
| 2 | focus ring | stays (act here) |
| 3 | link underline and hover | stays (act here) |
| 4 | "needs you" card rule | stays, on one card at a time; other work cards are ink |
| 5 | the current answer on the names card | pressed segment, `--ink` |
| 6 | unsaved (borders `.dirty`, bible `.filled`/`.flag`) | `.dirty` "Not saved" in `--ink-soft` |
| 7 | an error ("the start must be before the end") | `--conflict` text by the control |
| 8 | "moved N frames" on the stage | `--fleet-ink` 600 |
| 9 | game event ticks on the chapter strip | `--event` |
| 10 | selection (strip ring, alignment dot, place marker) | `--ink` on paper, `--fleet-head` on the stage |
| 11 | open entry bar (listen), in-effect bar (history) | listen: current-row `--ink` bar; history: the `ok` pill alone |
| 12 | textarea focus border | the global focus outline only; the edge stays `--field-edge` |
| 13 | zoom band | `--ink` at 12% (a selected range) |
| 14 | brand square | stays (brand) |
| 15 | the names table's open row rule (and the names card's while a row is open) | `--ink`; named drift A15, removed by the names migration, one accent rule at a time |
| 16 | the bible `.ask` note's left bar | a plain Note (`--ink` bar); named drift A16, removed by the bible migration (Bible C replaces `.ask`) |

`--stale`'s other uses: history `revert` becomes ink text; "no voices" becomes a plain note (ink bar); the chapter's ⚠
hint becomes a `stale` note without the glyph. `--neighbour`'s "moves" text on listen becomes `--ink-soft`.

**Without colour** (rule 8): every colour above also has a word (pills, notes, "Not saved"), a shape (pressed fill,
current-row bar, ring) or a legend entry. The strip's conflict outline is 2px where the others are 1px
**(approved 2026-12-07)**.

## The glyph vocabulary

Each glyph is always paired with a word; a glyph never stands alone as a control or a state.

| Glyph | Only for | With |
|---|---|---|
| → | going forward to a named place | "Next scene →", "Review d1-s003 →"; the bar says "Next scene →" too, one wording, written `&rarr;` |
| ← | going back | "← Back to <place>" |
| ✓ | a finished step | the step's name; screen readers get "done" |
| … | a control that opens a further choice | "Merge into…", "Other spellings…" |
| · | separating facts in meta text | never inside a button ("Names (3 to decide)") |
| – ± − | numbers only | the numbers |
| ▶ | the native fold marker | the summary's text |

Dropped: ⚠ (the note's colour and bold word already say it), the "Not saved" dot, and "Aa" in the names table, which
becomes the words "capital only" **(approved 2026-12-07)**. "???" in the names table is the game's own
text for a hidden name (data, not a glyph) and stays. No emoji.

## The inventory page

**Route `/styleguide`, registered only by `fleet-review demo`** **(approved 2026-12-07)**. `create_app`
gains `styleguide: bool = False`; the CLI passes `True` for `demo` only, the way it passes `runner=None` for the demo
today. Why demo-only: the page needs no data, the demo is where `capture.mjs` and every `*-check.mjs` already run, and
`fleet-review serve` on real data keeps its route surface unchanged (ADR 0046's strict localhost posture). The cost is
one command (`fleet-review demo`) to see it. The page sits behind the same per-run token as every other route.

**One source.** The page is built by `pages.py` with the same helpers the pages use (`pill()`, the frame, the button
markup) and the same `review.css`; it has no CSS of its own beyond a sample grid. A component that only exists as a
copy on the inventory page would drift from the pages it documents.

**Layout.** Inside the ADR 0083 frame (kicker "Design system", title "Components"). One section per canonical kind,
in the order above. Each sample row shows the component in every state it has:

| State | How it is shown |
|---|---|
| rest | as rendered |
| hover, focus, pressed | forced: the canonical rules are written `:is(:hover, [data-force~=hover])` and the same for `focus-visible` and `active`, so one selector list serves the page and the inventory **(approved 2026-12-07)** |
| disabled | always with its reason beside it (rule 3) |
| error | for fields and the toast |

Beside each sample a small script (`static/styleguide.js`) prints the **measured** height, padding, radius and font
size from `getBoundingClientRect`/`getComputedStyle`, and the **token names** it uses (computed colours mapped back to
the resolved token values, as the census did).

**Both themes side by side** **(approved 2026-12-07)**: the theme tokens move to CSS `light-dark()`
(one value pair per token, one place), so a container with `color-scheme: dark` shows the dark theme next to a light
one. The pages keep following the system theme. If the maintainer prefers not to touch the token block, the fallback
is a page that follows the system theme, with `capture.mjs` screenshots of both.

**Narrow.** A "900 / 390" toggle sets the sample column width so each component is seen at narrow widths (rule 5).

**Drift section.** At the bottom: each open drift case (D-id, page, one line) renders today's markup with today's
selectors next to its canonical replacement, so the maintainer sees what will change. The list is one Python constant
(`styleguide.DRIFT`); a page migration deletes its entries, and the section shrinks to "No drift left." The
consistency check (below) reads the same list as its allowlist, so the two shrink together.

## The design-rules skill

**Where:** `.claude/skills/fleet-design/SKILL.md` in the repo, so every agent working in gpu-fleet sees its
description. Model-invoked (it must fire on its own when an agent touches the UI).

**Description (the trigger):**

```
Design rules for fleet-review's UI. Use before changing what a review-app page shows (review.css, pages.py markup, static/*.js that draws), mocking up a page, or reviewing a UI change.
```

**Draft body:**

````markdown
---
name: fleet-design
description: Design rules for fleet-review's UI. Use before changing what a review-app page shows (review.css, pages.py markup, static/*.js that draws), mocking up a page, or reviewing a UI change.
---

# fleet-review design rules

The **canonical set** lives in two places: the inventory page (`fleet-review demo`, then `/styleguide`) and the tokens
in `review/src/fleet_review/static/review.css`. Read values there; this skill holds the rules. The why, the colour and
glyph tables and the migration order are in `docs/superpowers/specs/2026-12-07-design-system-design.md` and ADR 0091.

## Rules

1. **One primary.** At most one enabled `.btn.p` per screen; it follows the state.
2. **Act, then confirm.** The click does the thing; a toast confirms it, with **Undo** when it can be undone. Explain
   before the click only when the action is hard to undo. Delete any line that says what a button will do ("Save
   keeps it"). Long explanations go in the closed "How this page works" fold.
3. **Reason beside every disabled control**, visible and linked with `aria-describedby`: one short line that states
   the blocker ("Start must be before end."), shown only while the control is disabled.
4. **Nothing pre-selected.** A decision starts empty; only a view filter shows its current value, and a saved answer
   (from the server) shows as pressed with `data-saved`.
5. **Work first** on narrow screens (ADR 0084): the header, then the work, then the rail.
6. **AA contrast**: text 4.5:1, control edges 3:1 (`--field-edge`), in both themes and on the stage.
7. **One meaning, said once**: one colour per meaning (the spec's colour table), one of colour, pill or sentence per
   fact, and a tag only when it changes what the user does next.
8. **Calm motion**: durations from `--dur`/`--dur-fast` (zero under `prefers-reduced-motion`), no pulse or flash, and
   every state readable in greyscale.
9. **Only what's needed to act.** Put anything only occasionally useful behind a closed fold or a link, or drop it: internal ids, raw log text, counts nobody acts on.
10. **Canonical only**: every control is a canonical kind at its canonical size. A new kind or a new meaning needs an
   ADR that amends 0091 and an inventory entry first.

## Steps for any page change

1. **Census the page.** Open it in the demo at 1440 and 900, light and dark; list every component, its kind, and each
   rule it breaks. Done when every visible control is named as a canonical kind or a drift id.
2. **Mock up in the canonical set**, with invented data and the real `review.css`. Done when the mockup uses no value
   absent from the inventory page.
3. **Screenshot and critique** both themes and both widths against rules 1-10, one line per rule. Done when every rule
   has a pass or a fix.
4. **Get the maintainer's approval** of the mockup (a private artifact). Done when the maintainer has said yes.
5. **Build**, then delete the page's entries from `styleguide.DRIFT` and run `node review/tools/design-check.mjs`.
   Done when the check passes with the shorter allowlist.
````

## The size and consistency test

A new browser check, **`review/tools/design-check.mjs`**, in the existing tooling: it starts the demo and headless Edge
through `cdp.mjs` (stopping both in `finally`), and joins `scripts/check.sh`'s `review_js` loop and CI like
`names-check`. It is the rendered-page companion of the `--field-edge` pin in `review/tests/test_frame.py`, which
checks tokens in the stylesheet; this one checks what the pages draw.

It visits every route the census reached (queue, borders on three scenes, chapter with the line panel open, bible with
the lightbox, pass 2, listen, history, names with a row open, `/styleguide`), at 1440 and 900, light and dark, and
fails when:

1. **Size**: two elements of the same canonical kind differ in height, padding or radius (0.5px tolerance) on any page.
   Kind comes from the element's canonical class; a control with no canonical class fails.
2. **Colour**: an element uses a token outside its meaning's list (the colour table as data: for example an
   `--accent` fill on anything but `.btn.p`, `--accent` text outside links, focus and the brand, or `--stale` outside
   `stale` pills and notes).
3. **One primary**: more than one visible, enabled `.btn.p`.
4. **Disabled**: a disabled control without a visible element named by its `aria-describedby`.
5. **Pre-selected**: a decision group (`[data-decision]`) with a pressed or checked option on load that lacks `data-saved` (a saved answer from the server is not a
   pre-selection).
6. **Motion**: under emulated `prefers-reduced-motion: reduce`, any non-zero transition or animation duration, or any
   infinite animation at all.
7. **Contrast**: text below 4.5:1 or a control edge below 3:1 against its real backdrop (the census's method).

**Allowlist:** an element matching an open `styleguide.DRIFT` entry is reported as `DRIFT Dn`, not a failure. A drift
entry that no longer matches anything fails as stale, so the list cannot outlive the drift.

Each rule is proven red first: `scripts/mutate.py` (or a hand mutation) sets one button to 36px, puts an accent fill
on a segment, enables a second `.p`, drops a reason, and pre-presses a segment; the check must fail on each.

## Migration order

0. **Foundation** (one PR): the inventory page, `design-check.mjs` with every D-case in the allowlist, the skill, the
   `--step--2` token, the `--neighbour` → `--event` rename and `--low` removal. No page changes look.
1. **AA failures first**, globally: stage button edge, segment dividers, error toast, "moved", image-button edges
   (rule 6 is not a style choice) **(approved 2026-12-07)**.
2. **Queue** (the maintainer's choice).
3. **Story bible** (the maintainer's choice), with the bible audit's P1-P11.
4. **The rest**: borders, listen, pass 2, chapter, names, history **(order approved 2026-12-07)**.

Each page is its own PR through the skill's five steps, and each shrinks `styleguide.DRIFT`.

**Concept directions** for the queue and the bible are being explored separately. The canonical set constrains them:
a concept may arrange canonical components and choose what each page says, but a new component kind, size or colour
meaning needs an amendment to ADR 0091 first.

## Non-goals

- **No new visual identity.** ADR 0047's look stays: paper and ink, Fraunces and Public Sans, 1px rules, 8px radius,
  the burnt-orange accent, the Night film stage.
- **No page redesigns in this spec.** It fixes the parts and the rules; the pages are redesigned one by one afterwards.
- No component library, build step or network dependency (ADR 0046/0047 stay).
- No change to what a page saves or how; only how it looks and says it. (Undo needs each page's server action to be
  reversible; that is wired per page.)

## Verification

- **Python, red without the change:** `/styleguide` returns 404 under `serve` and 200 under the demo app; the
  inventory page lists every canonical kind; `--step--2` and `--event` exist and `--low` and `--neighbour` do not; the
  `--on-conflict` toast text reaches 4.5:1 in both themes (extends the `test_frame.py` contrast pins).
- **Browser:** `design-check.mjs` passes on main with the full allowlist, and each of its seven rules is shown red by a
  mutation. Existing checks (`browser-check`, `bible-check`, `names-check`, `listen-check`) still pass.
- **Skill:** a fresh agent given only "make the queue's Next button clearer" loads `fleet-design` from its description
  and starts with step 1 (census).
- `scripts/check.sh` in full. `capture.mjs` screenshots of `/styleguide` in both themes for the PR.

## Risks

- **The check is noisy at first.** With 24 drift cases the allowlist is long. Mitigated by the stale-entry rule and
  one PR per page.
- **Forced states add a selector per state.** `:is(:hover, [data-force~=hover])` doubles each state selector; a rule
  written with plain `:hover` would show nothing on the inventory. The check flags a canonical class whose forced state
  renders like rest.
- **`light-dark()` changes how tokens are read.** `test_frame.py` parses hex values per theme block; it must parse the
  pairs instead. If that is judged too much, the fallback (system theme only) loses only the side-by-side view.
- **40px everywhere makes dense pages taller** (the chapter's eight Mark choices rows, the listen grid): about 4px per
  control, under 100px on the longest page.
- **Undo needs reversible actions.** Some saves (pass 2 verdicts, a bible confirm) write files; their Undo needs a
  server action. Until a page has one, that page's toast says what happened without Undo, and rule 2's "explain first
  if hard to undo" applies.
- **Accent as "act here" leaves dark mode with one orange on and off the stage.** Accepted in the census: the stage is
  bounded and its controls never use the accent fill.
