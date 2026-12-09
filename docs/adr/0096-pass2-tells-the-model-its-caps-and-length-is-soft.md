# 0096: Pass 2 tells the model its caps, and an over-long text is flagged instead of failing the scene

**Status:** Accepted
**Date:** 2026-12-08

**Amends:** [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) (pass 2 v2: the checks and their one repair).

## Context

The first real pass 2 run on ch1 (2026-12-08, five confirmed scenes, the pinned `qwen3-vl:8b-instruct`) wrote
nothing: every scene failed. The length caps lived only in the config and the checks, so the model never saw them
and wrote about twice the allowed length. The repair note gave only a path and a code (`$.entries[1].brief cap`), so
the second attempt guessed, and on s008 it started copying the dialogue. The answer schema allowed `importance` on
every entry, so the model added it to the orientation, which has none.

With the caps in the prompt, the texts came close but still ran 7-30% over. A comparison on the four scenes that fit
(the same bundles, prompt, checks and repair) passed 1 of 4 with `qwen3-vl:8b-instruct`, 0 of 4 with `qwen3:14b`
and 1 of 4 with `gpt-oss:20b`. The bigger models were 3-5 times slower and broke the name rule more often. No model
keeps exact character counts.

## Decision

1. **The model is told its limits.** Prompt `pass2-v3` (v2 plus these lines) and each bundle entry carry
   `brief_max`/`full_max` (the type's caps) and `brief_words`/`full_words` (the cap divided by 7: models plan in
   words). The answer's shape is unchanged (`schemas/pass2-v3.json` equals v2).
2. **The repair says what was wrong.** The note carries each problem's message: ids, lengths and caps, never game
   text (the messages in `rules.validate_answer` hold none).
3. **Code drops `importance` where the type asks for none** before the checks, instead of failing the scene.
4. **Length is soft.** A scene whose only problems are `cap` is written, with an `over-cap` flag whose reasons name
   the entry, the field and the numbers. A cap alone triggers no repair. The pass 2 page says to shorten the text,
   and its counters show which one. Save and the export still refuse an over-cap text, so none reaches the mod.
   `name`, `script-run` and the structural problems stay hard.
