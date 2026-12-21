# 0136. The scene editor serves in-engine scenes too

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0100](0100-scene-editor-and-hand-made-pass2.md): "movie scenes only" becomes movie and in-engine scenes

## Context
ADR 0100 gave the scene editor to movie scenes only, because the local model failed those far more often. ADR 0134's
reference set holds six scenes the maintainer approves by hand: three movies and three in-engine ("evt") scenes. An
in-engine scene had no way to become a hand-made `pass2.json`: `/scene/<id>/edit` answered 404 for it, so its
approval could not be recorded. The mistake was a rule written for one scene kind while a later feature needed both.

## Decision
- The editor's one predicate, `has_editor(kind)`, is true for every kind pass 2 writes (`movie`, `evt`) and false for
  anything else. The page, the API, the listening room's link and the queue's pass 2 items all use it.
- An in-engine draft is checked on Save and Use by the same `validate_answer` pass 2 runs, with the draft's kind: the
  in-engine entry types (orientation, box, silent, choice; importance is proposed on box and silent), the
  orientation's two-sentence setup limit, caps, names, script runs and scaffolding. A movie cue's full-sentence rule
  stays movie-only, as in pass 2. The browser's copy (`editor-plan.js`) already mirrored this by kind.
- Use writes the same file for both kinds: `producer: "hand"`, the replaced file kept, `inputs_sha256`, Undo and Stop
  using unchanged.
- An in-engine silent entry has no time of its own (only a room and an offset), so its "Play span" plays the scene.
- A guard test: every kind in the rules' kind table must have an editor, and Use must write a hand-made `pass2.json`
  for a movie and for an in-engine scene.

## Consequences
- The queue links a failed or stale in-engine pass 2 to the editor, as it does for a movie.
- A hand-made in-engine scene is skipped by `fleet-pass2 run` like a hand-made movie.
- No new control or layout: the page is the same; only the scene line's label changes ("In-engine scene").

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One predicate over the kind table | A second, evt-only editor; a per-feature flag | A new scene kind gets an editor by default, even if its entries need new controls | A kind is added (its entry types must be checked against the page) |
| Pass 2's own rules, by kind | Looser checks for hand-made in-engine text | A hand edit is as strict as the model (no way to override a name or script-run problem) | The maintainer needs to override a rule |
| Play span plays the whole scene for an in-engine silent entry | Computing a span from room and offset | A longer clip to scrub for a quiet moment | In-engine entries gain an absolute time |
| In-engine queue items link to the editor | Leave them linking to the pass 2 page | A second way to change a written in-engine scene (pass 2 page corrections, the editor) | Maintainers mix the two on one scene |

## Alternatives considered
- **Approve through the pass 2 page's corrections:** they record text edits and verdicts, not a hand-made file, so the
  reference set's freeze (ADR 0134) would not see an approval.
- **Leave in-engine scenes out of the reference set:** the set exists to judge both kinds.
