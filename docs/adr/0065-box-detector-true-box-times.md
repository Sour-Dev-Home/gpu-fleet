# 0065. Each dialogue box's true open and close come from the footage, detected by a homelab fleet job

**Status:** Proposed
**Date:** 2026-12-04
**Builds on:** [0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md), [0052](0052-chapter-to-pass1-shots-enqueue-results.md),
[0053](0053-pass2-scene-summary-and-line-descriptions.md), [0056](0056-review-chapter-proxy.md),
[0063](0063-pc-worker-on-demand.md).
**Spec:** [docs/superpowers/specs/2026-12-04-box-detector-design.md](../superpowers/specs/2026-12-04-box-detector-design.md)

## Context
The listening room and pass 2 time everything from `lines.json`, whose line `end` is the voice end from the
segmenter's alignment (ADR 0048). On chapter 1 a pause inside a sentence was taken as the end, so the room's pacing
and placement fired mid-line. The event timeline's `Msg_` commands last 5-15 frames and then the box waits for the
player, so only the footage shows when the box closed. Since 2026-12-04 descriptions are on demand by default (a cue,
then F), with "automatic before the box" as a setting, so this improves the automatic setting, pass 2's placement and
the room's realism; it blocks nothing. A spike on scene ch1-s002 found the box a fixed region: share of dark pixels
in the box body 0.64-0.91 inside a box against 0.00-0.18 outside, the white name tab 0.80-0.93 against 0.00-0.03,
and a close that happens within one 0.1 s sample.

## Decision
- **Detect the box on screen** (option A); the mod-side capture log (option B) is rejected for now.
- **Detector `box-v1`:** every frame of the scene's slice of the 540p60 chapter proxy, decoded by ffmpeg to small
  grayscale frames; numpy region statistics (dark body, top edge, band above not dark; the name tab recorded, not
  required), 3-frame hysteresis, splits at a text reset inside one open run. One frame of precision; ~5-6 min of one
  core per chapter hour.
- **Fleet job:** a new worker runner `boxes` (`prompt_version` `box-v1`, model name `boxdet`), one job per in-engine
  scene, `data_class: footage`, content-addressed like every job. It runs on the homelab worker, whose token gains
  `footage` clearance through `scripts/registry.ps1`; the worker needs ffmpeg and numpy, CPU only. Movies are not sent.
- **Output:** `fleet-segment boxes join` writes `<chapter>/boxes.json` (text-free, keyed by `event` and `order`,
  tied to the `lines.json` bytes by hash). Voiced lines anchor by onset; unvoiced lines get a box only when the count
  between anchors equals the event timeline's; the rest stays unmatched.
- **Consumers:** the room waits at `box_close` and places "automatic before the box" between `box_close` and the next
  `box_open`; pass 2 uses both for gaps and placement. A line without a detected box keeps the voice `end`, flagged
  `estimated`.
- **Sequencing:** built after pass 2. Validation against ~40 hand-marked boxes (recall ≥ 98%, close within 2 frames
  for ≥ 95%).

## Consequences
- The homelab worker holds footage clearance; footage still reaches only the maintainer's own machines.
- ~0.45 GB of 540p clips per chapter hour goes through S3 (footage inputs expire after 14 days).
- ADR 0055's shared join contract gains two optional fields when this is built (an amendment, golden files in both
  copies).
- Unvoiced lines can get a time for the first time.
- A UI layout or aspect ratio change needs new regions under a new version; other aspects are refused.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Detect the box in the footage (A) | Mod-side capture log of box events (B) | Footage processing and a hand-set layout instead of the game's own events | The mod's PressWait hook (#1413) can log box events, or detection misses its targets |
| Build after pass 2 | Keep the voice estimate, on-demand only (deferred: never build) | Until built, the automatic setting and pass 2's gaps use voice ends that can fall mid-sentence | On demand proves to be all players use and pass 2's gaps are good enough: drop it |
| Region statistics in numpy | OpenCV template matching; a trained classifier; OCR | Hand-set thresholds per UI layout | A layout the statistics cannot separate |
| Every frame of the 540p proxy slice | Sampling with refinement; the 1080p source | Decodes every frame (~5-6 min of a core per chapter hour) | Decoding becomes the batch's bottleneck |
| One footage job per scene on the homelab | Run on the PC (ADR 0063); one job per chapter | Uploads through S3; footage clearance for the homelab token | The homelab is shared with others, or uploads cost money |
| `boxes.json` joined by (event, order) | New fields in `lines.json` | One more file and a hash check | Every reader wants a single file |
| Fall back to the voice end, flagged | Refuse to pace or place without a box | Some lines keep mid-sentence ends | More than 5% of voiced lines fall back |

## Alternatives considered
- **Mod-side capture log (B):** exact, but needs the mod to log while the recording plays, and the existing longplay
  was recorded without it. Rejected for now.
- **Event timeline only:** cannot see the wait for the player. Rejected.
- **Better voice end detection:** a pause inside a line still looks like an end; it does not know when the box
  closed. Rejected.
