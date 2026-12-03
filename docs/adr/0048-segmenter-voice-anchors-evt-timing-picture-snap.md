# 0048. The segmenter places scenes by voice, predicts edges from EVT timing and snaps them to the picture

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Spec:** [docs/superpowers/specs/2026-12-03-segmenter-design.md](../superpowers/specs/2026-12-03-segmenter-design.md)

## Context
The pipeline needs each cutscene's start and end in the longplay video. Chapter 1's borders were cut by hand, several
tries per scene. A prototype showed that transcribing the audio and fuzzy-matching the script table finds a scene's
rough place, not its exact borders. The maintainer places borders on the fade or cut into and out of a scene. Before
a scene's first line nothing waits for the player, so EVT timing predicts the start; after it the player's clicks
stretch the scene, so the end cannot be predicted. Footage and derived text stay on the maintainer's PC.

## Decision
A new `segmenter/` package (`fleet-segment calibrate | run`), on the maintainer's PC only, scoped to chapter 1 and
built to grow:
- faster-whisper `small` (CPU, int8) transcribes chunk by chunk, cached; one global, order-keeping alignment places
  the chapter's lines.
- Start = first line's onset − its EVT offset − a calibrated voice delay (the median of the confirmed scenes' delays
  once there are three), snapped to a fade or cut within ±1 s. A cut into a black frame is never a start.
  Only the scene's first text box anchors the offset (the timeline waits for the player there); if that line is
  unvoiced or not heard clearly, the start comes from the picture (approach B) and the scene is low confidence.
- End = searched after the last line (EVT tail + 4 s), a fade preferred over a cut.
- `high` confidence only when lines align well, the start snapped and the end is a fade; everything else goes to
  fleet-review's queue with its reasons. Calibration comes from the borders the maintainer confirmed.
- Outputs follow the existing `borders.json` contract; `lines.json` holds no text.

## Consequences
- Each border explains itself in `reasons`; reruns mark only changed scenes stale.
- Calibration rests on two confirmed scenes at first: thresholds may be overfitted until chapter 1 is reviewed.
- Silent scenes are not supported (none of note in chapter 1).
- Real accuracy is measured only by acceptance and the maintainer's review, never by tests (synthetic data only).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Voice + EVT + picture (A) | Picture only (B) | Needs calibration of fps and voice delay | Calibration misses > 0.5 s: fall back to B |
| Voice + EVT + picture (A) | HUD classifier over all shots (C) | Silent scenes unsupported | A chapter has many silent scenes |
| faster-whisper `small` on CPU | `large-v3`; CUDA GPUs | Accuracy on names and over music; no ROCm build, so no local GPU | Alignment scores come out low |
| ffmpeg `blackdetect`/`scdet` in windows | PySceneDetect on the whole video | Less tunable; may differ from `cut-scene.ps1` by a frame | Snapped borders and shot cuts disagree |
| Chapter 1, built to grow | Throwaway spike; whole longplay | No scaling proof until chapter 2 | Chapter 1's review score is known |
| Median of the calibrated voice delays | Mean of the delays | With two confirmed scenes the mean is used, so one bad scene still shifts it | Calibration misses on a third confirmed scene |
| Anchor on the first text box only | Anchor on the first well-heard box | More approach-B starts (low confidence) when line 1 is garbled or silent | Many scenes fall back to B for this reason |

Full table: the spec's "Trade-offs" section.

## Alternatives considered
See the trade-offs above and the spec's "Approaches considered".
