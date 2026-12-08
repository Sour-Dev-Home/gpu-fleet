# 0098. A pass 2 scene too big for the pinned context is asked once at 32768

**Status:** Accepted (the maintainer, 2026-12-08: "approve 0098, merge 188", as drafted)
**Date:** 2026-12-08
**Builds on:** [0068](0068-pass2-model-8b-provisional.md) (the pinned 8B and its options), [0096](0096-pass2-tells-the-model-its-caps-and-length-is-soft.md).

## Context
Pass 2 pins `num_ctx` 16384 per prompt version and skips a scene whose estimated prompt leaves less than
`num_predict` (4096) free. ch1-s007, a 43-shot movie, estimates 21,823 tokens (the estimate counts 3 characters a
token on purpose, so it over-counts), against a budget of 12,288: it was skipped on every run. The other confirmed ch1
scenes estimate 3,300 to 9,462.

Ollama reserves the KV cache for the whole `num_ctx` when it loads the model, so a larger pinned size costs memory
on every scene, small ones included.

## Decision
- `config.MAX_NUM_CTX = 32768`. `bundle.num_ctx_for(version, payload, note)` returns the version's pinned `num_ctx`
  when the prompt fits it, `MAX_NUM_CTX` when only that fits, and `None` when neither does (the scene is skipped as
  before).
- `fleet-pass2 run` asks each call with that size (`llm.ask(..., num_ctx=...)` replaces only `num_ctx`; every other
  option stays pinned). The repair note counts, so a repair can move a scene to the larger size.
- `review/pass2-runs.jsonl` records the largest `num_ctx` the scene was asked with.
- The cache key is unchanged: the size follows from the bundle, which the key already covers.

## Consequences
- Measured on ch1-s007 (2026-12-08): `ollama ps` showed 10 GB, 100% GPU at 32768 (7.8 GB at 16384); the scene took
  95 s. It reached the model for the first time; it then failed on content (a name on the card, and the repair broke
  `importance` on 20 silent entries), which is a separate problem.
- Small scenes are untouched: same size, same memory, same answers.
- Switching size reloads the model (a few seconds) when a big scene follows a small one.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A larger size only for the scene that needs it | Raising the pinned `num_ctx` for every scene | A model reload around a big scene | Most scenes need the larger size |
| 32768, the largest that leaves headroom on the 16 GB card | 24576 (s007 still over: 21,823 + 4,096) | ~2.4 GB more VRAM during that scene | A scene estimates over 28,672 tokens |
| One call for the whole scene | Splitting a big scene into parts | Nothing yet | The 8B's answers degrade on long scenes (s007's repair is the first sign to watch) |

## Alternatives considered
- **Split the bundle.** Keeps every call small, but the halves lose the scene's order (the card, `first_here`,
  continuity across the cut) and need a merge step, the weakest point of a model pipeline.
- **A bigger model.** The comparison on 2026-12-08 found none better than the 8B on these scenes.
