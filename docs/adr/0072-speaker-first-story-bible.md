# 0072. The story bible takes its cast from the script and its shots from line timing; the model only describes

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04
**Supersedes:** the bible step of [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) (a rolling,
model-proposed bible: the model sorts every person sighting into entities). The `bible-v1` document shape, the
maintainer's review and confirmation, and "names attach only through speakers" stay.

## Context
On ch1 (5 scenes, 63 shots, 191 person sightings) the rolling bible failed with both candidate models across three
fixes (spec `docs/superpowers/specs/2026-12-04-speaker-first-bible-design.md`, section 1): empty answers for crowded
scenes, then lumping everyone together, then, in parts of 15 sightings, one entity per sighting (14B) or one entity
across every scene (8B). Pass 1's descriptions drift between shots, so identity cannot be read from them. The script
already says who speaks each line, and `lines.json` says when each line starts in the footage.

## Decision
- **Cast by code:** one character entity per speaker with a timed line in the chapter's confirmed scenes.
- **Candidate shots by code:** the shots holding each of the speaker's line starts, at most 12, spread over scenes.
- **The model describes, one call per speaker (prompt `bible-sf1`):** it picks which person in each candidate shot is
  the speaker (or none), then writes a label and a one-sentence appearance from those picks. All existing guards
  apply (no names, caps, script runs, unique labels); a speaker that stays invalid after 4 attempts is skipped, not
  the chapter.
- **Fixed by code:** the protagonist's label; a role's label from its box text (once the names page marks roles).
- **Out of the bible:** people who never speak, and places; pass 2 describes them from pass 1 per shot.
- **Review:** the page adds and removes shots per speaker; merge remains for one person under two script names.

## Consequences
- The cast is complete by construction for speaking characters (Russell can no longer be missed) and identity errors
  move from the model to the camera (a listener shot), which the maintainer fixes by removing a shot.
- Calls are small (≤12 shots of a few people each): ch1 needs at most 13.
- Silent characters get no consistent label across scenes.
- `merge_answer`, `chunks` and the rolling loop are removed after the new step passes; prompt files stay as history.

## Amendment (maintainer, 2026-12-04): who is already described
The first ch1 run gave Gallica, the protagonist's constant companion, the protagonist's own shots with both models.
The calls now run with the protagonist first, then the speakers with the fewest candidate shots, so companions go
last. Each call is told the speakers already described and seen ("others") and rules them out (prompt `bible-sf2`;
spec section 2). Ids and the document keep cast order. A candidate left out of an answer counts as not seen there.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Fixed call order (protagonist, then fewest candidates) with earlier descriptions passed as "others" | Independent calls in cast order | A wrong early description is carried into every later call, which may then rule out the right person | A reviewed chapter shows a speaker wrongly ruled out because of an earlier speaker's description |
| A left-out candidate counts as null | Repair until every candidate is answered | The model can skip shots silently; the page shows them greyed with "add" | Reviews keep adding shots the model skipped |

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Cast from the script's speakers | The model proposes the cast from sightings (0067) | Silent characters are not in the bible | Pass 2's output on a captured chapter needs a consistent label for a silent recurring character |
| Candidate shots from line timing, the model picks the person | The model sorts all sightings into people (lumped or split on ch1) | Shots where the speaker is visible but silent are not candidates (the page's add-shot covers it) | Picked sets miss a character's distinctive look on review |
| Places left to pass 2's per-shot `setting` | Place entities (the old bible split one room into four) | No place id across scenes | A place recurs across chapters and pass 2 describes it inconsistently |
| One call per speaker | Rolling calls per scene or part | More calls (cheap ones) | A chapter has hundreds of speakers |

## Alternatives considered
- **A bigger model** (30B-class, off the PC): the failure was missing signal, not capacity; two models failed in
  opposite directions.
- **Image identity (face embeddings across frames):** the right tool for silent characters, but a new model and
  pipeline; out of scope until the revisit row fires.
