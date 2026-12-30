# 0150. "Don't describe" drops a scene with a correction row

**Status:** Accepted (2026-12-30)
**Date:** 2026-12-30
**Amends:** [0090](0090-leftover-clips-cover-the-whole-chapter.md) (a dropped scene's time is skipped, not a leftover)

## Context
The app could not drop a scene. In one chapter, 14 scenes were removed by script, each with a backup and a copy test.
Three of them were later found to be real scenes that had been listed at the wrong time. Design:
[2026-12-30-gaps-and-missed-scenes-design.md](../superpowers/specs/2026-12-30-gaps-and-missed-scenes-design.md), Part 4.

## Decision
1. **A drop is one row** in `corrections.db` (target `scene.drop`), holding the chapter, the event and the time shown.
   No borders file is edited. Bring back is its revert; the toast's Undo is a revert or an undo of one (0093).
2. **The dropped scene leaves every later step:** the queue, the pipeline counts, export and Pass 2. Its page says "not
   described" and offers Bring back; the chapter page lists it in a closed fold. A save from another tab is refused.
3. **Its time counts as skipped**, not as a leftover.
4. **The drop holds while the scene id still names the same event.** A re-run that moves the scene keeps it dropped. A
   re-run that gives the id to another event does not drop that one. A re-run that removes the scene keeps its old time
   skipped.
5. **Export does the clean-up.** It removes the scene's cards, the mod folder's included, and lists it under `dropped`
   in `borders.confirmed.json`. Until then the Export step shows the outdated card.
6. **What the player saw still counts.** A name revealed in a dropped scene is known from the next described one. A
   character first shown there is introduced in the next. The story bible keeps the scene in its order and asks nothing
   new about it.

## Consequences
- Undo restores the earlier state exactly, saved borders included: only rows were added.
- Callers that load scenes without the store still see dropped scenes. Those that write names mark them first.
- `lines.json` keeps the dropped scene's lines; the chapter view leaves them out.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A correction row | Deleting from `borders.json` | Dropped scenes stay in the file | Never: Undo depends on it |
| Skipped time taken from the row | Taken from the current borders | After a re-run moves the scene, part of its new time can show as a leftover | Re-runs often move dropped scenes |
| Export removes the mod card | The click removes it | The card stays in the mod folder until the next export | A dropped scene's card reaches the game |

## Alternatives considered
- **Store the drop as a skipped stretch (0090):** the scene would stay in the queue and in export.
