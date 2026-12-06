# 0075. A confirmed speaker carries into later chapters' bibles

**Status:** Accepted (the maintainer, 2026-12-05); built when a second chapter's bible runs.
**Date:** 2026-12-04
**Builds on:** [0072](0072-speaker-first-story-bible.md) (with its "others" amendment).

## Context
Each chapter's bible starts from nothing. The companions who are on screen in most shots (the protagonist, Gallica)
are the hardest to pick. They were solved on ch1 only after the protagonist went first and earlier speakers were
ruled out, and would be solved again, with the same risk, in every chapter.

## Decision
- The describe step of chapter N reads the **confirmed** bibles of earlier chapters (`bible.json`, not drafts). A
  speaker confirmed there and also speaking in chapter N keeps its confirmed `label` and `full`, and joins `others`
  before any call: the model still picks its shots, but never re-describes it.
- A later chapter may change a recurring speaker's look (a costume change): the reviewer edits the description on
  that chapter's page, and that chapter's confirmed text carries forward from then on.
- Labels stay unique across the chapters a reader hears together (the existing label-twice check, run over the
  carried entities too).

## Consequences
- The main cast is described once; later chapters spend calls only on new speakers.
- An error confirmed in ch1 propagates to every later chapter until a reviewer fixes it.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Carry confirmed text, re-pick shots per chapter | Re-describe every speaker per chapter | A look that changes is not re-detected automatically | A chapter's gold shows a carried description that no longer matches |
| Confirmed bibles only | Carry drafts too | Chapters must be confirmed in order to benefit | Chapters are reviewed out of order often |

## Alternatives considered
- **A global cast file** separate from chapter bibles: a second source of truth to keep in step with the per-chapter
  review; carrying confirmed chapter files reuses what the review already writes.
