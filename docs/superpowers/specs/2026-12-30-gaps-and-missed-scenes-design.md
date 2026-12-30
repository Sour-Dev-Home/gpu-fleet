# Gaps in the review app: find missed scenes, warn about lost lines, drop a scene

**Date:** 2026-12-30 · **Status:** Approved by the maintainer, with the page mockups (2026-12-30). Each part gets its ADR in
the PR that builds it: 0150 (Part 4), 0151 (Part 2), 0152 (Part 3), 0153 (Part 1).
**Touches:** [0048](../../adr/0048-segmenter-voice-anchors-evt-timing-picture-snap.md) (scene finding),
[0090](../../adr/0090-leftover-clips-cover-the-whole-chapter.md) (gaps),
[0110](../../adr/0110-a-chapter-runs-from-fleet-review-one-step-at-a-time.md) (the nine steps)

## Why

Chapter `ch3` (event series `e03`) needed a lot of hand work after the scene finder ran. Ids, counts and times only:

| # | What went wrong | Measured on 2026-12-30 |
|---|---|---|
| 1 | Real scenes were listed at the wrong time, looked worthless there, and were removed | `e03_007_002m`: 16 of its 22 lines match speech at 0:58:59-1:00:32. `e03_016_012m`: 7 of 8 at 1:34:53-1:35:48. `e03_016_003m`: 9 of 9 at 1:47:36-1:48:18. All three had been removed |
| 2 | A saved border hid lines without a word | `ch3-s003` was saved over all 14 heard lines of `ch3-s004` |
| 3 | Transcription failed in silence | 35 stretches, about 75 minutes of the 22-hour video; five of them in `e03` |
| 4 | There is no way to drop a scene in the app | 14 scenes removed by script, each with a backup and a copy test |

## What was tried and failed

**Finding cutscenes by the hidden on-screen display.** The first search learnt its "display" from the gaps. A control on
the 27 confirmed scenes showed that it had learnt the dialogue box: it read 21 of 27 cutscenes as gameplay. A second
mark, learnt with the box ruled out, showed in none of the 27 scenes, but it is 8 pixels at quarter size, and a second way
of learning it picked up the box again. It is not used here. Any later picture check must first pass that control.

## Facts this rests on

| Fact | Where |
|---|---|
| A gap is any time of 2 s or more that no scene and no skip covers, worked out on every page | function `find`, `review/src/fleet_review/leftovers.py:101` |
| A gap can be joined to a neighbour, made a scene, or skipped | `review/src/fleet_review/app.py:868` |
| A scene made from a gap has no event | function `_leftover_scenes`, `review/src/fleet_review/sources.py:103` |
| Pass 2 leaves out scenes made from gaps | function `load_chapter`, `worker/src/fleet_worker/pass2/bundle.py:277` |
| Borders are saved in one place | function `save_borders`, `review/src/fleet_review/app.py:973` |
| Speech is transcribed in 600 s chunks and cached | `segmenter/src/fleet_segment/transcribe.py:13` and `:30` |

## Part 1: find missed scenes by their speech

After the scene finder runs, and again when the borders change, compare the speech **no scene covers** with every line of
the chapter's own event series, in any order. The finder expects events in story order; the three scenes above are not.

- A **suggestion** needs at least 3 different lines of one event, each a match of 0.8 or better, mostly in the event's own
  order (one stray in 30 was seen), with no more than 60 s between neighbours. Count lines, not pieces of speech: one line
  is often heard as several pieces. One or two lines are never enough: single matches pointed at unrelated events.
- If the event is already listed, the suggestion says where it is now and offers **Move it here**. If it was dropped or
  never placed, it offers **Add it here**. Both keep the event id, so the mod can play the result.
- Moving or adding also replaces that scene's line times. Old ones would put the silences in the wrong place.
- Suggestions show on the gap's page and as one count on the chapter page. Nothing is applied without a click.

## Part 2: warn about lost lines

- **On save:** if a line matched at 0.8 or better was inside the scene before and is outside now, or belongs to a scene
  whose time this save covers, the page says how many and at what times, with **Save anyway**.
- **Before Pass 2:** the step stays shut while a scene has a strong line outside its borders, and names the scene. Weak
  matches outside (under 0.8) are left out of the timing, not blocked on.

## Part 3: notice failed transcription

A piece longer than 40 s with fewer than 0.2 words a second is transcribed again in 28 s pieces, and the new text replaces
it in the cache. If the second try is as empty, the stretch is kept and marked quiet, so it is not tried on every run.
The 35 known stretches are the test set; the five already redone by hand are the expected result.

## Part 4: "Don't describe" on a scene

One button on the scene page. The scene leaves the queue and every later step, its time counts as skipped, and a toast
offers Undo. It is a row in `corrections.db`, so nothing is deleted and no borders file is edited. The chapter page lists
dropped scenes with **Bring back**. Part 1 still searches for a dropped event elsewhere, because "worthless here" was how
the three real scenes were lost.

## Not now: a scene in several parts

This was planned as the biggest part. The measurement does not support it: of 42 scenes in three chapters, **none** has a
strong line on the far side of a gameplay break. The one strong line outside its scene is at a scene's start.
Several parts would also need the mod to time a description across gameplay of unknown length.
**Build it when** Part 2 first reports one event with strong lines on both sides of gameplay.

Scenes made from gaps with no game event also stay out: the mod has nothing to start them with. That needs a design with
the mod's side.

## Order, and tests that must fail first

| Step | Test |
|---|---|
| 1. Part 4, Don't describe | A dropped scene is gone from the queue, export and Pass 2, and Undo restores it exactly |
| 2. Part 2, lost lines | A save that covers a neighbour's lines warns; the Pass 2 step stays shut |
| 3. Part 1, missed scenes | An event out of story order is suggested; two matching lines are not; Move it here replaces the line times |
| 4. Part 3, transcription | A collapsed piece is redone once; a quiet one is not redone on the next run |

Fixtures use invented lines. A dry run on the real `ch3` data must suggest the three scenes above, printing ids only.
Pages follow the fleet-design rules, and the maintainer approves the look of Parts 1, 2 and 4 before they are built.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Find missed scenes by speech | By the hidden display | Wordless scenes are still found by eye | A picture check passes the control on confirmed scenes |
| Search only the chapter's own event series | The whole script | An event from another series that plays here | A gap holds much speech that matches nothing |
| Suggest, with a click to apply | Move scenes automatically | One click for each | Many suggestions in a row are accepted unchanged |
| Keep a scene as one piece | Several parts now | A split event needs a hand decision | Part 2 reports a split event |
| Drop as a correction row | Delete from the borders file | Dropped scenes stay in the file | Never: Undo depends on it |
