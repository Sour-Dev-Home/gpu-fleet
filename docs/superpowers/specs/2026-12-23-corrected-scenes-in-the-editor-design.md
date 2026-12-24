# Corrected scenes in the review app: old drafts, the Save step, and splitting a cue

**Date:** 2026-12-23 · **Status:** parts 1 and 2 built ([ADR 0147](../../adr/0147-use-asks-when-the-scene-changed.md), Proposed); part 3 waits for chapter 2
**Touches:** [0100](../../adr/0100-scene-editor-and-hand-made-pass2.md),
[0102](../../adr/0102-flag-a-stale-hand-made-pass2.md),
[0145](../../adr/0145-a-movie-cue-is-timed-by-what-is-on-screen.md)

## Why

On 2026-12-22 four hand-made ch1 movie scenes were corrected (new times, some new wording, one cue split in two) by
writing `pass2.json` directly, because no page can move or split a cue. That left three gaps. Each was read from the
code and, where noted, measured on the real files (ids and counts only); none was reproduced in the running app.

| # | Gap | Evidence |
|---|---|---|
| 1 | The scene editor still shows the draft from before the corrections and calls it "in use". **Use as the scene's pass 2** is off at first, but one edit and Save turns it on, and Use then puts the old texts and times back. | All four drafts differ from their `pass2.json` (28, 8, 5 and 17 entry times), yet the file's `based_on` still names the draft, which is all `in_use` looks at. `editor.use` checks that the draft is the one the page loaded, never that it is older than the file it replaces. Undo restores the file. |
| 2 | After such a change the scene needs **Save** on its Pass 2 page, or the export drops its card. The queue does show the scene as waiting, but gives "Pass 2 ran again after your review." as the reason, which is not what happened. The export only counts it in "N scene(s) not reviewed yet". | `pass2review.queue_items`; `export.scene_card` returns `NOT_REVIEWED` for both a scene never reviewed and one changed since its review |
| 3 | A cue cannot be split on a page, and a scene split by hand cannot be made again from the editor. | `editor.hand_doc` refuses ids that are not the skeleton's. ch1-s001 has 33 entries where its file had 32 before. |

## Facts this rests on

| Fact | Where |
|---|---|
| "In use" needs the draft's hash in the file's `based_on` and the scene as the draft saw it | function `payload`, `review/src/fleet_review/editor.py:506-508` |
| Use asks when the scene is not as the draft saw it | function `use`, `review/src/fleet_review/editor.py:621-650` |
| Use refuses entry ids that are not the scene's skeleton | function `hand_doc`, `review/src/fleet_review/editor.py:553-585` |
| A draft can start again from the file in place, hand-made too | function `_from_file`, `review/src/fleet_review/editor.py:722-737` |
| A changed scene's first button is Start again, with Use as a second one | function `primaryState`, `review/src/fleet_review/static/editor-plan.js:196-208` |
| A changed scene is queued as "This scene changed after your review." | function `queue_items`, `review/src/fleet_review/pass2review.py:443-447` |
| The export names a changed scene apart from one never reviewed | function `_scene_card_for`, `review/src/fleet_review/export.py:131-132` |
| The check keeps its answers by text, looks and frames, not by cue id | function `judge`, `worker/src/fleet_worker/pass2/cuecheck.py:203-204` |
| An acceptance holds the cue's id | function `cue_hash`, `worker/src/fleet_worker/pass2/cuecheck.py:61-64` |

## Proposal

### 1. Use asks when the scene changed since the draft

The app does not try to say which version is newer. It keeps what the draft saw and compares (ADR 0147 has the rules).

- `pass2-draft.seen.json` holds the scene's state when the draft was made or last used: the file's hash, what its Pass 2
  page shows where that differs, whether a model's file is reviewed, and the hand-made files set aside, with the draft's
  own hash. Use asks when it is missing, about another draft or differs, and the page offers **Start again from the
  scene's pass 2** (unless that would only make the same draft) or **Use this draft anyway**.
- Drafts made before this have none, so each asks once. No command has to run first.
- **Start again** makes a new draft from the file in place with its page corrections and keeps the old one as
  `pass2-draft.old.json`.
- Every change of `pass2.json` the editor makes sets aside what was there; only a model's file with nothing saved on it
  may be replaced by a later one. **Earlier versions** puts a kept one back.
- This does not help ch1-s001 until part 3 exists: its added cue is not in the skeleton, so it cannot start again, and
  Use refuses any draft that has other entries. Its texts are changed on its Pass 2 page.

### 2. Say that the scene changed since the review

- Queue: "This scene changed after your review. Save it again to keep its card." It covers a pass 2 rerun and a direct
  change alike, so the app does not have to know which happened. The card opens the Pass 2 page, except when the scene's
  inputs changed too: then it opens the editor, as today (ADR 0102).
- Export: one line per scene, `<scene>: changed since its review: save it on its Pass 2 page`, apart from the count of
  scenes never reviewed. `effective_on` already returns whether a stale review exists.

### 3. Split a cue

**Split** on a movie cue in the scene editor makes a second cue after it.

- The new cue has an empty text, the first one's importance, and a time the maintainer sets with the player ("at the
  playhead"). It must fall between its neighbours; the page warns inside a spoken line and under 0.2 s after a cut
  (ADR 0145).
- Cues are numbered in time order (`silent:1`, `silent:2`, ...), so a split renumbers the later ones, as the claw's did.
  The scene needs a new review anyway, because reviews are tied to the file's hash.
- The draft marks the entries it added. `hand_doc` leaves them out and renumbers before it compares the skeleton, and
  still refuses any other difference. Only cues can be added: never a card, a box or a recap.
- `fleet-pass2 check` reuses its answers for renumbered cues, since they are kept by text, looks and frames. Acceptances
  of failed cues are lost, because they hold the cue's id: the maintainer accepts those again.
- To settle before building: which `shots`, `after` and `silence_after` the new cue gets. The check and the card use them.
- A changed cue goes through Save and `fleet-pass2 check` like any other. Merging two cues is out: clearing a cue and
  rewriting its neighbour is not possible today either, and nobody has needed it.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Use asks when the scene's state differs from the draft's | Work out which version is newer | Questions after changes that would have been harmless | The answer is "anyway" nearly every time |
| Ask once for every existing draft | A one-time command that records what each draft has seen | One question per existing scene | More scenes than one can answer by hand |
| One sentence for every change since a review | A sentence per cause | The card does not say what changed | Reviewers ask what changed |
| Split in the scene editor, by hand | Let `fleet-pass2 timing` split a cue | The model never proposes a split | Many cues in a chapter need one |
| The maintainer sets the new cue's time | Work it out from the frames | A click per split, and the usual checks after | `timing` may touch hand-made scenes |

## Order and size

1. **Old drafts** first: it is the only one that can lose approved work. Small: one check, one action, tests.
2. **The two messages**: very small, text and one condition.
3. **Split**: the largest, and it needs a mockup first (`fleet-design`, step 4). One split has been needed in 72 cues,
   so it can wait for chapter 2.

Until 1 is built: do not edit ch1-s001, s003, s006 or s007 in the scene editor. Their Pass 2 pages are safe to use.

## Questions for the maintainer

1. Build 1 and 2 now, and leave 3 until chapter 2 shows how often a split is needed? (Recommended.)
2. For 3: is the playhead enough to set a time, or should there be a number field too?
