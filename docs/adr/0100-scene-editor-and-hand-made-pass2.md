# 0100. A scene editor makes movie scenes by hand, and pass 2 never overwrites a hand-made scene

**Status:** Accepted (maintainer, 2026-12-09)
**Amended by** [0136](0136-the-scene-editor-serves-in-engine-scenes-too.md) (2026-12-21): the editor serves in-engine
scenes too; "movie scenes only" below no longer holds.
**Amends:** [0054](0054-listening-room.md) (hand drafts move from the listening room to the editor),
[0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) and
[0096](0096-pass2-tells-the-model-its-caps-and-length-is-soft.md) (pass 2 keeps a failed answer and skips hand-made
scenes)

## Context

The local 8B model fails movie scenes (card, silent entries, recap) far more often than evt scenes. On ch1, after three
rounds of repair fixes, 7 of 8 scenes are written and s006 still fails; the 2026-12-09 failure analysis traced the
failures to the inputs (shot text is 81-83% of movie prompts, incomplete names data and stand-ins, dialogue the model
copies). A failed scene keeps no answer, so the maintainer cannot review or finish it: the scene is stuck until the
model passes. A paid frontier model is ruled out (cost and the $0 goal).

## Decision

1. Pass 2 keeps the last answer of a failed scene as `pass2.failed.json` beside the scene (local, never committed or
   logged), and skips any scene whose `pass2.json` has `producer: "hand"` (status `hand`; no call, no write).
2. A new page, the scene editor (`/scene/{id}/edit`), makes a hand draft of any movie scene from the model's answer
   (written or failed) or blank, checks every entry as you type with pass 2's rules, puts broken entries first, plays
   each entry's span with its shots and lines beside it, and shows the bible stand-in for a name that may not be used
   yet (or links to the character on the bible page).
3. "Use as the scene's pass 2" writes a draft with no hard problem as the scene's `pass2.json` (`producer: "hand"`,
   no model fields), keeping the replaced file; Undo and "Stop using" reverse it.
4. The editor owns hand drafts; the listening room plays them and links to the editor.

Spec: [2026-12-09-scene-editor-design.md](../superpowers/specs/2026-12-09-scene-editor-design.md).

## Consequences

- The review backup (ADR 0060) picks hand drafts and hand-made files: its allow-list grows by `pass2-draft.json`, `pass2.hand.json` and a `pass2.json` whose `producer` is `"hand"`. Model-made `pass2.json`, `pass2.before-hand.json` and `pass2.failed.json` stay out, because a re-run makes them again.
- The queue's pass 2 card on a movie scene links to the editor ("Edit by hand"), and a movie scene with no `pass2.json`
  and a current failed answer gets its own item, "Pass 2 could not write this scene.", linking to the editor.
- A hand-made scene can go stale with no signal: pass 2 returns `hand` before it computes the scene's key, so a later
  change to the scene's borders, lines or names reaches neither the hand-made file nor the queue. Use checks only that
  the draft's entry ids are today's; the draft's anchors, rooms and checks are kept. Follow-up (#202): a queue item
  when a hand-made file's ids or skeleton no longer match today's. Amended by
  [0102](0102-flag-a-stale-hand-made-pass2.md): the queue now flags it.
- Use refuses without the script table when the draft carries no checks of its own (the room's and the bible's
  rule), so a hand-made file never stores a script-run check that passed on an empty script.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Start from the model's draft, with per-entry Clear | A blank skeleton only | Model wording may anchor the maintainer's | Hand-made entries read like the model's mistakes |
| A hand-made scene is never overwritten | A model re-run may replace it | A better model later does not improve hand-made scenes on its own | A new model passes movie scenes reliably: offer a re-run per scene |
| A hand-made scene is not re-checked when its inputs change | Re-check it on every run; refuse to keep it | A change to borders, lines or names after Use goes unnoticed until the maintainer edits again or stops using it | Inputs change after scenes are made by hand: add the staleness queue item (follow-up #202) |
| The queue links pass 2 items on movie scenes to the editor | The pass 2 page only | One more way into the editor from the queue | Maintainers miss which page fixes what |
| Any movie scene, failed or written | Failed scenes only; every scene kind | Two ways to change a written movie scene (pass 2 page corrections, the editor) | Maintainers mix the two on one scene |
| A new page | The listening room; the pass 2 page | A second page with a player and the scene's texts | The two pages drift apart in how they play or show texts |
| The editor owns drafts | Both pages edit one file; separate files | The listening room loses its draft editing | Drafts are needed while listening |
| Keep the failed answer on disk | Throw it away (today) | Derived text in one more file on the maintainer's machine | Never committed; revisit if data rules change |
| The stand-in is shown, not inserted | An insert button | A few seconds of typing per name | Names dominate the hand fixes |
