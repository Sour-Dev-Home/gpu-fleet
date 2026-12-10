# 0104. Shot descriptions by Sonnet through Claude Code, from dense frames

**Status:** Accepted (2026-12-10: the maintainer chose Sonnet on the subscription and approved sending frames to Anthropic under this ADR)
**Date:** 2026-12-10
**Builds on:** ADR 0103 (Gemini once, for a reference), `docs/research/2026-12-10-pass1-model-comparison.md`.
**Amends:** the 2026-11-24 rule that copyrighted footage goes only to the maintainer's own backends (CLAUDE.md),
for this one step.

## Context
- **The local 8B misses fast action.** Pass 1's structured notes catch 41% of 150 hand-checked events in chapter 1,
  and the best local prose prompt 58%.
- **Blind comparison of models:** Sonnet 75%, Opus 83%, Haiku 67%.
- **Tuning Sonnet's input** found one change that helps: dense frames, 4 per second, at most 16, at 1280 px. They
  scored 81-82% against 70% on the tuning shots, and 78% against 72% on a fresh scene (pooled 29-8, p < 0.001).
  Adding dialogue, the cast's appearances or the previous shot's frames did not help, and 768 px hurt.
- **Isolation matters.** Describing several shots in one session leaked content between neighbouring shots.

## Decision
- **A new maintainer-side step, `fleet-describe`,** writes one prose description per shot piece. It runs one
  isolated `claude -p --model sonnet` process per piece, on the maintainer's Claude subscription, allowed only the
  Read tool, in a temp folder holding only that piece's frames.
- **It checks the call's event stream** and refuses a description unless every frame file was read.
- **Pass 1's structured call is unchanged** and stays local. Pass 2 and the scene editor read the description as the
  main evidence of what happens.
- **The description is derived text.** It stays in the footage folder, never in the repo.

## Consequences
- **Frames of the game leave the maintainer's machines** for Anthropic, about 1,000 per chapter.
- **Chapter 1 costs about 190 calls,** and in the probe each call used about 31k new and 55k cached input tokens.
  That counts against the subscription's limits, not a bill. A limit hit stops the step; a re-run resumes.
- **Runs are not byte-reproducible.** Claude Code has no seed, so two runs of the same shot differ slightly. Two
  judges' scores of separate runs agreed within 1 point.
- **The calls are not fully clean.** `--bare` needs an API key, so each call also loads the maintainer's user-level
  CLAUDE.md and hooks; the call's working folder holds only frames, so no project instructions load.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Sonnet via Claude Code on the subscription | The local 8B (58% at best) | Frames stay on our machines; the step works offline | A local model reaches about 75% on the key |
| Sonnet | Opus (83%) | About 8 points of recall | Opus's limits allow a chapter a day |
| Subscription | The metered API (Batch: about $2-4 per chapter for Sonnet) | A seed, `--bare` isolation, and no shared limits with interactive work | Subscription limits block chapter runs |
| One isolated call per piece | Batches of shots per call | About 30% more tokens per shot | Never: batching leaked between shots |
| Dense frames, 1280 px | Motion-picked frames (about 40% fewer tokens) | Some tokens; slightly more "stays still" false claims | The false claims matter in pass 2 |
| No dialogue, cast or neighbour frames | Adding them | Nothing measured | A new prompt is tuned |

## Alternatives considered
- **Gemini in the pipeline:** 79% on the earlier key, but not on a plan the maintainer already pays for (ADR 0103).
- **The Agent SDK with an API key:** metered, which the maintainer ruled out.
