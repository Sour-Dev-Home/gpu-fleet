# 0068. Pass 2 v2 runs on the 8B model, provisionally, until the spike is run

**Status:** Accepted (the maintainer chose "build on 8B provisionally" and "approve adr 0068", 2026-12-05). A later ADR
records the spike's result and supersedes this one.
**Date:** 2026-12-05
**Builds on:** [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) (pass 2 v2). Plan:
`docs/superpowers/plans/2026-12-04-pass2-v2.md`, Task 1 (the spike) and Task 8 (the runner).

## Context
The pass 2 v2 plan makes the runner (Task 8) depend on this ADR. Its job is to record the winner of the blind 8B-vs-30B
spike (Task 1), with the winner's digest and its `num_ctx` and `num_predict`.

The spike harness is built, but the spike has not been run. It needs:
- heavy GPU time on the laptop or Colab;
- the maintainer's blind ratings.

The runner is the missing link to the first scene card, and its code does not depend on which model wins.

## Decision
- The runner is built now, pinned to the model the worker already locks:
  - model: `qwen3-vl:8b-instruct`;
  - digest: `70e58e37beb15464e19aa903dedb2cba828b89c0fb186f75ff2738c7347b96eb` (`worker/src/fleet_worker/models.lock`).
- `worker/src/fleet_worker/pass2/models.lock` holds that one entry.
- `OPTIONS["pass2-v2"]` keeps its current values: `num_ctx` 16384, `num_predict` 4096, temperature 0, seed 0,
  `use_mmap` false.
- When the spike runs, a new ADR supersedes this one. It records the spike's tally against the plan's decision rule
  (fewer `wrong` wins; on equal `wrong`, the larger model must reach 115% of the 8B's summed score). The new ADR
  either confirms the 8B or switches the lock and the two option values.

## Consequences
- Pass 2 can produce its first scene cards now. Every `pass2.json` records `model` and `model_digest`, and results are
  content-addressed by model and prompt version. So if the spike picks the 30B, its outputs get new keys, and the 8B's
  outputs stay explainable instead of being silently overwritten.
- `num_ctx` 16384 has not been measured against the largest pass 2 v2 bundle. The runner's run log records the
  per-scene seconds and the failure codes, so an overflow shows up as a `failed` outcome rather than a truncated
  answer.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Build the runner on the 8B now | Run the spike first, then build | A possible re-run of chapter 1 if the 30B wins; reviews done on 8B texts would be redone | The spike is run |
| Keep `num_ctx` 16384 | Measure the largest bundle first | Certainty that every scene fits; an overflow fails the scene instead | The first chapter run logs a context failure, or the spike measures it |
| One pinned model in `pass2/models.lock` | Choose the model per run with a flag | Flexibility; the lock keeps the result keys honest | Two models are needed side by side |
