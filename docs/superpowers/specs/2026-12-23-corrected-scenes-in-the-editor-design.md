# Corrected scenes in the review app: old drafts, the Save step, and splitting a cue

**Date:** 2026-12-23 · **Status:** parts 1 and 2 approved for building (maintainer, 2026-12-23), not built yet; part 3 waits for chapter 2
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
| "In use" compares only the draft's hash with the file's `based_on` | function `payload`, `review/src/fleet_review/editor.py:268` |
| Use checks the draft the page loaded, not the file it replaces | function `use`, `review/src/fleet_review/editor.py:370-396` |
| Use refuses entry ids that are not the scene's skeleton | function `hand_doc`, `review/src/fleet_review/editor.py:305-306` |
| A new draft cannot start from a hand-made file | function `draft_from_model`, `review/src/fleet_review/editor.py:139-142` |
| A saved edit turns the Use button on | function `primaryState`, `review/src/fleet_review/static/editor-plan.js:183-190` |
| A changed scene is queued as "Pass 2 ran again after your review." | function `queue_items`, `review/src/fleet_review/pass2review.py:441-444` |
| The export gives a changed scene the same reason as one never reviewed | function `scene_card`, `review/src/fleet_review/export.py:57-58` |
| The check keeps its answers by text, looks and frames, not by cue id | function `judge`, `worker/src/fleet_worker/pass2/cuecheck.py:203-204` |
| An acceptance holds the cue's id | function `cue_hash`, `worker/src/fleet_worker/pass2/cuecheck.py:61-64` |

## Proposal

### 1. Use refuses an old draft

A hand-made `pass2.json` records the draft it came from (`based_on`). When the file in place is hand-made and its bytes
are not the ones the last Use wrote, someone changed it since, so Use would lose that change.

- Use records the SHA-256 of the file it writes, in a small file beside the draft. Use compares it with the file in
  place and answers 409 when they differ. Undo puts the earlier record back with the earlier file. The page stops saying
  "in use" for a changed scene.
- Scenes made before this have no record. A one-time command writes them: for each hand-made scene whose `based_on` still
  names its draft, the file counts as changed when its texts, times or ids differ from the draft's. It must run before
  anyone edits those drafts, because a saved edit makes the two cases look the same. For a changed scene it writes
  `changed`, which no hash matches, so Use refuses. A scene with no record after that is allowed through, as today.
- The editor then offers one action: **Start again from the scene's pass 2**, which makes a new draft from the file in
  place and keeps the old one as `pass2-draft.old.json`. Today `draft_from_model` refuses a hand-made file; this lifts
  that for this action only. It also records the hash of the file it started from, so the next Use is allowed. The draft
  takes the texts and importance saved on the Pass 2 page where there are any, else those edits would be lost at Use.
- This does not help ch1-s001 until part 3 exists: its added cue is not in the skeleton, so Use refuses any draft that
  has it. Until then its texts are changed on its Pass 2 page.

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
| Use refuses when the file changed since | Delete the drafts whenever a script writes `pass2.json` | One more file beside the draft | Pages can make every change scripts make now |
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
