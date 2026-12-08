# 0096: Pass 2 tells the model its caps, and an over-long text is flagged instead of failing the scene

**Status:** Proposed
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
