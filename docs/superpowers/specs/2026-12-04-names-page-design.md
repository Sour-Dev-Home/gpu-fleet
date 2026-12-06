# The names page: when the player learns each name, decided once for the whole game

**Status:** approved by the maintainer, 2026-12-05 (the mockup and the decisions in section 12: "yes to all").
**ADR:** [0070](../../adr/0070-names-page-game-wide-reveals.md) (Accepted), superseding the "per-chapter,
hand-written" part of 0055 item 6. **Builds on:** ADR 0053 (maintainer-confirmed names, "a names page"), 0055
(`names.json` shape; the room only reads it), 0067 (pass 2 v2: `refer_as`, the bible's speaker link, the `<HERO_NAME>`
token), 0083 (the page frame). **Mockup** (invented names): https://claude.ai/artifact/FdrSxdj74b5K6nhGhmELUi.
Built after the review-app design pass (ADR 0083), in its frame.

## 1. Why

A name reveal is a fact about a character for the whole game, not about one chapter. Today it is stored per chapter
(`<chapter>/names.json`, `shown_from: {scene, order}`) and was written by hand (ch1 by the Metaphor session). The
names page ADR 0053 and 0055 promised was never built. Three problems follow:

- A reveal can sit 14 hours into the 22 hours of footage, in a chapter that is not captured yet; a per-chapter file
  cannot point there.
- The same reveal would be decided again in every chapter's file, and the copies can drift.
- Finding the reveal means knowing a line's `order` number; no page shows it.

## 2. What the maintainer does

Open `/names`. One row per character in the script, in order of first line. For each: decide **when the player first
knows the name**, from 2-4 candidate moments the page computes, with one click. Edit the pre-reveal box text and the
name's forms if needed. Nothing is decided per chapter.

## 3. The record (game-wide) and the chapter views

