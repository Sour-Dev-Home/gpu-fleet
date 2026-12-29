# 0149. A chapter without a score run uses the scored chapter's gate

**Status:** Accepted (maintainer, 2026-12-28)
**Date:** 2026-12-28
**Amends:** [0134](0134-sonnet-judges-drafts-against-an-approved-reference-set.md) (the gate)

## Context
A whole-chapter `fleet-pass2 run` waits for the reference gate, and the gate looked only in that chapter's folder. The
second chapter could never pass: scoring needs approved scenes, and a new chapter has none until it is written. The
Pipeline page's Pass 2 step stopped with "reference gate: no score run" (2026-12-28).

The gate answers whether this writer prompt writes well enough, by this judge. Chapter 1's six scenes answered that. The
question comes back when the prompt changes, not when the chapter does.

## Decision
1. **A chapter with score runs of its own answers for itself**, as before, also when its latest run failed. Its writer is
   not compared, also as before: only a borrowed score is tied to the writer.
2. **A chapter with none borrows the gate of the chapter with the newest score run.** That chapter's gate must pass in
   full: reference, bar, judge version, spot checks and agreement. An older pass elsewhere does not stand in for it.
3. **Only while the writer is the one scored:** the same model (`sonnet` or local) and the same prompt version. Each run
   file now records both as `writer` (`mixed` when the drafts differ, which nothing borrows). A run without the field
   counts as `sonnet pass2-v8`, which wrote chapter 1's latest run. So `--writer local` cannot use Sonnet's score.

## Consequences
- The Pass 2 step works for every new chapter without new score runs.
- A new prompt version closes the gate for every chapter without its own runs until a chapter is scored again.
- A local score with a scene too big for one call records two prompt versions, so it counts as `mixed` and is not borrowed.
- A score file that can't be read, or has the wrong shape, keeps the gate shut and says so.
- The maintainer still reviews every scene before export.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Borrow the newest scored chapter's gate | A reference set per chapter | A number for how well the prompt does on each chapter | Reviews of a new chapter need many more edits than chapter 1's |
| Tie it to the model name and prompt version | Tie it to the resolved Sonnet model too | A new Sonnet build behind the same name is not re-scored | Text quality changes with no prompt change |
| Newest score run decides | Any chapter that passes | One failed newer run closes the gate for the rest | Chapters are scored often enough for that to get in the way |

## Alternatives considered
- **Name every scene with `--scene`:** works today and was used for chapter 2, with the maintainer's yes, but it skips
  the gate instead of answering it.
- **Remove the gate:** a changed prompt could then write a whole chapter unscored.
