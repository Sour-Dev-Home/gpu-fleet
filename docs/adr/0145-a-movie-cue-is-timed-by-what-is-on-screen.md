# 0145. A movie cue is timed by what is on screen

**Status:** Proposed (the maintainer approved building it as a pull request on hold, 2026-12-22)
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
   people they name and frames of the cue's shots plus the next 3 shots (just after each cut, then evenly spaced, at
   most 36). It answers in which frame each thing first clearly shows. An answer is refused unless every frame was read
   and every frame number exists.
2. **Only the brief sets the time**, since the mod reads the brief. Up to 0.3 s after `at`: the cue stays. Otherwise
   the new time is `cue_time(target)`, so never mid-line.
3. **Two looks before a change.** Only a cue the first look would change gets a second, independent one. It moves when
   both agree within 0.6 s, to the later time. When they disagree it stays and is flagged.
4. **Reword instead of move** when the new time is past the start of the shot after the cue's last one, less than 1 s
   before the next cue's new time, more than 5 s later, or something in the brief is never found. `reword-v1` (no tools)
   gets the text, the allowed times with what is visible at each, and the shots' descriptions. Code checks the time, the
   sentence rules, the caps and the scene's answer checks (unrevealed names, script runs, scaffolding), then looks at the
   frames once for the new text. After 3 tries the old text and time stay and the cue is flagged. One cue in, one cue
   out, and importance does not change.
5. **The file.** `after` and `silence_after` follow a moved cue, only where the entry already had them. Unresolved cues
   get the soft flag `cue-early` (ids and times). A `timing` record holds the version, a hash of what was checked (texts,
   times, shots, spoken lines, looks, prompt versions) and each cue's outcome and old and new time; a scene whose record
   still matches makes no call. `key` is untouched, so `run` still skips the scene.
6. **Never changed:** a hand-made scene. `--report` writes nothing and asks for no rewording.
7. **Failures.** The usage limit stops with exit 3 and keeps finished scenes. A failed scene keeps its file. At most 3
   calls run at once. In the pipeline a failure does not block review: the Pass 2 row names the movie scenes with no
   record.

**What is sent** (subscription only, as ADR 0104 and 0106): frames of the cue's shots and the next 3, one cue's brief and
full, the looks and labels of the people named there (with the script name only when the text already uses it) and, to
reword, the shots' descriptions. Sentences holding a script run are dropped from looks and descriptions. No game line is
sent.

## Consequences
- **Timing a scene already saved in review makes that review stale:** the file's bytes change, and reviews are bound to
  them. Run `timing` before reviewing, as the pipeline does.
- A movie cue may now sit later than its shot's start, and its text may be shorter than the writer's.
- A reader of `pass2.json` accepts the `timing` key; a hand draft never carries it.
- The record stops a re-run from asking again, so an unresolved cue stays unresolved until something it was checked
  against changes. `--report` prints what it would do.
- The calls and frames of a chapter are not yet measured for this command. The `::limits` readings show while the
  pipeline runs it, but its tokens are not in the Pass 2 row's count.
- Not yet heard in the game.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Look at frames per cue | Keep shot-start times (ADR 0115) | A frame call for every movie cue, plus more for the ones that change | A chapter's timing costs a noticeable share of the usage window |
| Two looks, only for a change | One look; or two for every cue | A cue the first look wrongly keeps is never asked again | The by-ear test finds early cues among the kept ones |
| Disagreement leaves the cue | A third look to break the tie | Some early cues stay for the reviewer | Many cues are flagged |
| Reword past 5 s or past the next shot | Move however far it takes | The writer's text is changed by a second model call | Rewordings read worse than late cues |
| One cue in, one cue out | Split a cue in two | A moment with two parts far apart keeps only one | The scene editor can take an added cue |
| Never touch a hand-made scene | Time it too | Its cues may be early | The maintainer wants it, and `--report` shows the need |
| The pipeline goes on when timing fails | Fail the Pass 2 step | A scene can be reviewed untimed; only a note says so | Untimed scenes reach the game |

## Alternatives considered
- **Ask the writer for the time:** it sees descriptions, not frames, and one answer covers a whole scene.
- **Detect objects locally:** no local model was tried for this; the trial that gave the numbers above used Sonnet.
