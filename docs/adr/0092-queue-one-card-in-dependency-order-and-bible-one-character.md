# 0092: The review queue shows one card in dependency order; the story bible shows one character at a time

**Status:** Accepted (2026-12-07)
**Date:** 2026-12-07
**Amends:** 0046, 0069, 0091
**Builds on:** 0083, 0084, 0088, 0090

Amends the queue order of [ADR 0046](0046-local-review-app-and-corrections-log.md) (its spec, section 3: five ranks by
reason class, then story order), the "not run" rank of [ADR 0069](0069-runner-broker-signed-admin-transfers.md)
(rank 6, after every review reason), and the canonical set of
[ADR 0091](0091-fleet-review-design-system-inventory-and-rules.md) (three additions). Builds on
[ADR 0083](0083-one-page-frame-review-where-heard.md) (page frame), [ADR 0084](0084-narrow-screens-work-first.md)
(work first), [ADR 0088](0088-names-page-guided-card.md) (a guided card) and
[ADR 0090](0090-leftover-clips-cover-the-whole-chapter.md) (leftover items). Spec:
[`2026-12-07-queue-and-bible-redesign-design.md`](../superpowers/specs/2026-12-07-queue-and-bible-redesign-design.md).

## Context

The queue (`/`) lists every open item sorted by six urgency ranks (`state.build_queue`). A border fix makes the next
scene "neighbour changed" (rank 2), which jumps ahead of every stale and low-confidence scene, so the next item hops
around the chapter. ADR 0090 adds leftovers, which only exist once the borders around them settle, and ADR 0069's
runs need confirmed borders: the work has a dependency order the ranks ignore. Each row's pill holds a log line.

The story bible page renders all 31 ch1 characters at once with every frame. A measured audit found eleven problems
(P1-P11): toggles that jump 80px, three tile states for one action, 2.26:1 ticked labels, headers that change height,
a 2px button, 1.48:1 edges. Nothing says how far along the review is.

The maintainer chose concept C for both pages on 2026-12-07, from three concepts each.

## Decision

1. **Queue order: stages in dependency order, chapter order inside each stage** (maintainer, 2026-12-07): 1 two saves
   disagree ("needs you"), 2 borders (never checked, neighbour changed, low confidence, stale, all equal), 3 time in
   no scene (ADR 0090), 4 describe / run again (ADR 0069). Proposed: a stage 5, Check, for the card, names, bible and
   pass 2 reviews, and file problems as a note outside the deck. `QueueItem.rank` becomes `stage` and `kind`.
2. **The queue page shows one card** (maintainer): a stage strip, a progress bar per chapter, the card with a plain
   one-sentence reason and a chapter-position bar, one primary that opens the work page, "Skip for now" to the end of
   the card's own stage, an Undo toast after each action, a stage-change line, a calm all-clear state and a closed
   "Why this order?" fold. Proposed: skips kept in the server's memory; saves return to the queue; the "All scenes"
   table moves to the chapter pages and a list view at `/?view=all`.
3. **The bible page shows one character** (maintainer): "Wren · 3 of 31" with ← Previous, Next → and a searchable
   "All characters (31)" list (To mark first, Done folded); fixed-height tiles with Keep | Drop and "Splits off"; a
   grease-pencil circle that draws itself on Keep (instant under reduced motion); at most 8 frames, then "Show N
   more"; "12 of 31 characters done"; Confirm on the last character, disabled with a reason until all are done.
   Every audit problem P1-P11 is fixed.
