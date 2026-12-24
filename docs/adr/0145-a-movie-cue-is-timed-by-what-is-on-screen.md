# 0145. A movie cue is timed by what is on screen

**Status:** Accepted (maintainer, 2026-12-23, after hearing the corrected chapter 1 cards in the game)
**Date:** 2026-12-22
**Amends:** [0115](0115-pass2-v8-movie-cues-at-their-shot-one-per-moment-setup-only-cards.md) (its "cue time from shot
starts only" choice)
**Builds on:** [0104](0104-shot-descriptions-by-sonnet-through-claude-code.md) and
[0106](0106-pass2-written-by-sonnet-through-claude-code.md) (it adds to what is sent to Anthropic),
[0112](0112-claude-suggests-who-is-in-a-movie-scene.md) (a second command in a pipeline step).

## Context
ADR 0115 puts a movie cue at the start of its first shot, or at the end of a line spoken then. The maintainer heard
chapter 1 scene 1 in the game: 4 of the first 6 cues were judged early. A trial that looked at the frames of all 69
chapter 1 movie cues found 21 fine, 22 that could simply move later, 22 whose later time falls past their shots, next to
the following cue or more than 5 s away, and 4 that name something never found. Rechecking 22 moves with a second look,
one pair of looks differed by 3 s and one look found nothing, so one look is not enough.

## Decision
A maintainer-side step, `fleet-pass2 timing --data D --chapter C --table T [--scene S ...] [--report]`, movies only. It
runs after `run` and before review; the chapter pipeline runs it after the pass 2 command.

1. **The model says frames, code owns times.** Sonnet (`visible-v1`) gets one cue's brief and full, the looks of the
   people they name (under the script name, a merged name or a form listed in `names.json`, whole words) and at most 36
   frames: one just after each cut, most of the rest on the cue's own shots at up to 2 per second, and at most 8 on the
   next 3 shots. It answers in which frame each thing first clearly shows. An answer is refused unless every frame was
   read and every frame number exists.
2. **Only the brief sets the time**, since the mod reads the brief. Up to 0.3 s after `at`: the cue stays. Otherwise
   the new time is `cue_time(target)`, so never mid-line.
3. **Two looks before a change.** Only a cue the first look would change gets a second, independent one. They agree when
   the times seen, or the times they come out as after speech, are within the limit: 0.6 s, or, when both looks saw it
   in the cue's own shots, one step of those frames if that is longer. The cue moves to the later resulting time. When they disagree it stays
   and is flagged.
4. **Reword instead of move** when the new time is past the start of the shot after the cue's last one, less than 1 s
   before the next cue's new time, more than 5 s later, or something in the brief is never found. `reword-v1` (no tools)
   gets the text, the allowed times with what is visible at each, and the shots' descriptions. Code checks the time, the
   sentence rules, the caps and the scene's answer checks (unrevealed names, script runs, scaffolding), then looks at the
   frames once for the new text: what the brief names, and what only the long form names, must show by the chosen time
   or earlier in those frames. After 3 tries the old text and time stay and the cue is flagged. One cue in, one cue out,
   and importance does not change.
5. **The file.** `after` and `silence_after` follow a moved cue, only where the entry already had them. Unresolved cues
   get the soft flag `cue-early` (ids and times). A note about a cue's text is removed only when the cue was reworded,
   one about its time only when the time changed. A `timing` record holds the version, a hash of what was checked
   (texts, times, shots, spoken lines, looks, prompt versions), whether every call answered, and each cue's outcome and
   old and new time; a complete record that still matches makes no call. `key` is untouched, so `run` still skips the
   scene.
6. **Never changed:** a hand-made scene. `--report` writes nothing and asks for no rewording.

**A margin after every cut.** Added after listening in the game: a cue placed exactly on a camera cut still sounded
early. The game's movie cuts 1-2 frames (0.03 to 0.07 s) after our cut times and the mod stops 0.01 to 0.04 s after a
cue's time, so the movie froze on the last frame of the shot before. Every cue the step handles, kept ones included,
therefore ends at least 0.2 s after the cut that starts its shot (arithmetic only, no model call; record version
`timing-v2`, so older records are decided again, with their kept looks). When a spoken line is within 0.05 s of that
time: the latest time at least 0.1 s after the cut and 0.05 s before the line, else the first silence after the line when
it is in the cue's shots and passes the 5 s and next-cue rules, else the cue stays and is flagged `cue-early`. A shot
shorter than 0.3 s cannot hold a cue: the next of the cue's own shots that can, when that is within 5 s of the short
shot's cut and at least 1 s before the next cue, else the middle of the shot. Going past a line can land just after a
later cut, and going past that cut can land in a line, so both are repeated until neither applies, or the cue stays and
is flagged. A margin never takes a cue up to the next one. `after` and `silence_after` follow. A second run finds the
same times. After all moves, a cue whose frames 0.1 s before, at and 0.1 s after are not in one shot (the scene's start
counts as a cut) is flagged `cue-early`, because the check of ADR 0146 fails it: the middle of a very short shot, or a
line that ends just before a cut.
7. **Failures.** A look refused twice or timed out, or a rewording call that fails, leaves only that cue: unchanged,
   flagged, the record not complete, so the next run asks again. A scene in which every look failed keeps its file. The
   usage limit stops with exit 3 and keeps finished scenes. Finished looks are kept in `<scene>/timing-looks.json`
   (derived text, in the data folder only), keyed by a hash of the prompt version, the cue's texts, the looks sent, its
   shots and their frames, and the look's number, so a run after a limit does not repeat them. At most 3 calls run at
   once. An id given to `--scene` that the chapter does not have exits 1.
8. **In the pipeline** only movie scenes with no complete record of the current version and no saved review on their
   current `pass2.json` are timed, each named with `--scene`; with none, no command runs. A failure does not block review: the Pass 2 row names
   the unchecked scenes and gives the command.

**What is sent** (subscription only, as ADR 0104 and 0106): frames of the cue's shots and the next 3, one cue's brief and
full as they are, the looks and labels of the people named there (with the script name only when the text already uses
it) and, to reword, the shots' descriptions. Sentences holding a script run are dropped from looks and descriptions. No
line of the script table is put in a prompt, but **frames can show burned-in subtitles**, and the cue's own text is not
filtered again (pass 2 checked it, and a reviewer may have changed it since).

## Consequences
- **Timing a scene already saved in review makes that review stale:** the file's bytes change, and reviews are bound to
  them. The pipeline never does this to a review that was saved before it started timing. A run by hand can, and so can
  a review saved while the calls are running. Run `timing` before reviewing.
- **Precision on long shots.** With the next shots present, the cue's own shots get 28 frames: a frame each 0.5 s up to
  about 14 s of them, about 1.1 s at 30 s and 2.2 s at 60 s. A moved time can be up to that much late, and two looks one
  such step apart count as agreeing. The next shots are coarser still; a cue cannot move there, only be reworded.
- A movie cue may now sit later than its shot's start, and its text may be shorter than the writer's.
- A reader of `pass2.json` accepts the `timing` key; a hand draft never carries it.
- A complete record stops a re-run from asking again, so an unresolved cue in it stays unresolved until something it was
  checked against changes. In a scene whose record is not complete, a re-run asks again for the rewordings of its other
  unresolved cues too, because only looks are kept. Kept looks are reused then too: delete `timing-looks.json` to look
  afresh. `--report` prints what it would do.
- The calls and frames of a chapter are not yet measured for this command. The `::limits` readings show while the
  pipeline runs it, but its tokens are not in the Pass 2 row's count.
- Heard in the game on 2026-12-23 (chapter 1's cards): accepted to ship, and no cue was reported early or late. In the
  scene measured, the movie stopped 0.00 to 0.04 s after each essential cue's time.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Look at frames per cue | Keep shot-start times (ADR 0115) | A frame call for every movie cue, plus more for the ones that change | A chapter's timing costs a noticeable share of the usage window |
| Two looks, only for a change | One look; or two for every cue | A cue the first look wrongly keeps is never asked again | The by-ear test finds early cues among the kept ones |
| Disagreement leaves the cue | A third look to break the tie | Some early cues stay for the reviewer | Many cues are flagged |
| Reword past 5 s or past the next shot | Move however far it takes | The writer's text is changed by a second model call | Rewordings read worse than late cues |
| One cue in, one cue out | Split a cue in two | A moment with two parts far apart keeps only one | The scene editor can take an added cue |
| A fixed 0.2 s after a cut | Cues on the cut; or a margin measured per scene | Every cue on a cut pauses 0.2 s later than it could, and the margin can leave under 1 s before the next cue | The game's cut drift or the mod's stop delay changes |
| Flag a time that crosses a cut after all moves | Move it again until it does not | The reviewer fixes these by hand | Many cues carry the flag for this reason |
| Never touch a hand-made scene | Time it too | Its cues may be early | The maintainer wants it, and `--report` shows the need |
| The pipeline goes on when timing fails | Fail the Pass 2 step | A scene can be reviewed untimed; only a note says so | Untimed scenes reach the game |

## Alternatives considered
- **Ask the writer for the time:** it sees descriptions, not frames, and one answer covers a whole scene.
- **A local model for the frames:** ADR 0104 found local models weaker than Sonnet at describing frames. None was
  measured on this task.
