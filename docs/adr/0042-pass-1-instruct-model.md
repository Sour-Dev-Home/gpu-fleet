# 0042. Pass 1 runs on Qwen3-VL Instruct, and a worker refuses a model that reasons first

**Status:** Accepted (maintainer, 2026-12-01; decision Q166)
**Date:** 2026-12-01
**Supersedes:** the model line of [0039](0039-pass-1-footage-jobs.md) (Q155: `qwen3-vl:8b`, pinned by digest).

## Context
Qwen3-VL ships as two separate models: Instruct, which answers directly, and Thinking, which writes a reasoning trace
before every answer. Ollama's `qwen3-vl:8b` tag is the Thinking one (its model card: capability `thinking`,
default on; renderer `qwen3-vl-thinking`). The runner sends `"think": false`, which this model does not honour.

The first real footage, 28 shots of the Blender Foundation's Sintel (CC-BY 3.0) cut with `cut-clip.ps1`, ran
pass1-v2 on the PC: 11 of 28 shots failed with `bad_output: output cut off (done_reason=length)`. Repeating one failing
request unstreamed showed why: `eval_count` 2048 (the whole `num_predict` budget), 8852 characters of reasoning, and
an empty answer. Shots with 2 or 3 frames finished their reasoning in time; longer ones did not. At temperature 0 a
retry repeats the same output, so every such job would die after 3 attempts. The synthetic clip used to test pass1-v2
(ADR 0040) never showed it.

## Decision
- **Model:** `qwen3-vl:8b-instruct`, pinned by digest in `models.lock`, replacing `qwen3-vl:8b`. Same size and
  family; no reasoning step. The model name is part of the result key, so results are new keys; no pass 1 job had
  run on the live broker.
- **Startup check:** the worker refuses to start pass 1 on a model whose card lists `thinking` (Ollama `/api/show`
  capabilities), with a message naming the Instruct edition. A thinking model can turn up again through a re-pinned
  tag or a new family, and it fails only on some inputs.
- **Clear failure:** when an answer is cut off and the model produced reasoning text, the failure says the budget went
  to reasoning, instead of the generic "output cut off".
- **Release:** worker 0.0.5: the maintainer pushes the `worker-v0.0.5` tag, then the notebook gets the new wheel's
  `WHEEL_SHA256` (verified against its build attestation first). The Colab notebook names the same model (a test
  checks that its name is the lock's). A 0.0.4 worker never claims a `qwen3-vl:8b-instruct` job.
- **Unknown capabilities:** if `/api/show` fails or lists no capabilities (an older Ollama), the check allows the model
  and logs a warning; only a listed `thinking` refuses.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| `qwen3-vl:8b-instruct`, and a worker refuses a model whose card lists `thinking` | Keeping the Thinking model with a higher `num_predict` (17 of 28 shots finished, 33.4 s mean, still unbounded); a `/no_think` tag (the Thinking checkpoint has no such mode) | Every pass 1 machine (pc, colab2) pulls about 6 GB; no reasoning before answering | [NEEDS VERIFICATION] |

## Consequences
- On the same 28 Sintel shots, pass1-v2 on the PC (RX 9070): the Thinking model finished 17 of 28 at a mean of 33.4 s
  per finished shot; the Instruct model finished 28 of 28, all valid against the schema, at a mean of 8.3 s (5.1 to
  19.9 s; the slowest were the 7- and 8-frame shots). Its descriptions keep pass1-v2's rules: "a person", visible
  traits, a creature by its general kind, no names.
- The `num_predict` budget of 2048 stays; an Instruct answer is a few hundred tokens.
- Rejected: keeping the Thinking model and raising `num_predict` (every shot pays for reasoning, slower and still
  unbounded); a `/no_think` prompt tag (the Thinking checkpoint has no non-thinking mode).
- Every machine that runs pass 1 (pc, colab2) pulls `qwen3-vl:8b-instruct`, about 6 GB.