4. **Proposed: tile answers are stored** as a new correction target `bible.marks` (the whole map per row, against the
   draft's hash). No schema change.
5. **Proposed: ADR 0091 gains three components**: a progress bar, a chapter-position bar and the Keep circle (which
   replaces the frame tile's 2px kept edge). It also gains one stage token, `--fleet-stale` (#b8a0e0, about 7.6:1 on
   the stage), for the "Splits off" pill on a tile: the light theme's `--stale` is 3.2:1 there.

## Consequences

- Finishing a card never makes an earlier finished stage wrong in the same chapter, except a stale re-run, which the
  queue says.
- The queue page shows one decision; reference (all scenes, model agreement) moves one click away.
- The progress counts are derived on each build, so they are always true and sometimes grow (a leftover appears).
- A bible review answers each shown frame, about 8 per character at most; "done" is honest, not inferred.
- Every reason string changes, so the tests asserting today's strings change with them, and ADR 0090's leftover
  items use stage 3 instead of rank 5.
- Two PRs (queue, then bible), each after ADR 0091's foundation and high-fidelity mockups.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Stages in dependency order, chapter order inside | Urgency-rank order (today's six ranks) | A stale scene late in the chapter no longer comes before an unchecked early one; urgency is only "disagree first" | A stage's items turn out to block each other in a way chapter order gets wrong |
| Stages in dependency order, chapter order inside | Pure chapter order (scene by scene, every stage) | A leftover or run is not handled the moment its scene is done; the maintainer passes over the chapter up to four times | Chapters are so long that a second pass costs more than the reordering saves |
| One card at a time (concept C) | Triage inbox (A): grouped list with inline actions | Seeing every item at once and choosing; the list view keeps that one click away | The maintainer often skips more than he does |
| One card at a time (concept C) | Chapter timeline (B): items on the chapter's time axis | The spatial view of where work sits; the position bar keeps a thin version | Work needs comparing neighbours on one screen |
| Skips in server memory | `sessionStorage`; a `corrections.db` row | Skips are lost on a restart | Sessions span restarts often enough to annoy |
| Save returns to the queue card | The scene page jumps straight to the next item (today) | About one click and a second per item | The maintainer finds the card adds nothing between items |
| One character at a time (concept C) | Contact sheet (bible A): every character's frames in one grid | Comparing two characters side by side on one screen; Merge into… and the list stay | Merges turn out to be the common action |
| One character at a time (concept C) | Lightroom flags (bible B): a filmstrip with pick/reject flags | Keyboard-only flagging at speed; Keep \| Drop are buttons and Tab-reachable | A chapter has hundreds of frames per character |
| Tile answers stored (`bible.marks`) | "Done" inferred from saved or picked shots | One more target in the log; Undo needs two reverts for a changed pick | Answers prove to add nothing over the picks |
| Show 8, done when the shown ones are answered | Every frame must be answered | Frames past 8 keep the model's pick unseen | A wrong pick past the eighth frame reaches a confirmed bible |

## Alternatives considered

- **Triage inbox (queue A).** Items grouped by kind with inline actions. Fastest for an expert who knows the order,
  but it keeps the "which one?" question the maintainer wants gone, and inline actions cannot show a player.
- **Chapter timeline (queue B).** Items placed on the chapter's time axis. Good for seeing where work sits; it
  duplicates the chapter page and still asks the maintainer to pick. Its thin form survives as the position bar.
- **Urgency ranks (today).** Clear rules, but the order jumps around the chapter after each border fix, and leftovers
  and runs have no place that respects what they depend on.
- **Pure chapter order.** Every item of d1-s001, then d1-s002. Simple, but a leftover depends on both neighbours'
  borders and a run on a confirmed scene, so items would come before what they depend on.
- **Contact sheet (bible A).** One grid of every character's frames. Strong for "same person?" across characters, weak
  at 31 characters: the scroll and the missing progress are the problems the audit started from.
- **Lightroom flags (bible B).** A filmstrip with flag keys. Fast with a keyboard, but flags are a new control kind,
  and the state lives in keys the maintainer must learn; Keep | Drop is the canonical segmented choice.

## Amendment (2026-12-07, Accepted): the stage line shows the current stage only

Ruling R1 while planning (from the approved Queue C mockup): the card's stage line reads `<Stage> <done> of <total>`
for the current stage only, not a strip of all five stage names with a ✓ on each finished one. "✓" appears in the
stage-change line and on the all-clear page instead.

**Trade-off:** one short line keeps the card calm and fits a narrow screen without wrapping, and the "Why this
order?" fold and the list view at `/?view=all` still show every stage. What it costs: the reviewer no longer sees at a
glance which later stages are waiting or how far the chapter is overall from the stage line; the progress bar carries
the overall count.

## Amendment (2026-12-07, Accepted): rulings from building the bible page

Rulings made while planning and building the bible page that change the spec above. Each line is a consequence.

- **"Suggested: …" sits on its own line above Keep | Drop**, not beside them: on a tile about 200px wide, a whole 40px
  segment at canonical padding does not fit next to the suggestion. Each tile is one line taller; nothing is cut off.
- **A character with no frames is done when its label and full are non-empty.** There is no per-entity "saved on this
  draft" record to check, so the texts stand in for it; an unsaved edit still keeps it "to mark" on the page.
- **Keep and Drop show no toast and no Undo.** The circle and the pressed segment are the feedback, and pressing the
  other segment changes the answer. "Keep the rest", Save, Split and Merge keep their toasts.
- **The Undo of "Keep the rest" is withdrawn at the reviewer's next click** anywhere but the toast, so it only ever
  reverts the newest marks row and never a later answer's row underneath it.
- **A dropped placed shot stays listed through its Drop mark** (every answer writes a mark, and the card lists every
  marked frame); **a split moves that scene's marks off the old character**, so its frames do not reappear there.
- **One `mark` action writes the bible row and the marks row together**, under one lock, instead of two posts; an
  answer that changes no pick writes only the marks row and needs no script table, and one that repeats the stored
  answers writes nothing.
