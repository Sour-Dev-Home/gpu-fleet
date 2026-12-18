# 0114. Pass 2 v7: movie cues are full sentences, and a cue too small for one joins its neighbour

**Status:** Partly superseded by [0115](0115-pass2-v8-movie-cues-at-their-shot-one-per-moment-setup-only-cards.md))
**Date:** 2026-12-17
**Amends:** [0105](0105-pass2-v6-entry-descriptions-hidden-dialogue-entry-retries.md) (the prompt and the movie skeleton),
[0113](0113-the-export-writes-a-folder-the-mod-can-read.md) (what a cue carries)

## Context
An in-game by-ear test (2026-12-17) found chapter 1's movie cues too terse to mean anything heard alone (many were
one- and two-word cues). Measured on the exported scene cards: 69 movie cues, 27 of them fragments (under 4 words or no verb), and 25 of
those 27 sat in a dialogue gap under 2.5 s (`fits_chars` 0 to 17). The writer squeezed each cue into its gap, as
`fits_chars` told it to. The mod will voice cues with a pre-rendered narration timed into dialogue gaps (metaphor repo
#2161), so a cue must read as a sentence and also fit a real gap.

## Decision
1. **A cue too small for a sentence joins its neighbour** (maintainer's choice A, 2026-12-17). After a movie's cues are
   built and before `seq` and ids are numbered, any movie `silent` entry with `fits_chars` under `cue_min_chars` (new
   config key, 25: about 4 short words, a 2.17 s gap at 15 characters a second plus the 0.5 s margin) gives its shots to the
   nearest movie `silent` entry (by its time) that has room. A tie goes to the later one, so a cue never describes ahead of
   the picture. The receiver keeps its own `at`, `room` and `fits_chars` and lists the removed cues' `at` in `merged_from`.
   With no cue that has room, the shots go to the `recap`. In-engine scenes are untouched. Both copies of the rule
   (`fleet_review.pass2rules`, `fleet_worker.pass2.skeleton`) are identical.
2. **A cue is a sentence.** A movie `silent` brief with fewer than 4 words, or not ending in `.`, `!`, `?` or an ellipsis
   (closing quotes and brackets may follow the mark), is a `fragment`: the repair note names the entry and the rule, and the
   writer retries once. A fragment that is still there after that repair becomes a flag on the written scene (as `cap` does),
   not a failure; the export refuses a fragment until the reviewer fixes it. The listening room and the scene editor apply
   the same check, so a hand-written fragment cannot be used either.
3. **Prompt `pass2-v7` (and `pass2-v7w` for a split scene)**: v6 plus one paragraph for movie cues: one full sentence, who
   does what and where when the place is new, within `fits_chars`; when a cue holds several shots, its brief names only the most important action and `full`
   holds the rest (a first wording, "the main action of each", pushed all 4 of s006's cues past their gap).
   v6 stays on disk. Cache keys and the run log carry the new version, so every movie scene is asked again.
4. **The export keeps `at` and `room`** on each movie `cue` (they were already carried) so the mod's narration can time and
   size it; `merged_from` stays in our own `pass2.json` only. The card's `schema` stays `scene-card-v2`: no key was added.
5. **The run log reports the gap** for each movie scene: for every cue its id, `at`, `room`, brief length, seconds
   spoken at the speech rate and the slack (`room` less the margin less the seconds spoken). Numbers only, never text. Hand-made movie scenes are reported too.
6. **The hand-made file's stale key holds the merged layout.** The key (ADR 0102) is taken from today's skeleton after the
   merge, less `fits_chars`, so a speech rate or a `cue_min_chars` that changes which cues exist is a change, and a hand-made
   file made before v7 is flagged once. A rate that leaves the cue layout alone is still not a new scene.
7. **A cue over its gap gets the same one repair.** On a real run one scene had all 4 cues 8-18 characters over
   `fits_chars`, and only the soft `gap-overflow` / `pause-needed` flags said so. A movie `silent` brief longer than its
   entry's `fits_chars` is now a problem with code `fits` (numbers and the id, never the text). It rides in the same repair
   call as a fragment and, like a fragment, never fails the scene if it is still there afterwards: the existing flags mark it.
   The brief is not cut off in code (that would break a sentence), and `fits_chars` is unchanged. The scene editor's copy of the
   rules does not check it.

## Consequences
- A gap under about 2 s no longer gets its own cue. Its picture is described in the neighbour's sentence, a little late or
  early, or in the card and recap. Expected: far fewer cues per movie, each a sentence.
- Every movie scene's pass 2 is stale (new prompt, new skeleton) and needs a re-run before the next export.
- A reviewer sees `merged_from` in the editor's data only; the exported card does not show it.
- A fragment the writer will not fix after one repair is flagged on the written scene; the reviewer rewrites it on the pass 2
  page before export.
- Every hand-made movie scene is flagged stale once after v7 (its key lacks the merge) and needs a Use again.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Merge a too-small cue into the nearest one with room | Keep it and duck the dialogue (B) | A short moment is described a gap early or late | The mod can pause a movie cleanly |
| Merge a too-small cue into the nearest one with room | Drop detail cues (C) | A merged cue is longer and holds two actions | Reviewers find the merged sentences too dense |
| A minimum of 25 characters, one number for all scenes | A minimum per scene from its pace | A slow, quiet scene is merged as much as a busy one | Chapter 2's cues show a bad fit |
| A tie goes to the later cue | The earlier cue | The picture is described a moment after it happens | The by-ear test says too late |
| A fragment gets one repair, then a flag | A hard failure after the repair; or a soft flag with no repair | A stubborn fragment is written and waits for the reviewer; the export refuses it | Fragments reach review often |
| A cue over its gap gets one repair, then the existing flags | Truncating the brief in code; or failing the scene | One more Sonnet call for a single-call scene with any overrun, and one re-ask per window with an overrun for a split scene; a cue still over after the repair is written and flagged | Overruns survive the repair often |
| The stale key holds the merged layout | The key taken before the merge | Hand-made movie scenes are flagged once after v7 and need re-saving; a rate that changes the layout flags them too | Reviewers re-save the same scene often |
| The checks and the merge are copied into both packages | One shared module | Two copies to keep in step, pinned by shared golden files | The packages can share code |

## Alternatives considered
- **Option B, duck the dialogue** while the narration plays: every cue could be long, but the player would lose words of the
  spoken line.
- **Option C, drop the detail cues:** fewer cues, but a quiet moment that matters is lost with them.
- **Ask the writer for longer cues in the same gap:** it cannot fit a sentence in 1.3 s at this speech rate.
