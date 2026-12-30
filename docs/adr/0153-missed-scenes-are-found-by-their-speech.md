# 0153. Missed scenes are found by their speech and moved with one click

**Status:** Accepted (2026-12-30)
**Date:** 2026-12-30
**Amends:** [0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md) (the finder also reports where each event
is heard), [0150](0150-dont-describe-a-scene.md) (a later move brings a dropped scene back)

## Context
The scene finder places events in story order. In one chapter, three real scenes played out of that order, were listed
at the wrong time, looked worthless there and were removed: 16 of 22 lines of one match speech over 94 s elsewhere, 7 of
8 over 55 s, 9 of 9 over 42 s. Design:
[2026-12-30-gaps-and-missed-scenes-design.md](../superpowers/specs/2026-12-30-gaps-and-missed-scenes-design.md), Part 1.

## Decision

### Where the search lives
1. **In `fleet-segment`** (`missed.py`). It already reads the transcript cache and the script table, aligns lines, and
   finds fades and cuts with ffmpeg. `fleet-review` imports none of that and never reads the 22-hour transcript.
2. It runs at the end of `fleet-segment run`, and alone as `fleet-segment missed` (cache only, never Whisper). It writes
   `<chapter>/missed.json`: event ids, line orders, times and scores, never words.
3. **Each event is searched on its own** over the transcript from 10 minutes before the chapter's first scene to 10
   minutes after its last (all 22 hours took 4 minutes, and nothing outside the scenes is offered). A collapsed
   segment (0152) is left out: its start can be minutes before its words. A place needs at least 3 lines of different text at 0.8 or better,
   in the event's order, no more than 60 s between neighbours. Of two events heard at one place, the one with more lines
   is kept. Borders are the fade or cut just outside the first and last strong line, within 10 s.
4. **What no scene covers is decided on each page**, so it follows the borders with no second run. The same 3 lines must
   lie inside one leftover. A scene that holds 3 of its own strong lines where it is listed is never offered elsewhere,
   nor is a scene that holds some of them and whose other lines sit right beside it (that is a border to move).

### What a click writes
5. **One `scene.place` row** in `corrections.db` (event, times, the lines heard there) and the two border
   confirmations on it, in one transaction. Undo reverts them; History shows it as "Moved here".
6. **It applies over `borders.json`**, by scene id and event, else by event, so a segmenter re-run does not undo it. An
   event with no scene gets `<chapter>-mNNN`, counted over every place row ever written; the segmenter counts `-s` only.
7. **A place newer than a drop brings the scene back**, so Undo of "Bring back here" drops it again.
8. **Line times are a mirror, `<chapter>/lines.moved.json`**, replacing that event's entries of `lines.json` in every
   reader: the app, the lost-line check (0151) and Pass 2. `lines.json` is not edited: its hash is what `boxes.json` is
   matched by, so changing it would change every scene's Pass 2 input. A moved event's boxes and heard text are ignored.
9. **A card made at the old place is not exported.** The row holds the hash of the `pass2.json` there was; while that
   file is unchanged, export says the scene must be described again. Shots are recut by the usual window check (0110).
10. A move's border rows do not count as "the last border you saved" (0092), so no neighbour is flagged and Undo gives
    the queue back as it was.
11. Calibration takes no sample from a confirmed scene whose first line was aligned outside it.

## Consequences
- A chapter found before this has no `missed.json`: run `fleet-segment missed` once.
- A moved scene's old time becomes a leftover.
- Adding a scene changes the chapter's scene order, as "Make it a scene" does.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Find missed scenes by speech | By the hidden on-screen display | Wordless scenes are still found by eye | A picture check passes the control on confirmed scenes |
| Search only the chapter's own event series | The whole script | An event from another series that plays here | A gap holds much speech that matches nothing |
| Suggest, with a click to apply | Move scenes automatically | One click for each | Many suggestions in a row are accepted unchanged |
| Keep a scene as one piece | Several parts now | A split event needs a hand decision | 0151 reports a split event |
| Search in `fleet-segment`, filter in the app | Search in `fleet-review` | A file that is as old as the last search; new transcript needs a run | The app needs to search for itself |
| A correction row and a mirror file | Editing `lines.json` and `borders.json` | Two readers must apply the mirror, and a new one must remember to | A third package reads line times |
| 3 lines inside one leftover | Adding up leftovers | A scene split by a skip or another scene, under 3 lines a side, is not offered | A scene is found by hand that way |

## Not covered
- Time before the chapter's first scene or after its last is no leftover, so nothing is offered there.
- Skipped time is not searched.
- A scene written on its Pass 2 page but not yet by `export` shows no warning on the page; export names it.

## Alternatives considered
- **The hidden on-screen display:** the first search learnt the dialogue box instead. A control on 27 confirmed scenes
  read 21 of them as gameplay.
- **Writing the new times into `lines.json`:** a segmenter re-run rewrites it, and its hash would change for every
  scene.
