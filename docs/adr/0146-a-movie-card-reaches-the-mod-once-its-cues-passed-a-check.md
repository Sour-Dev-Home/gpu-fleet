# 0146. A movie card reaches the mod only once its cues passed a check on the frames

**Status:** Accepted (maintainer, 2026-12-23)
**Date:** 2026-12-22
**Builds on:** [0113](0113-the-export-writes-a-folder-the-mod-can-read.md) (it holds back some of those cards),
[0145](0145-a-movie-cue-is-timed-by-what-is-on-screen.md), [0144](0144-the-maintainers-spot-check-verdict-replaces-the-judges.md)
(the maintainer has the last word), [0106](0106-pass2-written-by-sonnet-through-claude-code.md) (it adds to what is sent
to Anthropic).

## Context
`fleet-pass2 timing` runs before review and never touches a hand-made scene, so what the player gets (page edits and
hand-made cues included) is never looked at. A cue on a cut froze the game on the shot before. In a trial on 71 chapter 1
cues, 39 sat under 0.2 s after a cut, and one rewording dropped a thing that mattered to the story without anyone seeing.

## Decision
`fleet-pass2 check --data D --chapter C --table T [--scene S ...]`, movies only, reads only the scenes and their cards.

1. **What is checked** is `<scene>/scene-card.json`, which `fleet-review export` writes from the reviewed state, so the
   order is: export, check, export. The cue's own shots come from `pass2.json`.
2. **In code:** the frames 0.1 s before, at and 0.1 s after the cue's time must be in one shot. The scene's start
   counts as a cut, so a cue under 0.1 s fails.
3. **By Sonnet** (`cue-check-v1`), one call per cue: those three frames and up to 17 earlier ones from the cue's own
   shots before the pause, one from each of those shots first and the rest spread over them, the short text, and the looks of the people it names. It is not told who wrote or placed
   the cue. For each thing named: `now` (all three), `partly`, `earlier` or `no`. The cue fails on any `no`, or on a
   `partly` that no earlier frame showed. A cue is failed for that only when a second, independent call fails it too.
   A cue that crosses a cut fails with no call. At most 3 calls run at once.
4. **The result** is `<scene>/cue-check.json`: ids, verdicts, a hash of each cue (id, time, short text, own shots), of
   all of them, and of the footage (the scene's start and every piece of its manifest). No description text. The judge's answers are
   kept in `<scene>/cue-check-answers.json` (derived text), keyed by a hash that includes the prompt, so a run after the
   usage limit (exit 3) does not ask again.
5. **The export** puts a movie card in `<chapter>/scene-cards` only when that file matches its cues and footage and every
   cue passed or was accepted. Otherwise the scene is skipped with `cues not checked` or `cue check failed: <ids>`, a
   card it had there is removed, and the Pipeline page's export row gives the command. A movie whose borders are not
   confirmed, stale or in conflict cannot be checked: it is skipped with `borders not settled`, with no command.
   In-engine scenes are unaffected.
6. **The maintainer's word:** `fleet-pass2 check --data D --accept SCENE:CUE` accepts a failed cue, for its exact id,
   time, text and shots, on the footage it was checked on. It is refused when the footage or the scene's start has
   changed since, and a check of other footage drops every acceptance of the scene.
7. **Dropped content.** When a card's short texts differ from the last exported one's, one text-only call per scene
   (`cue-dropped-v1`, no tools) lists what an old short text said and no new short text says, each marked important or
   not. It goes to `<scene>/cue-dropped.json`; the console gets counts and cue ids. It never blocks. The export keeps the
   last exported card's texts in `<scene>/cue-exported.json`. Until the comparison is made, the result says it is
   pending and the export keeps the old texts, though the card itself goes out; a later `check` makes it from the kept
   answers, without judging the cues again. A card whose cues were all removed needs no check to go out, and its old
   texts stay until a check has compared them.
8. **A stop inside a spoken line.** An essential cue stops the movie; a detail waits for a key. An essential cue whose
   time is inside a line of `lines.json` gets a console warning, computed in code on every run. It never blocks and is
   not kept in the result.

**What is sent** (subscription only): frames of the cue's own shots and around its time, one cue's short text, the looks
and labels of the people it names, and, for dropped content, the old and new short and long texts of one scene. No line of
the script table is put in a prompt, but **frames can show burned-in subtitles**.

## Consequences
- Every movie card needs a check before the mod gets it, the ones exported before this too: the first export after this
  takes their cards out of `scene-cards` until they are checked.
- A change to a cue's time or short text, to the shots, or to the scene's start needs a new check. Unchanged cues are
  answered from the kept answers.
- A scene with no card (not reviewed) cannot be checked. A check of a card older than the review is refused by the export,
  which compares the hashes with the card it assembles now.
- A call that fails leaves its cue `unchecked` (exit 1), which holds the card like a failure.
- The worker and the review app each compute the two hashes (the packages do not import each other); a test on each side
  pins the format.
- Calls, time and tokens for a chapter are not yet measured. The judge can be wrong in both directions.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Hold the card until a check passes | Warn and export anyway | A movie scene has no card until a second command has run | The check fails good cues often |
| Read the card the export wrote | The worker reads the corrections database | Export has to run twice | The review app can run the check itself |
| A second call only before a failure | Two calls for every cue | A cue the first call wrongly passes is not asked again | The by-ear test finds early cues that passed |
| Frames from all the cue's own shots | The current shot only, or also the shots between its own | More frames per call; what showed only between them is not seen | Calls take a noticeable share of the usage window |
| Acceptance bound to id, time, text, shots and footage | Accept the cue id for good | Any edit or re-cut asks again | Re-accepting the same judgement becomes routine |
| Dropped content is a note | Block the export on it | An important loss can be exported unread | A loss reaches a player |
| A stop inside a line is a warning | Fail the cue | A stop that cuts a word can be exported | The by-ear test finds one that sounds bad |

## Alternatives considered
- **Put the check inside `timing`:** it runs before review, so it would not see the edited or hand-made texts.
- **Judge only the cut rule in code:** it cannot tell whether the named thing is in the shot.
