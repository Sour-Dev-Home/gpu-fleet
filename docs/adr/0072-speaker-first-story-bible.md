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

## Amendment (2026-12-05, Proposed): the answers file and the copy rule
The second ch1 run showed two gaps. A speaker's model answer (picks, label, full) was lost once the document was
built, so a wrong pick could not be traced to its answer. And a speaker's description could echo another
speaker's card: the fixed check at 0.8 word similarity missed a real case (0.67 against the copied card, 0.25
against the person picked).
- **`bible.answers.json`**, beside `bible.draft.json`: for each entity id, the speaker id, the outcome (`accepted` or
  `skipped`), the final model answer as the model gave it (`null` when no answer came: too long, a retryable
  failure) and one list of problem codes per attempt. It holds game-derived text (labels, descriptions), so it stays
  on the maintainer's machine like the draft.
- **Copy rule (code `copied`, prompt `bible-sf3`):** a description is copied when its word-level `SequenceMatcher`
  similarity to another entity's `full` is at least 0.5 **and** greater than its best similarity to the pass 1
  `appearance` of the people it picked (its picked refs in this answer). With no picked refs it falls back to at
  least 0.8. The repair note names the other entity's id only, never its text.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Copy = at least 0.5 to another card and closer to it than to the picked person | A fixed 0.8 threshold | Two honest descriptions that share a template ("a tall man in grey armour" / "a short man in grey robes", 0.67) can be flagged; 4 attempts then a skipped speaker the page fills in by hand | Reviews show honest descriptions skipped as copies |
| Compare with the pass 1 text of the picked people | Compare with the other card only | A wrong pick makes the comparison wrong too; the check only says "this is not what you saw" | Picks are checked some other way (the camera data of ADR 0076) |
| Answers file beside the draft, written on every run that produces a draft | Keep answers in the draft document | Another file to keep with the draft (and to keep out of git) | The review page needs the answers |
| Fall back to 0.8 with no picks | No copy check for a speaker seen nowhere | A near-copy by an unseen speaker is still judged by a high bar only | Unseen speakers' cards turn out copied |

## Amendment (2026-12-05, Proposed): a person already described is marked and cannot be picked again
The first sf3 run on ch1 (qwen3:14b, 110 s) skipped 4 of 9 speakers. The copy rule could not help: the gossip
**picked** the protagonist's person in her shot, so her copied description matched the person she picked, and the
companion described after her was then flagged as the copy. The event hints reached the model (Russell likely in
shots 1-3, possible in 4) but name speakers by id, and the model cannot tell which person in the frame an id is.
And twice the model picked several people in one shot, four attempts in a row.
- **`described_as`:** in a later speaker's payload, a person (scene, shot, pass 1 person) an accepted speaker picked
  carries that speaker's label. Prompt `bible-sf4` (sf3 plus two rules): never pick a person with `described_as`;
  exactly one pick per candidate.
- **`pick-taken`:** picking such a person is a problem; the repair note names the other entity's id, never its text.
  The `pick-twice` note now states the rule (one person per candidate, or null).

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Mark and refuse the exact person an earlier speaker picked | Describe the most-lines speaker first, so the right owner keeps a look | A wrong earlier pick now blocks the right later one: the person stays taken (the reviewer fixes both) | Reviews find a right pick refused as taken |
| One person per (scene, shot, pass 1 index) | Compare descriptions only | Pass 1 can list one person twice or two as one; the mark follows pass 1's list | Pass 1's people lists are found unstable |

**Follow-up after the sf4 run (134 s, again 5 of 9):** the exact mark fired only in shots the protagonist spoke in,
and he is in most shots; and 2 of the 4 skips were answers listing one entry per person (`[c1:1, null]`, or null for
each). So: entries naming at most one person per candidate now count as one pick (two different people are still
`pick-twice`), and a person elsewhere whose pass 1 words are at least 0.7 similar to a described person's is marked
`described_as` too, as a hint the model may override (no refusal). Measured on ch1's 191 pass 1 people against the
protagonist's look: at 0.7 the mark finds 11 of his 61 sightings and marks 4 others; at 0.5, 29 and 61. Words alone
cannot recognise a person across shots, which is why [0074](0074-bible-picks-the-speaker-from-the-frames.md) (the
frames) was accepted the same day.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Collapse a candidate's entries to its one named person | Refuse any repeated candidate | An answer listing a person and nulls is read as that person, not questioned | Never: two named people are still refused |
| Look-alike mark at 0.7, a hint only | 0.5, or refusing look-alikes | Most of the protagonist's sightings stay unmarked | 0074's frames replace the words |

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