5. **Two caps rise** (the maintainer's choice): the orientation brief from 120 to 160 characters and the box full
   from 200 to 260. Both config copies change; a test holds them equal.
6. **The model stays** `qwen3-vl:8b-instruct`: no candidate passed more often, and it is the fastest.

## Consequences

- ch1 went from 0 to 3 of 5 scenes written. s008 still fails on `script-run`; s007 (about 21,900 tokens) is still
  over `num_ctx` 16,384 and is skipped before the model is asked.
- The reviewer now shortens over-long texts on the pass 2 page, in the same pass in which they confirm every text.
- Old `pass2.json` files carry `prompt_version: pass2-v2` and a different cache key, so a run rewrites them.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Soft caps, flagged for the reviewer | Hard caps (any long text fails the scene) | The model's texts are not export-ready on their own; the reviewer shortens some | Pass 2 runs without a reviewer (contributors, batch chapters) |
| Soft caps | Decoder-enforced `maxLength` | Guaranteed lengths | Never for this text: the grammar cuts mid-sentence and no check sees it |
| Soft caps | Code trims at the last full sentence | Strict lengths without review | A model's last sentence is shown to be the least important |
| Keep the 8B model | `qwen3:14b`, `gpt-oss:20b` | Possibly better wording | A model passes more scenes in the same comparison |
| Raise two caps | Keep 120/200 | Slightly longer descriptions | Listeners find box full texts too long |

## Alternatives considered

- **Retry more times.** Each retry reshuffled the answer and broke other rules (s008 began copying dialogue), so more
  retries buy time, not passes.
- **A bigger model.** Measured above: slower and no better.

## Amendment (2026-12-09, maintainer): the repair keeps good entries and names copied words

**Status:** Accepted (maintainer, 2026-12-09)

**Context.** On ch1 with `qwen3-vl:8b-instruct` the repair re-asked the whole scene with the same bundle plus a note.
The model never saw its first answer, so the note's `$.entries[i]` paths pointed into nothing it had seen, and the
note's first 8 problems, in check order, let soft `cap` lines crowd out the hard ones. s007's first answer was clean
in a diagnostic call, yet its repair returned fewer entries (`missing`); s005 copied the same dialogue run again at
temperature 0, because the `script-run` message does not say which words; s006 kept its `name` problem.

**R1: keep the good entries, re-ask the failed ones** (amends [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md)'s
repair shape; still exactly one repair). After a first answer with a hard problem, every entry with no hard problem
is kept as written (an entry with only `cap` problems too). The entries with a hard problem, and those the answer
left out, are re-asked with the same bundle holding only their entries; that answer is checked against those entries
(`partial`), joined with the kept entries in skeleton order, and the joined answer is checked as the whole scene,
which decides the outcome. A problem that belongs to no one entry (not JSON, the answer's shape, an entry without an
id or with an unknown id) re-asks the whole scene, as before. The note holds the re-asked entries' hard problems
only, keyed by entry id (an entry outside the skeleton by the id it wrote, never by a `$.entries[i]` index), at most
8. An entry the re-ask returns that was not asked for is dropped, so a kept text cannot be replaced. The run log gains `entries_asked` and `entries_returned` (numbers; `null` with no
repair). Split scenes (ADR 0099) keep their per-call whole-call repair unchanged. No prompt or cache-key change.

**R2: the note may quote the copied run.** A re-asked entry's `script-run` line ends with
`say it in your own words, not "<the run's words>"` (the first matching run, normalised). It is game text the prompt
already holds; it goes to the model only and never to the run log, `Outcome.detail`, `pass2.json` or the console.
Decision 2 above now covers the messages of `rules.validate_answer` only, which still hold no game text.

**R3: single-call card entries are unchanged.**

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Keep clean entries, re-ask the failed ones | Re-ask the whole scene | Re-asked entries do not see the kept texts: weaker consistency between them | Reviewers find contradictions between kept and re-asked entries |
| Quote the copied run in the note | Codes and numbers only | The model may echo the quote back | Never on its own: the joined answer is checked again, so an echo still fails `script-run` |
| One repair | A second repair round | Scenes that need two fixes still fail | The first measured repairs show near misses (this ADR measured that retries reshuffle) |
| Same prompt `pass2-v4` | A new prompt version | No prompt-level steer | A prompt change is wanted anyway: a new version re-runs every scene, and v4 already says not to quote |
| A note naming the problems | Sending the first answer back | The model does not see its own good texts | A longer prompt is affordable; it would not protect the clean entries anyway |
| Single-call cards unchanged (R3) | An opening call for single-call scenes, as split scenes have | Cards keep failing `name` on some scenes | Cards keep failing `name`: it would re-run written scenes and give thinner cards |

## Amendment 2 (2026-12-09, maintainer): swap a mixed-up brief and full; re-ask an entry the repair left out

**Status:** Accepted (maintainer, 2026-12-09)

**Context.** ch1-s003 failed after its one repair on `brief-longer` alone: the model put the long text in `brief`
and the short one in `full`. ch1-s007's repair re-asked 2 entries and got 1 back (`entries_asked` 2,
`entries_returned` 1), so the scene failed `missing`.

**D1: swap in code.** Before any model answer is validated (first answer, re-ask, and every call of a split scene),
an entry whose `brief` and `full` are both strings with `len(brief) > len(full)` has them swapped. No model call;
caps still apply afterwards. Equal lengths and missing fields are untouched, so the rule's other codes still fire.
The run log gains `swapped` (integer, `0` when none; no text): the swaps in every call of the scene, split scenes'
windows included, counted before the merge drops an entry nobody asked for, so it can exceed the swaps in pass2.json.

**D2: one targeted ask.** Single-call scenes only. After the re-ask, if an asked id is absent from its answer, one
more call asks for only those ids (same prompt, the bundle holding only their entries, note
`answer these ids: a, b`); its entries join as the repair's do and the joined answer is checked as the whole scene. An
entry that is present but still broken is not re-asked: one repair stays one repair for broken text. The run log gains
`entries_missing_reasked` (integer, `null` with no such call). Split scenes are unchanged.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| D1: swap the two fields in code | `brief-longer` made a soft flag; trimming the brief | A `full` that was meant short becomes a long brief; the reviewer sees it and cuts it | Swaps are frequent in the run log: a prompt change is then worth a new version |
| D2: one targeted ask for omitted ids | Fail and wait for the next run; a second whole repair | Up to one more small call per scene | `entries_missing_reasked` is rarely above 0, or the third ask itself omits ids often |
