# 0115. Pass 2 v8: movie cues sit at their shot, one per moment, and the card is the setup only

**Status:** Accepted (maintainer, 2026-12-18); its "cue time from shot starts only" choice is amended by
[0145](0145-a-movie-cue-is-timed-by-what-is-on-screen.md) (Proposed)
**Date:** 2026-12-18
**Amends:** [0114](0114-pass2-v7-movie-cues-are-full-sentences-and-a-cue-too-small-for-one-joins-its-neighbour.md)
(partly superseded: its merge rule and the gap limit for movie cues; its full-sentence rule and fragment repair stay),
[0113](0113-the-export-writes-a-folder-the-mod-can-read.md) (what a movie cue carries)

## Context
The mod pauses the movie at every cue, so a cue no longer has to fit a gap in the dialogue (the maintainer decided this
on 2026-12-18 with the mod session, which agreed the format below). Two things in v7 follow from the old assumption.
v7 merged a cue whose gap was small into a neighbour, so those moments were described early or late. And a cue's `at`
was the start of the gap it sits in, so a cue could land after the moment it describes (chapter 1 scene 1's first cue
about a second late). A card that told the whole scene also repeated what the cues and the recap say.

## Decision
1. **A movie cue sits at its shot.** For every movie `silent` entry code measures `shot_at`, the start of the entry's
   first shot in seconds from the scene's start (2 decimals; information). `at` is `shot_at` when that instant is in
   silence, else the end of the spoken line playing then: the first silence at or after the shot starts (overlapping
   lines count as one stretch of speech), never mid-line. `silence_after` runs from `at` to the next spoken line, or to
   the scene's end when none follows (2 decimals). In-engine scenes keep their timing (`offset`) unchanged.
2. **One cue per moment.** `cue_min_chars` becomes 0, so the v7 merge never runs. `merge_small_cues` stays for the demo
   and for a non-zero config, so no chapter 1 movie cue has `merged_from`. Expected: about 69 cues in chapter 1, not 38.
3. **The gap no longer limits a movie cue.** A movie `silent` entry stops carrying `room`, `gap` and `fits_chars`; the
   writer is told `shot_at` and `silence_after` as information. The `fits` check and its repair end for movies (the
   `fragment` check and its one repair stay), the `pause-needed` and `gap-overflow` flags no longer apply to a cue, and
   the run log's numbers-only `cue_gaps` report switches to `silence_after` and the seconds the sentence takes to speak
   (nothing fails from it). In-engine `room` and `fits_chars` are as before.
4. **The card is the setup only.** Prompts `pass2-v8` and `pass2-v8w` (copies of v7 with the changes marked in their
   headers): a movie card says who is there and where in at most two sentences, with no outcome and no later events; the
   recap carries the whole story of the scene; an event scene's orientation follows the same setup-only rule; a movie
   cue is one full sentence for its moment, and the prompt says the movie pauses at each cue.
5. **A code check `setup`.** A card's or an orientation's `full` of more than two sentences is a problem (a sentence ends
   at `.`, `!` or `?` followed by whitespace; a mark at the very end starts no new one). Its message holds the id and the
   numbers only. It rides in the same one repair as a fragment, then flags the scene instead of failing it (also on the
   split-scene path). "No outcome" cannot be checked in code; the maintainer reviews it. The scene editor and the
   export apply the same check, so a long card cannot be used or exported until it is trimmed.
   **A movie cue's brief is one or two short present-tense sentences** (maintainer, after listening to voice samples). A
   brief of more than two sentences is a `cue-sentences` problem (id and numbers only, counted like `setup`, one repair,
   then a flag), and the `fragment` check now judges each sentence (at least 4 words; the last ends with `.`, `!` or `?`).
6. **The export.** A movie cue the mod reads carries `at`, `shot_at`, `silence_after` and the text fields; `gap`, `room`,
   `fits_chars` and `merged_from` are dropped from it. The mod reads only type, seq, occurrence, `at` and the text, so
   nothing else changes for it. The review app's pass 2 page shows "N s of silence after" for a movie cue where it showed
   "room for N characters".

## Consequences
- Every movie and event scene is stale (new prompt, new skeleton, new card rule) and is run again with v8; a scene made
  by hand before this is flagged stale once, because its key holds the new cue fields.
- A chapter reviewed under v7 cannot be exported as it stands: its cards run past two sentences and its cues lack
  `shot_at` and `silence_after`. The run again replaces both.
- More cues means more pauses in the screen-reader path (about 69 in chapter 1 instead of 38).
- `at` lags `shot_at` wherever speech covers the shot's start; the pause waits for the line to end.
- A cue that takes longer to say than `silence_after` is not flagged: the movie is already paused.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One cue per moment (about 69 in chapter 1) | Keep the v7 merge (38 cues) | Each cue is a pause in the screen-reader path | The by-ear test finds the pauses tiring |
| The overrun repair ends for movie cues | Keep `fits` as advice | A long cue is no longer asked to be shorter, so one can run on | Reviewers find rambling cues |
| "Never ahead of a reveal" stays a review judgement | A code rule for it | A cue may describe something the dialogue has not yet revealed | A leak is found in review often |
| `at` is the end of the line speaking at the shot start | Cut in mid-line | `at` lags `shot_at` where speech covers the shot start | The mod can duck dialogue cleanly |
| Cue time from shot starts only, measured in code | A model-guessed action onset inside a shot | A moment inside a long shot is described at its start | A shot holds two moments that matter |
| A movie cue of one or two short sentences | One long sentence | More text per pause, so a pause can run longer; easier to follow by ear in short sentences | A listening test prefers one sentence, or pauses feel too long |
| A card of at most two sentences, checked in code | A longer card or a model-only rule | A rich opening is split between card and recap; "no outcome" is only a review judgement | Cards read too thin |
| `at` never passes the start of the shot after the entry's last shot | Chain through overlapping speech wherever it leads | When voices overlap past that shot, the cue sits at the end of the line playing at its shot (or at the next shot's start when that line is longer), mid-line, with no silence after it, and the review flag `cue-over-speech` names it | Overlapping dialogue is common in a real scene |
| Two copies of the rules (worker and review app), pinned by shared golden files | One shared module | Two places to keep in step | The packages can share code |

The sentence count for a card ignores the dots of Mr, Mrs, Ms, Dr and St and an ellipsis before a lowercase word, and counts a closing quote or bracket after a mark; any other abbreviation (e.g. `Jr.`, `Capt.`) before a capital letter is still counted as a sentence end, and the reviewer rewords it.

## Alternatives considered
- **Keep the gap limit and the merge** (v7): moments stay late or early, and the mod no longer needs the limit.
- **Ask the model for the moment inside a shot:** unmeasurable here, so the only times are shot starts.
- **A card-only rewrite path for event scenes:** rejected; all eight scenes are run again with v8 instead.
