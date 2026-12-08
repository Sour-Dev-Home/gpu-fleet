# 0090: Leftover clips: uncovered time is queued live until every stretch is a scene or skipped

**Status:** Accepted (2026-12-07)
**Date:** 2026-12-07

**Builds on:** [0046](0046-local-review-app-and-corrections-log.md) (corrections log),
[0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md) (segmenter),
[0050](0050-review-staleness-from-border-fields.md) (staleness), [0083](0083-one-page-frame-review-where-heard.md)
(page frame). Design: [2026-12-07-leftover-clips-design.md](../superpowers/specs/2026-12-07-leftover-clips-design.md).

## Context

The review app can only move an existing scene's start and end. Shortening a scene frees time that no scene covers,
and only confirmed scenes are cut and described, so that time silently gets no descriptions. The segmenter places
scenes only for script-table events, so a re-run never covers it. One ch1 scene has already been shortened this way.
The maintainer wants a loop: review the queue, the uncovered time comes back as clips, review again until none remain.

## Decision

Approved by the maintainer on 2026-12-07 (items 1-5 and 8); the rest is proposed with the design spec.
1. A **leftover** is any stretch of a chapter covered by no scene, 2 s or longer, between scenes or at the chapter's
   edges. Shorter stretches are ignored.
2. The review app computes leftovers **live** from the shown borders on every page build, and queues each one at
   once. No segmenter re-run is involved.
3. A leftover clip starts at the leftover's edges; the reviewer trims it inward with the scene page's sliders, and
   whatever is trimmed off is a smaller leftover.
4. **Make it a scene** turns it into a real scene with a new id, in the blank-scene shape (no event, kind `leftover`)
   that `borders.confirmed.json` and the segmenter's `_known` already read. **Nothing to describe here** records it as
   skipped. Both are rows in `corrections.db` (no schema change) and both are undone with Revert.
5. The chapter view shows coverage ("covered 98% · 2 leftovers (41 s)"); a chapter is done when every scene is
   confirmed and no leftover remains.
6. Proposed: leftover scenes get ids `<chapter>-x<NNN>` from their own counter, never reused, so they cannot collide
   with the segmenter's `<chapter>-sNNN`. The review app owns them; the segmenter skips kind `leftover` when it maps
   blank scenes to events, so a re-run neither steals the id nor calibrates from it.
7. Proposed: a chapter's extent is the span of its scenes' machine and shown borders, not the video's length.
8. A leftover can also be **added to the scene before** (its end moves to the leftover's end) or **to the scene
   after** (its start moves back to the leftover's start), and the queue card can **skip it for now**. Wherever a
   leftover is decided, it shows a player over it plus about 2 s each side, one line per neighbour scene, and whether
   it holds spoken lines; nothing is pre-selected and the result is a toast with Undo.
9. Proposed (needs the maintainer's OK): a join is one ordinary border correction of the neighbour (`border.end` or
   `border.start`, the row `save_borders` writes), only the moved border, so nothing is confirmed blind and no schema
   or new target is needed; Undo is the existing revert of that row.

## Consequences

- Every second between a chapter's first and last machine border is either described or skipped on purpose, and the
  queue shows what is left.
- Leftover scenes flow through export, `fleet-segment shots` and the pass 1 runner unchanged. Pass 2 does not take
  them yet (no script event, no lines).
- The segmenter gets one small change (skip kind `leftover` in `_known` and `calibrate`), shipped with the review
  change.
- `borders.confirmed.json` gains an optional `skipped` list; the segmenter ignores it.
- A joined leftover is a border correction like any other: History shows it under the neighbour, a re-run that
  changes the neighbour makes it stale, and the leftover returns when it is reverted.
- Pages change (leftover page, chapter strip and summary, queue rows), so mockups are approved before any code
  (ADR 0083).

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Leftovers computed live from the shown borders on every page build | Filling gaps at segmenter re-run time | Nothing is written until the reviewer acts, so the leftover has no id or history of its own before it is confirmed or skipped | A chapter grows so large that computing on every page build is slow (today it is a pass over tens of scenes) |
| A leftover becomes a new scene, trimmed inward | A "Split here" button on a scene | A scene that really is two scenes still needs a shorten, then the leftover confirmed; two steps instead of one | Reviewers often shorten a scene only to confirm the rest as a new scene straight after |
| Uncovered time is queued for a human decision | Extending neighbouring scenes automatically | The reviewer clicks once per leftover, even where the neighbour would obviously have been right | The queue fills with leftovers that are nearly always confirmed into the neighbour |
| The chapter's extent is the span of its scenes' machine and shown borders | Recording the segmenter's searched span (`--from` to where it stopped) in `borders.json` | Chapter footage before the segmenter's first scene or after its last is never flagged | A chapter is found with story footage outside its machine borders |
| Extend a neighbour: "Add to the scene before / after", one border correction of that scene | Only make-a-scene or skip | A wrong join quietly grows a scene that may stay confirmed, and pass 1 results cut from its shorter span are not re-queued; the join has no row of its own, only the neighbour's border row | Joins are often undone, or a joined scene's description misses what the join added |
| A separate `x` id counter owned by the review app | Taking the next `sNNN` from `assign_ids`' counter | Ids no longer tell story order by number alone across `s` and `x` | The mod or the pipeline needs one numbering for all scenes |

## Alternatives considered

- **Filling gaps at segmenter re-run time.** The segmenter would add a blank scene for each uncovered stretch. It needs
  a transcription run (minutes) after every shortening, the leftover only appears after that run, and the segmenter
  has no way to know which stretches the reviewer already skipped.
- **A "Split here" button.** It covers the case where one scene is really two, but not the main case: time freed by
  shortening a scene, or time no scene ever had. The trim loop covers both.
- **Extending neighbouring scenes automatically.** No time is ever uncovered, but the shortening the reviewer just made
  is undone by the machine, and a loading screen would be described as part of a scene.
- **Only make-a-scene or skip** (this ADR's first version). A leftover that belongs to a neighbour needs the
  neighbour's border page instead: leaving the queue, finding the border, dragging it to the leftover's edge. The
  Add buttons do that in one click, with the leftover and the neighbour's end in view.
