# 0073. Bible changes are scored against the maintainer's confirmed bible

**Status:** Accepted (the maintainer, 2026-12-05). ch1's gold is the sf6 run's confirmed `bible.json` with its own draft, kept apart from the chapter's working draft.
**Date:** 2026-12-04
**Builds on:** [0072](0072-speaker-first-story-bible.md). First of the bible-accuracy set (0073-0079); the order is in
the spec `docs/superpowers/specs/2026-12-04-speaker-first-bible-design.md`, section 9.

## Context
Three ch1 runs of the speaker-first bible each fixed one speaker and broke another (`bible-sf2` found Gallica on
qwen3:14b and lost Russell). Each change was judged by eye from a few replays. Without a measure, "better" is a guess,
and every improvement in 0074-0079 needs one.

## Decision
- The maintainer's confirmed `bible.json` for a chapter is that chapter's **answer key** (gold). ch1 is the first:
  the maintainer reviews the speaker-first draft once on the bible page (fixing picks, adding missed shots, relinking).
- `fleet-pass2 bible-score --draft <bible.draft.json> --gold <bible.json>` scores a draft. Entities match by speaker
  (a merged gold entity by any of its speakers). Per speaker, over (scene, shot):
  - **tp**: picked and in the gold;
  - **fp**: picked, not in the gold;
  - **fn**: in the gold and offered as a candidate, but not picked;
  - **outside**: in the gold but never offered (a cast-stage miss, reported apart).

  It also reports micro precision, recall and F1, speakers exact, and speakers missing (skipped).
- Output holds ids and counts only, never names or game text. Gold files stay on `D:` with the footage; never commit them.
- A bible change (prompt, model, order, input) is kept only when it scores at least as well on every gold chapter,
  with the numbers in the PR and `docs/learning-log.md`.

## Consequences
- About 20 minutes of the maintainer's review per gold chapter; it is the review the chapter needs anyway.
- A single chapter is a small set (ch1: 9 speakers, ~30 candidate shots), so a one-shot difference is noise.
  Changes are compared on totals, and a second gold chapter is added when ch2 is captured.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The maintainer's confirmed bible as gold | A separately labelled test set | Gold and product share one review: a reviewer who accepts a wrong pick bakes it into the key | Two reviews of one chapter disagree |
| Shot-level tp/fp/fn per speaker | Speaker-level right/wrong only | More numbers to read | Never: shot level is what pass 2 uses |
| Score only shots offered as candidates (outside reported apart) | Count every gold shot as recall | A cast-stage miss does not lower the pick score | Outside shots exceed ~10% of the gold |
| ids and counts only in output | Print speakers by name | Reading a row means looking up the id | Never (game text stays on `D:`) |

## Alternatives considered
- **Two models agreeing as the measure** (0078): agreement is not correctness; both models picked wrong for Gallica.