- **Game-wide record:** `<data>/names/names.json` (written only by the page, atomically; every change is a
  corrections-log row with undo, like the bible). Per character:
  `{speaker, box, forms, kind: "name" | "role", known_from: {event, order} | null | "unset", decided_by:
  "maintainer" | "migrated"}`.
  `kind: "role"` marks a speaker whose "name" is a description the screen shows from the start ("Resting Soldier",
  "Aged Lord"): no reveal to decide, and **not guarded**, so a label or description may say "the resting soldier".
  Today every table speakerName is guarded (`pass2rules.guarded_names`), which refuses those labels (found in Task
  13h: 29 of ch1's 30 speakers have box = speaker, none could be suggested). Proper names (`kind: "name"`) stay
  guarded until `known_from`. The page proposes `role` when the box equals the speaker from the first line and the
  name contains no capitalised word outside a role vocabulary; the maintainer confirms.
  `known_from` keys on the **script table's** event id and order (`e09_012`, 34), which exist for all 22 hours,
  captured or not. `null` = never revealed in the game; `"unset"` = not decided yet.
- **Chapter views:** `<chapter>/names.json` keeps its current shape (`{chapter, speakers: [{speaker, box, forms,
  shown_from}]}`), so pass 2, the listening room and the bible page read it unchanged. The page regenerates every
  captured chapter's view on each change. Each view lists **every** record character whose name is not yet revealed
  by that chapter, whether or not they talk or are named in it, because pass 2 can name a character it only sees
  (ADR 0085). An undecided or never-revealed character who does not talk there is listed with `shown_from: null`;
  undecided includes every script-table speaker with no record row yet. A silent character revealed in this chapter
  at an event no scene holds is listed with `shown_from: null` too, rather than withholding the view.
  A confirmed role, or a name revealed in an earlier chapter, is listed only where it talks, is named, or was
  migrated, since there is nothing to guard:
  - reveal in a **later** chapter or `null` → `shown_from: null` (label only, all chapter);
  - reveal in **this** chapter → `{scene, order}`, the fleet scene that holds that event (from `borders.confirmed.json`);
  - reveal in an **earlier** chapter → known from the start: `{scene: <the chapter's first scene>, order: 0}`
    (every line's order is ≥ 0; a test pins that every consumer reads this as "named from line 1");
  - `"unset"` → the chapter view is **not written**, so a chapter with an undecided speaker who talks in it keeps
    "names not confirmed" (pass 2 refuses, the room names nobody: today's safe default, ADR 0055 item 3).
- Pass 2 hashes `names.json` into its inputs, so a moved reveal makes the affected chapters' pass 2 output stale, as
  it should.

## 4. Candidates: finding the moment without the footage

All from the script table (it covers the whole game), in game order (chapter, then event id, then order; section 9).

1. **The box shows the name**: the first line spoken by this character whose box shows the name rather than the
   pre-reveal text. Needs the box text per line (section 9, open question 1).
2. **Someone says or shows the name**: the first line, by anyone, whose text contains the name or one of its forms
   (whole word, case-insensitive; the same matcher as the guards).
3. **Their first line**: where the character first speaks (the fallback when the box shows the name from the start).

Each candidate shows chapter, scene and time (when the chapter is captured), the speaker and the line, and two
lines of context before it. When that scene's footage is on D:, a frame at the line's start and a Play button
(the bible page's on-demand clip, preload=none); otherwise the line only, marked "not captured yet". The earliest
candidate is pre-selected but nothing is decided until the maintainer clicks **Known from here** (or **Never in the
game**). Up to 5 candidates per kind, then "more".

## 5. The page

- **List:** search by name or form; filters "undecided", "reveal in chapter N", "decided"; each row shows name,
  box, forms, and the reveal (`ch9 · s012 · 14h03m` or "never" or "undecided"). Undecided rows first.
- **Detail** (expands in place): the candidates (section 4), editable `box` (pre-reveal text: the label source of
  Task 13h) and `forms` (one per line), and the decision buttons. Spoken when the protagonist's name: the
  `<HERO_NAME>` speaker's reveal is the naming moment; its forms are fixed (`<HERO_NAME>`), and the page says so.
- **The bible page** shows, on each script-character card, "name known from: ch9 · s012" linking to the row.
- **The queue** gains one item per captured chapter with an undecided speaker who talks in it: "names undecided:
  N speakers" → `/names?filter=undecided&chapter=ch1`.
- **Out of date** (final review I2): a chapter's `names.json` that differs from the view the log and the borders give
  (a crash after the log row, a hand edit, re-segmentation, a newly captured chapter, a leftover file for a withheld
  view) shows "out of date: Rewrite" in the page's chapter file list, with the Rewrite banner open, and adds a rank-1
  queue item → `/names#names-problem`. A change is validated and every view built before its log row; a write that
  fails after it withdraws every view.

Local only, like every fleet-review page: it shows game text and names; nothing is logged with text.

## 6. Migration

`ch1/names.json` (Metaphor session, 30 speakers) becomes the first game-wide record: each `shown_from {scene, order}`
maps back to `{event, order}` through ch1's borders; `decided_by: "migrated"` marks them for a check (the page lists
migrated rows under "check"). Its 9 progress-dependent speakers come in as `"unset"`. The regenerated
`ch1/names.json` must equal today's for every migrated speaker (a test), so nothing downstream changes until the
maintainer decides something.

## 7. Errors and edge cases

- A speaker in the table with no record yet → a new `"unset"` row (the record grows as the table does).
- A reveal in a captured chapter whose borders don't contain that event (a gap in segmentation) → the chapter view
  is not written and the queue says why.
- Two characters sharing a form → the page warns on both rows (a form must point at one person).
- The record and the table disagree (a speaker renamed by a new export) → the row shows "not in the table" and is
  kept; nothing is deleted automatically.

## 8. Testing

Pytest for: candidate search (box, said-aloud with forms and whole words, first line; game order across chapters);
chapter-view generation (later / this / earlier / never / unset, including the "order 0 means named from line 1"
pin against the room's and pass 2's own readers); migration fidelity (ch1 regenerated equals today's file);
corrections log + undo; the queue item. js-check for the list filter and the detail's pure logic. A screenshot of
`/names` checked by the controller before handover (kept out of git).

## 9. Open questions (answered before the plan)

1. **Does the script table carry the box text per line?** If only `speakerName` (the real name) is there, candidate
   1 needs a new optional field from the exporter (`speakerShown`), asked of the Metaphor session; until then
   candidates 2 and 3 work alone.
2. **Is event-id order the story order** across a chapter (e.g. side events)? For captured chapters the borders give
   the true order and win; for uncaptured ones event-id order is the best guess and the page says "approximate".
3. **Where does a character's "first line" come from for non-speaking reveals** (a name on a sign, a menu)? Out of
   scope unless the table has those rows.

## 10. Other games

The page reads only the script table's contract (`docs/script-table.md`, ADR 0051): event id, order, text, and the
speaker per line. Nothing in it knows the game. Another game needs an **exporter** that writes those two JSONL files;
the workflow (candidates, decide once, chapter views) is the same.

- **What the contract must gain:** `speakerName` (who speaks a line) is read by the room and the bible today but is
  not documented in `docs/script-table.md`; this work documents it, and `speakerShown` if open question 1 adds it,
  both optional so an exporter without them still works (fewer candidates).
- **What stays game-specific, in one place each:** the chapter prefix rule (`eNN_` → `chN`, already listed in the
  contract doc) and the protagonist token (`<HERO_NAME>`, in `scaffolding.json`'s `allowed_tokens` and
  `token_fallbacks`). A game without a player-named hero has no token row.
- **When there is no script to export** (text baked into video, no data files), the table has to be built another
  way first: OCR of the text boxes and speech-to-text for voiced lines, with times. That is a new producer of the same
  table, not a change to this page; out of scope here.

## 11. Out of scope

Per-chapter overrides of a reveal; names for places (the bible's places are never named, ADR 0067); automatic
decisions (the page only proposes); editing the script table; reveals by a sign or a menu (maintainer, 2026-12-05).

## 12. Decisions (maintainer, 2026-12-05: "yes to all")

These override anything above that differs.

1. **Candidates:**
   - Show 2-3 for now: "someone says the name" and "their first line".
   - "The box shows the name" is not built: it needs `speakerShown`, requested from the Metaphor session on
     2026-12-05. The page, the plan and the record read no such field today; a reveal that only the box shows is
     picked by hand from the candidates that exist (said aloud, first line).
   - A chapter that isn't captured yet uses event-id order, and the page labels it "approximate".
2. **The default pick** is the first moment someone says the name. "Their first line" is the default only when nobody
   ever says it.
3. **ch1's 9 progress-dependent speakers** are migrated with their current values, `decided_by: "migrated"`, and
   listed under Check. That way the regenerated ch1 view still equals today's file, and pass 2 keeps accepting ch1.
4. **The header's primary action is Next undecided.** Every decision saves at once, with Undo in the rail; there is no
   batch Save.
5. **Box and forms edits:**
   - On an undecided row, they save with the decision button.
   - On a decided row, a Save button turns accent when they change.
6. **A form shared by two speakers** (a family name) is flagged red until it's marked "shared on purpose". After that,
   it stays guarded until the earlier of the two reveals.
7. **Roles:**
   - The page proposes `kind: "role"` when the box equals the speaker from the speaker's first line and no line says
     it as a name.
   - There is no word list for now.
   - The maintainer confirms each role.
8. **When an uncaptured chapter is captured later:** once its scene borders are confirmed, its candidates are re-ranked,
   and any decision whose moment changed moves back to Check.
9. **Two accent buttons at once:** Next undecided (the page) and Known from here (the open row). This is accepted, as
   with the bible page's per-card Save.
