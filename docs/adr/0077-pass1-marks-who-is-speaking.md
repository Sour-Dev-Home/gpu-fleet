# 0077. Pass 1 marks whether each person looks like they are speaking

**Status:** Rejected (the maintainer, 2026-12-05). Event-data geometry (0074) locates most speakers and the reviewer places the rest (0080), so there is no wrong pick left for this mark to fix. Revisit when place-me cards (ADR 0080) are a large share of a chapter.
**Date:** 2026-12-04
**Builds on:** pass 1's per-shot `people` (appearance, position, doing).

## Context
Pass 1 sees each shot's frames and writes people as text. It records what people do, but not whether they talk.
The bible then has to guess the speaker from text that never said. Vision models judge an open mouth or a talking
gesture reasonably well. Asking at the source puts the signal where every later step can read it.

## Decision
- Pass 1's person object gains `speaking: "yes" | "no" | "unclear"` (a new pass 1 prompt and schema version).
- The bible's describe step passes it through, and the prompt prefers a `speaking: "yes"` person who does not match
  `others`.
- It ships with the next pass 1 re-run of a chapter, never as a re-run of its own.

## Consequences
- A pass 1 re-run costs hours of GPU time per chapter. Bundling keeps this field free at the margin.
- Pass 1 cannot know who speaks a given line (it never hears the audio), only who looks like they talk. The bible
  still pairs the two by line timing.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A three-way field in pass 1 | Nothing in pass 1, frames in the bible only (0074) | Older pass 1 results lack the field until re-run | 0074 alone reaches the gold target |
| Bundle with the next re-run | Re-run pass 1 now for this | Waits for the next re-run | 0074 and 0076 fail to fix companions |

## Alternatives considered
- **Audio-visual speaker detection** (a lip-sync model): more accurate, but a new model and pipeline step on the PC.
