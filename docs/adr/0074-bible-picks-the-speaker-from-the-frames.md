# 0074. The bible's pick step looks at the frames, not only pass 1's text

**Status:** Accepted (the maintainer, 2026-12-05: "assume 0074 will be needed and build and approve", after two
text-only runs with the event hints left 4 of 9 ch1 speakers skipped). The prompt version below is `bible-sf5`:
`sf3` and `sf4` were used by the 0076 and 0072 amendments first. It builds on sf4's inputs (staging, glossary,
`described_as`), so the frames add to them rather than replace them.
**Date:** 2026-12-04
**Builds on:** [0072](0072-speaker-first-story-bible.md), [0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md).

## Context
The describe step reads pass 1's text about each candidate shot ("a person with orange hair…") and picks which
listed person is the speaker. That text has lost the cues that show who talks:
- mouth movement;
- who faces the camera;
- framing;
- size. Gallica, a small winged fairy, is "a person" in three of her four sightings.

On ch1 both models picked the protagonist for Gallica, or the first-listed person every time. qwen3-vl:8b is a
vision model used text-only. The problem is missing signal, not model size (0072's diagnosis, one stage later).

## Decision
- In the describe step, each candidate also carries **one frame**: the mid-point of the line inside the candidate
  shot. It is sent as an image to a vision model (qwen3-vl:8b-instruct first), with pass 1's numbered people kept as
  text so the answer still names a ref.
- The prompt asks for the person who is speaking in each frame (mouth open, facing the camera, framed as the subject)
  and rules out `others` (0072 amendment) by look as well as by text.
- Frames are read from the local footage at call time and never stored, uploaded or committed (copyrighted footage
  stays on the maintainer's machine). They are downscaled to the model's smallest useful size, starting at 448 px on
  the long side.
- A new prompt version (`bible-sf5`, see Status); the answer shape is unchanged. It is kept only if its score
  ([0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md)) on ch1's gold beats `bible-sf2`.

## Consequences
- Rough cost: 12 frames at 448 px is about 3-6k image tokens per speaker, roughly 20-60 s per speaker on the RX 9070.
  ch1's 9 speakers take a few minutes, up from under a minute.
- The bible becomes a vision step. Only vision models qualify, and a text-only model cannot run `sf5`.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One mid-line frame per candidate | A short clip or several frames per line | Mouth movement is judged from a single still (an open mouth, not motion) | Gold scores show picks wrong on speakers whose mouths are closed mid-line |
| Frames plus pass 1's numbered people | Frames only, the model describes people itself | Two inputs to reconcile, and refs still come from pass 1 | Pass 1 misses people the frame shows (Gallica as "a person") often enough to matter |
| 448 px downscale | Full-resolution frames | Small details (a fairy at the frame's edge) may be lost | Misses cluster on small or distant speakers |
| Kept only on a better gold score | Switch now on the Gallica case | A slower start | Never: 0073 is the rule |

## Alternatives considered
- **Crops per person instead of the whole frame**: needs pass 1 boxes per person, which pass 1 does not produce.
- **Ask pass 1 who speaks** (0076): fixes the input at its source, but means re-running pass 1.
