# 0071. A model that can think passes the startup check if it answers plainly with thinking off

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04
**Supersedes:** the refusal rule of [0042](0042-pass-1-instruct-model.md) (refuse any model whose card lists `thinking`).

## Context
0042 refused every model whose Ollama card lists the `thinking` capability, because `qwen3-vl:8b` (a Thinking-only
checkpoint) ignores `"think": false`, spends the token budget reasoning and cuts the JSON off. Hybrid models list the
same capability but honour the switch: `qwen3:14b`, the planned pass 2 and bible challenger (0067's spike), answered
`{"ok":true}` with no reasoning and 6 tokens when asked with `think: false` (measured on the PC, 2026-12-04). The
capability list cannot tell the two apart, so the rule blocked the spike's model.

## Decision
`check_models` keeps refusing a model that lists `thinking`, unless one probe chat (`think: false`, 16 tokens,
`num_ctx` 512, `use_mmap` false) comes back with no `thinking` field and no `<think>` in the content. A failed probe
counts as reasoning, so the old refusal stands. An allowed hybrid model is logged.

## Consequences
- `qwen3:14b` (and other hybrid models) can run pass 2 and the bible; `qwen3-vl:8b` is still refused.
- Startup loads the model once for the probe (seconds; the job loads it anyway, possibly at a different `num_ctx`).

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A behavioural probe at startup | An allow-list of hybrid model names | One extra model load per start; the probe is one short prompt, not proof for long ones | A hybrid model reasons on long prompts despite the switch (the job's own cut-off message, 0042, names it) |
| Probe failure refuses | Probe failure allows and logs | A flaky server blocks start on a thinking-capable model | Never for pass 1 jobs: a silent reasoning model costs a whole batch |

## Alternatives considered
- **Name allow-list:** exact but needs an edit and a release for every new model; the probe tests the actual behaviour.
- **Drop the check:** 0042's failure (17 of 28 shots finished) would come back unnoticed.
