# 0116. A scene whose cast has open on-screen answers is flagged and not exported

**Status:** Accepted (maintainer, 2026-12-18)
**Date:** 2026-12-18
**Amends:** [0112](0112-claude-suggests-who-is-in-a-movie-scene.md) (an unanswered suggestion is no longer silent),
[0113](0113-the-export-writes-a-folder-the-mod-can-read.md) (the export refuses such a scene)

## Context
ADR 0112 has Claude suggest who is silently on screen in a movie scene; the reviewer answers each (person, scene) on the
cast page and Confirm writes the accepted ones into `bible.json` as `via: "seen"`, which pass 2 reads. `current_seen`
drops an answer whose recorded shots differ from the scene's suggestion now, so the scene is unanswered again, and
nothing said so. Pass 2 ran on chapter 1 with 7 of 20 suggestions unanswered or stale; in one scene it described the
protagonist by his looks because it was never told he was there. A person who speaks in a scene already has a
`via: "spoken"` appearance there, so "is this person in this scene" looks answered while the silent suggestion is open.

## Decision
1. **Open, per (person id, scene).** A suggestion is open when it is unanswered (no valid answer; a stale one counts as
   none), or answered while `bible.json` does not hold what Confirm would write for that answer (accepted but not
   confirmed, a confirmed bible from another draft, or a rejection made after an accept was confirmed). Rejected and
   accepted-and-confirmed are closed. A spoken appearance never closes it, with one exception: a suggestion whose
   every shot the person speaks in has nothing left to answer (spoken wins, ADR 0097; the cast page lists no row for
   it), so it is not open (found 2026-12-18: such an item could never be closed).
2. **One pure rule in the review app.** `bible.open_seen(entities, answers, confirmed)` returns `{scene: [(id, reason, name)]}`, the name being the card's
   speaker (a character name; the id for a card with none), never its label or description;
   `bible.open_by_scene` and `bible.open_in` read the files and the answers (the worker cannot see `corrections.db`).
3. **Shown where blockers already show.** The queue (one Check item per scene), the scene's pass 2 page (names link to
   `/chapter/{ch}/bible#{id}`) and the chapter pipeline's review step (a note naming the scenes). Two reason lines, each
   saying what to do: "Answer who is on screen in {scene}: {names}." for unanswered or stale, and "Answered in {scene},
   now press Confirm bible: {names}." for not confirmed. Speaker names and scene ids only, never derived text.
4. **The export refuses the scene** through the existing refusal path: `_scene_card_for` returns the reason, so no card is
   written, the pipeline's review step stays open, and the export prints the reason with `/chapter/{ch}/bible#{id}`.
5. **Fails closed.** A draft or `bible.json` that does not parse holds every scene of the chapter, with the reason "{scene}
   is held because the story bible cannot be read: {file} does not parse" (file name and error class, no text).
6. **Only the chapter's own scenes** are asked about; a suggestion for a scene outside its order is dropped.

## Consequences
- Pass 2 can still run on a scene with open answers; the flag tells the reviewer to answer and run it again.
- A later `--seen` run that grows a scene's shots re-asks that scene, and now says so.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Block the export until answered and confirmed | A warning only | A scene cannot ship until every suggestion is answered and Confirm is pressed again | The reviewer wants to ship a scene knowing a suggestion is open |
| A stale answer is asked again | Keep the old answer for the new shots | The reviewer re-answers when shots grew, though the person was likely the same | Re-asks outnumber real changes |
| Computed in the review app | The worker warns from `bible.seen.json` | Pass 2 itself is not warned at run time | A run should refuse such a scene |
| An unreadable bible file holds the scenes | Export them as if nothing were open | A damaged file stops the export until it is fixed | Never: a hidden gate is worse |
| Open per (id, scene) | Per scene, or "has an appearance" | None; the spoken appearance trap is closed | Never |
