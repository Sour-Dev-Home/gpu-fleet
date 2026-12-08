# 0093: The listening room becomes a script, pass 2 shows one text at a time, and four pages move to the design system

**Status:** Accepted (2026-12-07)
**Date:** 2026-12-07

**Amends:** [0046](0046-local-review-app-and-corrections-log.md) (a revert can now be undone, by a copy row),
[0051](0051-chapter-view-and-script-table-contract.md) (the chapter view drops the acceptance row and folds the
alignment plot; its scene panel lists each line's script text, so the chapter payload carries it: the maintainer's
yes, 2026-12-07), [0054](0054-listening-room.md) (the room's layout and the speech-rate save),
[0083](0083-one-page-frame-review-where-heard.md) (texts are marked reviewed only after every text is heard; the pass
2 page's save becomes one Save review), [0088](0088-names-page-guided-card.md) (the card's answers are pressed
segments, not primaries); and, once accepted, the chapter-view part of
[0090](0090-leftover-clips-cover-the-whole-chapter.md) (a leftover on the strip opens the panel's decision block).
**Builds on:** [0084](0084-narrow-screens-work-first.md), [0089](0089-form-control-edges-meet-3-to-1.md),
[0091](0091-fleet-review-design-system-inventory-and-rules.md) (design system),
[0092](0092-queue-one-card-in-dependency-order-and-bible-one-character.md) (Undo toast, return to the queue, the
leftover card). Spec: [2026-12-07-pages-redesign-design.md](../superpowers/specs/2026-12-07-pages-redesign-design.md).

## Context
ADR 0091 fixed the parts and the rules; its migration order leaves borders, listen, pass 2, chapter, names and history
for last. Two of them need a new layout, not only new parts. The listening room puts its texts under a tall stage in
a grid with eight save-like buttons, and lets texts be marked reviewed before anything was heard. The pass 2 page shows
every text at once with importance radios pre-checked with the model's proposal, and splits a review into three saves.
The maintainer chose a direction for each from three concept boards, approved the before/after boards for borders,
names and history as drawn, and approved the chapter re-mock with one change (relayed by the coordinator,
2026-12-07).

## Decision
1. **Listening room: "The script".** The texts in time order beside a sticky player, each with ✓ heard and an editor
   that opens in place; Voice, Rate and Pacing in one bar above the work. The text saves become one **Save edits**.
   The primary is **Play from start** until every text has been heard in place, then **Mark texts reviewed**.
2. **Pass 2: "One text at a time".** A list beside one large text; a verdict moves to the next text without one;
   keys 1/2/3, E/D, J/K. One **Save review** replaces Save texts, Confirm importance and Save verdicts. In the queue a pass 2 scene is one card whose reason lists every open part (maintainer, 2026-12-07), so the open and done counts count scenes.
3. **Borders, names, history** follow their boards' change lists; **the chapter page** gets two columns with a
   sticky detail panel, no rail, the acceptance row dropped and the alignment plot folded; a selected leftover shows
   the queue's gap-card decision block.
4. **Three new server actions,** each proposed in the spec: a `review` action on `POST /api/scene/{scene}/pass2v2`
   that validates all three parts and writes their rows in **one SQLite transaction** (`Store.add_many`);
   `POST /api/correction/{id}/undo`, which undoes a revert by copying the reverted row (append-only, no new kind). Its stale check is per scene+target, not per entity: on bible
   `place` clicks, reverting entity B makes A's Undo answer 409 (`changed since: reload`), the safe direction;
   `POST /api/speech-rate/undo`, which restores the earlier speech-rate file.
5. **Importance is answered, never inherited** (proposed): the model's proposal is a fact beside the segment, and a
   review needs an answer on every box and quiet-moment text.
6. Every undoable save shows ADR 0091's toast with **Undo**; one page per PR, in ADR 0091's order.

Amends ADR 0091 (rule 10): two new kinds for the chapter page — the row button (a whole list row as one 44px target)
and the strip block (a chart mark judged on colour and edge, not size), each with a /styleguide sample.

## Consequences
- A review takes more clicks: every importance is pressed by hand, and the listening room asks for one full play
  before it can mark. The agreement measure (ADR 0067) stops counting unexamined defaults as confirmations.
- The pass 2 review is all or nothing; the three single actions stay for the room and for scripts.
- The queue's open count drops by the number of extra pass 2 reasons per scene; a reason sentence can be long when a
  scene has several open parts.
- History gains a copy row for each undone revert; the log stays append-only and `Store.effective` is unchanged.
- The chapter page loses its To do rail and the acceptance picture; a flagged scene says the same in words.
- `design-check.mjs` rule 5 reads `data-saved` as defined in the spec: only a value from the corrections log or a hand
  draft, never one from `pass2.json`.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Listen A, "The script": texts in time order beside a sticky player | Listen B, "The desk": a wide stage (frame and a timeline of lanes) on top, then one picked text in an inspector with the draft and pass 2 side by side, Previous and Next text, and the texts listed at the side | Comparing the draft and pass 2 side by side; the Hearing segment shows one at a time, and the large timeline | The draft and pass 2 are compared more often than they are heard |
| Listen A | Listen C, "Listen, flag, fix": three numbered steps (set a voice, listen through and flag texts with X, fix what was flagged) | Listening uninterrupted, with fixes held for a later step | Edits made mid-listen turn out to break the flow of hearing the scene |
| Pass 2 B, "One text at a time": a list and one large text | Pass 2 A, "Review thread": one card per text in a long column, frames on the left, a side list of texts still without a verdict and a sticky progress line | Scanning every text at once and comparing neighbours | Scenes with many short texts make stepping one at a time slower than scrolling |
| Pass 2 B | Pass 2 C, "Sheet": one row per text (place, a frame, the brief, importance, verdict), the rest opening under the row, a Show filter, and "Agree with every proposal" with Undo | Density, a whole scene on one screen, and a one-press way to accept the model's importances | A bulk pass (for example importance only on reference scenes) becomes a common task |
| One atomic Save review (`review` action, one transaction) | Three requests behind one button | A new action and a store method | Never, unless the three parts get separate owners |
| Undo a revert by a copy row | Allow a revert of a revert in `Store.revert` | A longer History; the copy's link to its revert is only its reason | History grows hard to read, or revert chains are needed elsewhere |
| Two new kinds, the row button and the strip block (amends ADR 0091 rule 10) | Drift entries for the chapter's rows and strip blocks | Two more kinds in the canonical set to keep in /styleguide and design-check | A third page needs a whole-row target or a chart mark that neither kind fits |
| One pass 2 card per scene | one card per reason (today) | a reason per card, easy to skip one part | the counts disagree: open counted reasons, done counted scenes |
| Heard per tab, in `sessionStorage` | Heard stored on the server | A heard state that survives a new tab or another machine | More than one person reviews the same scene |
| Script text in the chapter payload, for the scene panel's line rows (maintainer, 2026-12-07) | Text per click only (ADR 0051) | 0051's text-free payload: it now holds derived text, still served only by the local app | The chapter page is served beyond the maintainer's machine |

## Alternatives considered
- **Keep each page's layout and only swap parts** (ADR 0091's migration alone): the listening room's buried texts and
  the pass 2 page's three saves would stay; the maintainer chose new layouts for those two.
- **A "reviewed" flag in a new store table** for heard and reviewed: a second source of truth beside the corrections
  log, rejected for the same reasons as ADR 0083's "new reviewed endpoint".

## Build rulings: the listening room (2026-12-07)
Made while building, for the maintainer to accept with this ADR:
- "Every text heard" counts the texts the mod says in place at the current switches (a summary, describe or gap
  event, or a detail box's cue as its box opens); F at the box and A's hold count, Speak and Play from here never do.
  A text never said at these switches (a detail quiet moment at verbosity essential) is not counted.
- Speak and Play from here never mark a text heard by the click; playback that Play from here starts marks what the
  mod then says in place, as Keep listening does.
- Heard counts only while hearing Pass 2 (the texts Mark texts reviewed marks); the room starts on Pass 2.
- Pass 2's unsaved importance answers go with Mark texts reviewed; text edits and draft edits block it.
- Save edits with a pass 2 importance missing is disabled with the same reason; a half-saved Save edits shows an
  error toast that keeps the draft's Undo.
- On a scene with a pass 2 draft, Save edits on pass 2 also marks the texts reviewed: it writes the same pass 2
  correction the pill reads, as saving pass 2 always has.
- On a movie, Wait at boxes is shown disabled with "Movies have no text boxes".
- A script text row is the design check's existing `row-button` kind (`.rowbtn`, 44px min), shared with pass 2 and
  chapter.
- The room reuses pass 2's pieces: the editor's counter is `Pass2Plan.counter`; U clicks the live toast's Undo,
  page-local as on pass 2.
- An Undo that would put answers back is dismissed by the next edit, so it never drops later work; a save that worked
  but whose reload failed shows the normal save toast.
