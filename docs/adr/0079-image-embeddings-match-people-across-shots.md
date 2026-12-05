# 0079. Image embeddings match the same person across shots

**Status:** Rejected (the maintainer, 2026-12-05). It helps only when the speaker also appears in a located shot, which movie-only speakers (the cases left) do not, and it adds a detector and a footage-derived crop cache. Revisit when place-me cards (ADR 0080) are a large share of a chapter.
**Date:** 2026-12-04
**Builds on:** [0074](0074-bible-picks-the-speaker-from-the-frames.md).

## Context
"Is this the same person as in shot 4?" is now answered by an LLM comparing two text descriptions, or two images
inside one prompt (0074). Image-similarity models (CLIP-style embeddings) answer exactly that question in
milliseconds, deterministically, without a prompt. This is the "pick the person who repeats" step done with images.

## Decision
- Per candidate frame, detect people and crop them (an off-the-shelf person or anime-face detector, run locally), then
  embed each crop.
- Cluster the crops across a speaker's candidates: the cluster present in most candidates, that does not match an
  `others` cluster, is the speaker. The model then only describes it, or resolves the ties clustering leaves.
- Embeddings and crops stay in memory or in a git-ignored cache on `D:` (derived from footage), never committed.

## Consequences
- Two new local models (a detector and an embedder) and a pipeline step to keep working on the RX 9070 (ROCm).
- Deterministic identity: the same frames always give the same clusters, which makes gold scores stable.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Embeddings for "same person" | The LLM compares descriptions | A detector and an embedder to install, run and keep working | 0074 alone reaches the gold target |
| Clusters decide, the model describes | The model decides with clusters as a hint | The model cannot overrule a wrong cluster | Clusters split one character across costumes or lighting |

## Alternatives considered
- **Face recognition models** trained on real faces: weak on stylised anime faces and on non-human characters
  (Gallica).
