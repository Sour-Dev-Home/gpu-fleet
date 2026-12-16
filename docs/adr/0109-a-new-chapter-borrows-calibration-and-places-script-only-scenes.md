# 0109. A new chapter borrows its calibration, and script-only scenes are placed by voice

**Status:** Accepted (by the maintainer, 2026-12-15)
**Date:** 2026-12-15
**Amends:** [0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md) (calibration, scene kinds),
[0051](0051-chapter-view-and-script-table-contract.md) (the script table's `source`).

## Context
Chapter 2 cannot be segmented as the tool stands:
- **A loop.** `fleet-segment run` needs a calibration (the delay between a scene's timing data and its voice), and
  `calibrate` needs confirmed scenes. Chapter 1's first scenes were cut by hand; a new chapter has none.
- **A refused scene.** One of its 8 scenes has lines but no event file. The exporter calls it `msg-only`, and the
  segmenter stopped the whole chapter on that word.

## Decision
1. **Without its own calibration, a chapter uses the nearest chapter's** (the earlier one on a tie). A failed
   calibration is never borrowed. Nothing is copied into the new chapter's folder, so a file there always means
   "measured on this chapter".
2. **The report says so:** `calibration_from` names the chapter, and a note on the chapter page says the timing is
   borrowed. `calibrate` still works as before once scenes are confirmed, and its result then wins.
3. **A `msg-only` scene is an in-engine scene without timing.** Its voiced lines place it, its start comes from the
   picture, and its confidence is low. If no line is heard it goes between its neighbours, marked "not found by voice".
4. **The listening room** knows which lines of such a scene are voiced. Only a movie's are unknown.

## Consequences
- A new chapter goes from a video to proposed borders with no hand-cut scenes.
- Chapter 1's delay (-0.093 s) comes from one scene, so chapter 2 starts from a thin measurement. The start still has to
  meet a cut or fade within 1 s, and the maintainer confirms every border.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Borrow the nearest chapter's calibration | Hand-cut two scenes per chapter first | A delay measured on this chapter, on the first run | Chapter 2's own calibration differs by more than 0.2 s |
| Borrow at read time, and say so | Copy the file into the new chapter | The folder alone does not show which timing was used; the report does | - |
| Script-only scenes count as in-engine | A third kind, `msg-only` | Borders do not record that a scene lacks timing, only its reasons do | Something after the segmenter needs to tell them apart |

## Alternatives considered
- **A fixed delay in code:** simpler, but it hides where the number came from and would not follow a better measurement.
- **Skipping script-only scenes:** their lines would be missing from the chapter with no warning on the page.
