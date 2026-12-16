# 0075. A confirmed speaker carries into later chapters' bibles

**Status:** Accepted (the maintainer, 2026-12-05); amended and built 2026-12-16, for chapter 2.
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

## Amendment (2026-12-16): code proposes the shots, and pass 2 does not introduce them again
A one-scene rehearsal of chapter 2 gave Gallica a full introduction, as if she were new. The maintainer approved:
- **No model call for a carried speaker.** The model no longer picks shots by default (ADR 0074, 0080), so code proposes
  them: in each scene, where the event data locates the speaker, else where their lines are heard, with at least one shot for every
  scene they speak in. No click is needed, and the reviewer keeps or drops each shot as before. The label and text come
  from the nearest earlier chapter that has them, and names merged there stay one character until a later chapter splits them.
- **Pass 2 treats a character as introduced** when the nearest earlier chapter that shows them on screen has the
  same `full` text. An edited description, such as a new costume or a return to an old one, is introduced again.
- **Carried text must still pass this chapter's rules.** If it breaks one, the speaker is described anew.
- **An earlier confirmed cast is part of what pass 2 reads,** so changing it reopens pass 2 in later chapters.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Introduced once for the whole game | Once per chapter | A player who starts at a later chapter hears no description | A player asks who someone is |
| The same text means already introduced | A flag the reviewer sets | Fixing a typo introduces the character once more | Small fixes cause repeats often |
| Carry by script name, for every speaker | Leave out general names ("Scout", "Citizen") | Another person with the same general name gets the old text until the reviewer edits it | A chapter has several such cards to fix |
| Their lines' shots are proposed when code cannot locate them | A "place me" click | The reviewer drops shots where the speaker is off camera | Dropping takes longer than clicking |
