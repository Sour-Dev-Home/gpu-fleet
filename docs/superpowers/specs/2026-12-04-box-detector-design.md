# Box detector: each dialogue box's true open and close from the footage (design)

**Date:** 2026-12-04. **Status:** Proposed (design only; nothing implemented). ADR 0065 (Proposed).
**Builds on:** ADR 0048 (segmenter, `lines.json`), 0052 (scene clips, job records, `fleet-results fetch`), 0053 (pass 2),
0055 and its 2026-12-04 amendment (listening room pacing, `description_placement`), 0056 (540p chapter proxy), 0036
(homelab worker), 0039 (footage jobs), 0063 (the PC's compute is reserved).

## Why
The listening room and pass 2 time everything from `lines.json`, whose per-line `end` is the voice end from the
segmenter's whisper/VAD alignment (ADR 0048). Testing the room on chapter 1 (PR #123), a pause in the middle of a
sentence was taken as the voice end, so "Wait at boxes" and "describe before the box" fired inside a character's line.
The game's event timeline cannot help: a `Msg_` command lasts 5-15 frames, then the box waits for the player. The box's
true close is where the recording's player advanced it, and only the footage shows that.

**Priority (changed 2026-12-04).** Descriptions are now on demand by default: when a box with a new description opens,
a cue plays, and the player presses F (R3) at the end of the box's dialogue to hear it; nothing description-like plays
automatically. "Automatic before the box" stays as a player setting. The detector is therefore not a blocker for the
room. It improves the automatic setting, pass 2's placement and gap data, and the room's realism (pacing at the true
close). **Proposed sequencing: build it after pass 2.**

## Scope
In-engine (`evt`) scenes of chapter 1, built to grow. Movies have no boxes and are skipped. Not in scope: reading the
box's text (OCR), the choice menu's content, the mod-side capture log (option B, rejected for now).

## Feasibility spike (2026-12-04, local, frames deleted)
Scene ch1-s002's preview (1080p60, 62 s), 15 frames scaled to 480x270 at times inside and outside lines, then 35
frames at 10 fps across one gap between two lines. Measures on grayscale, regions in fractions of the frame:
- **Box body** x 0.30-0.78, y 0.83-0.95 (right of the speaker portrait). Share of pixels with luma < 40:
  **0.64-0.91 inside** a box (12 frames), **0.00-0.18 outside** (3 frames: before line 1 and after the last line).
- **Name tab** x 0.27-0.48, y 0.765-0.80 (the white speaker label above the box). Share with luma > 200:
  **0.80-0.93 inside**, **0.00-0.03 outside**.
- **Top edge** (largest vertical luma step in a band x 0.30-0.78, y 0.78-0.86): 167-198 inside, 97-128 outside.
- **The gap:** the box went from open to closed between two 0.1 s samples (body diff 92 luma levels, one step), stayed
  closed 1.3 s (a camera cut happened at the close), and opened over about 0.3 s: the tab appears first (0.22, then
  1.00), the body darkens a frame later (0.08, 0.68, 0.86). The text share in the body rose 0.007 to 0.033 over
  0.5 s as the text types in. The button legend (bottom right) is on screen between the two boxes too, so it marks
  "dialogue mode", not "box open".
- **Not claimed:** the voice-to-box delta. The s002 preview was cut by hand before ADR 0056 (62.25 s against a
  62.58 s window), so its offset to source time is known only to ±0.3 s.
- **Cost:** decoding the 1080p60 preview with one thread took 9.7 s for 3,735 frames (~385 fps on the PC).

Verdict: the box is a fixed, high-contrast region with two independent signals (dark body, bright tab) and a sharp
close. Simple region statistics separate inside from outside by a wide margin; no template matching or model needed.

## Detector (`box-v1`)
- **Input:** the scene's slice of the 540p60 chapter proxy (ADR 0056: stream copy, 0.5 s keyframe grid, ~0.45 GB per
  hour: a 950 s proxy is 120 MB). ffmpeg decodes it to 320x180 grayscale raw frames on a pipe; numpy computes per frame:
  `body_dark`, `tab_bright`, `top_edge`, `text_share` (luma > 150 in the body) and `body_diff` (mean change from the
  previous frame).
- **Box predicate:** `body_dark ≥ 0.5 AND top_edge ≥ 150 AND frame not dark overall` (the band above the box,
  y 0.55-0.75, mean luma > 25), so a fade to black or letterbox bars never pass as a box. `tab_bright ≥ 0.5` is
  recorded per box (`tab: true|false`), not required: narration or system boxes may have no name tab.
- **Hysteresis:** a box opens at the first frame of 3 consecutive passing frames and closes at the first frame of 3
  consecutive failing ones. `open` = the first frame where the predicate holds (the box is readable); `close` = the
  first frame where it fails. A box shorter than 0.3 s is dropped as a flicker.
- **Back-to-back boxes:** if the box never closes between two lines, the text is replaced in place. A split is made
  where `body_diff` spikes and `text_share` falls near 0 and then rises (the type-in) inside one open run; both halves
  carry `split: true` (lower confidence). Unverified in the spike: no such pair was sampled.
- **Sample rate:** every frame (60 fps), so precision is one frame (16.7 ms). Napkin math for one chapter hour
  (216,000 frames): 540p has a quarter of 1080p's pixels, so ~1,200-1,500 fps on one PC core, assume half that on a
  homelab core: **~5-6 min of one core per chapter hour**; numpy on 320x180 frames is ~0.1 ms each, ~20 s per hour.
  The whole 22 h longplay is ~2 h on one core. Sparse sampling (10 fps) with a refining pass would save decode only if
  frames could be skipped, and H.264 P-frames cannot: not worth the complexity at this scale.
- **Calibration:** regions are fractions of a 16:9 frame. The job refuses another aspect ratio (`reason:
  aspect`). A source with another UI scale gets new regions under a new version (`box-v2`), never silently.

## Output
The worker's result (per scene, text-free, times in clip seconds):
`{version: "box-v1", fps, frames, clip_sha256, boxes: [{open, close, open_frame, close_frame, tab, split,
score}], skipped: [{from, to, reason}]}`; `score` is the predicate's mean margin over the box.

Locally, `fleet-segment boxes join` writes `<chapter>/boxes.json` beside `lines.json` (never inside it: the segmenter
rewrites `lines.json` on each run, and a separate file keeps reruns independent):
`{chapter, source_sha256, lines_sha256, version, lines: [{event, order, box_open, box_close, box: "detected" |
"split" | "estimated", reasons}], unmatched: [{scene, open, close}]}`. Times are source seconds (clip time +
`clip_start` from the job record). `lines_sha256` is the hash of the `lines.json` bytes it joined, so a reader ignores
a `boxes.json` left from another segmenter run.

## Matching boxes to lines
Per scene, both lists in time order:
1. **Voiced anchors.** A `lines.json` line takes the box whose interval holds its onset `t` (tolerance 0.3 s before
   `open`, the box's open animation). One box, one line. A line whose onset falls in no box gets `box: "estimated"`.
2. **Unvoiced lines.** Between two anchored lines, the unmatched boxes are compared with the table rows between them
   in `evt-timeline.jsonl` order (the `Msg_` commands of the event). Equal counts: assigned by order, reason
   `by-count`. Unequal (an untaken branch, a missed or extra box): left in `unmatched`, nothing guessed. This gives
   unvoiced lines a time for the first time (ADR 0055 calls them unplaced).
3. **Choices and menus.** The choice list is a different widget; it fails the predicate or is too short. The question
   box usually stays open under it and is one box. A pause, backlog or menu screen that passes the predicate shows up
   as an extra box with no line: it stays in `unmatched` and is reported.
4. **Movies** are not sent; their lines keep the voice estimate, which is right for them (nothing waits).
5. **Sanity check:** `box_close` must not come before the line's voice `end` minus 0.2 s; a violation is flagged
   `close-before-voice`.

## Validation
- **Ground truth:** a "mark boxes" mode on fleet-review's scene page (frame step exists, ADR 0056): keys mark the
  current frame as a box's open or close; saved to `<scene>/box-truth.json` (`[{open_frame, close_frame}]`, numbers
  only). About 40 boxes over 3 scenes, mixed speakers, one with a choice, one with an unvoiced line. About 20 minutes.
- **Score:** `fleet-segment boxes score` compares results with the truth files.
- **Targets:** recall ≥ 98% of truth boxes; no extra box matched to a line; close within 2 frames (33 ms) for ≥ 95%
  of boxes and within 100 ms for all; voiced lines with `box: "estimated"` ≤ 5% of the chapter.
- **Tests (when built):** synthetic frames (drawn rectangles, fades, black bars, a flicker, a back-to-back text swap)
  for the predicate and hysteresis; the matcher on hand-written lists. Real accuracy only from the truth files, as in
  ADR 0048. Mutation checks with `scripts/mutate.py`.

## The fleet job
- **Kind:** a new runner `boxes` in the worker package, `prompt_versions = {"box-v1"}`, model `boxdet` (no ML model;
  the name only lets the broker's claimability and result key work unchanged). The version covers the regions,
  thresholds and hysteresis: any change is `box-v2`.
- **Inputs and results:** one job per in-engine scene; input = the proxy slice, `data_class: footage`. Result key =
  hash(input sha256, `boxdet`, `box-v1`), so a rerun on the same clip is free and idempotent. A slice is ~3-30 MB,
  under the 200 MB footage cap. Footage inputs expire from S3 after 14 days (existing lifecycle).
- **Where it runs:** the homelab worker only. Footage goes only to the maintainer's backends: the homelab is the
  maintainer's own hardware, but its token has `open` clearance today (ADR 0036), so it needs `footage` added
  through `scripts/registry.ps1` (ADR 0058), a reviewed registry change. Volunteers never see these jobs. The PC
  could run it (`fleet-segment boxes run --local` for development) but does not in batches (ADR 0063).
- **What the worker needs:** ffmpeg (apt, in the `fleet_worker` Ansible role) and numpy (a worker extra `boxes`);
  no OpenCV, no GPU. The VM has 1 core and 1 GB: frames are streamed, memory stays under ~100 MB. The role's runner
  changes from `echo` to `boxes`, with a new worker release.
- **Commands (local):** `fleet-segment boxes enqueue` (slices from the proxy, or encodes a 540p slice from the
  source when the proxy is absent; writes `<scene>/box-jobs.json` with `clip_start`, the clip hash and the result
  key), `fleet-results fetch` (unchanged, ADR 0052) and `fleet-segment boxes join`.
- **Cost:** ~0.45 GB uploaded per chapter hour, ~10 GB for the longplay; S3 storage under $0.25 for 14 days;
  download to the homelab within AWS's free 100 GB a month of transfer out. Compute $0 (the homelab).

## How the room and pass 2 use it
- **Room:** reads `boxes.json` when its `lines_sha256` matches. "Wait at boxes" waits at `box_close` (the true
  advance) instead of the voice `end`. With "Automatic before the box", box N's description plays from box N-1's
  `box_close` and box N opens at its `box_open`, the real boundary. The on-demand default uses `box_open` for the cue
  and `box_close` for "the end of the box's dialogue". Lines with `box: "estimated"` fall back to the voice `end`
  and are marked on the page.
- **Pass 2:** the join's gap and placement use `box_close`/`box_open` when present; an estimated line raises a
  `box-estimated` flag. This adds two optional join input fields to ADR 0055's shared contract (golden files in both
  copies), which needs an amendment of 0055 when built.

## Failure modes
| Case | Effect | Handling |
|---|---|---|
| Fade to black, letterbox bars | Dark body without a box | Top-edge and "band above not dark" terms; fades are short |
| Box during a fade | Box dims, may drop below the threshold early | Hysteresis; close flagged if within 0.3 s of a scene fade |
| Overlays (video watermark, notifications, subtitles burned in) | Region partly covered | Regions avoid the corners; a stable overlay shows as a constant offset in `body_dark`, found in the score |
| Pause menu, backlog (Log), memorandum screens | Dark full-screen panels may pass | Extra box with no line, `unmatched`, reported |
| Choice box | Different widget | Fails the predicate or is too short; the question box stays one box |
| Back-to-back boxes, no close | Two lines in one run | Text-reset split, `split: true` |
| Recording in auto-advance | Close is the game's timer, not a press | Still the true close; nothing changes |
| Another resolution or aspect | Regions off | Fractions of a 16:9 frame; other aspects refused |
| Speaker portrait over the box's left end | Bright pixels in the body | Body region starts right of the portrait |

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Detect the box in the footage (A) | Mod-side capture log of box open/close (B) | Footage processing and a hand-set layout instead of the game's own events | The mod's PressWait hook (#1413) can log box events, or detection misses its targets |
| Build after pass 2 | Keep the voice estimate, on-demand only (never build) | Until built, the automatic setting and pass 2's gaps use voice ends that can fall mid-sentence | Never building: if the on-demand default is all players use and pass 2's gaps prove good enough |
| Region statistics in numpy | OpenCV template matching; a trained classifier; OCR | Hand-set thresholds per UI layout | A layout the statistics cannot separate |
| Every frame of the 540p proxy slice | 10 fps sampling with refinement; 1080p source | Decodes every frame (~5-6 min of a core per chapter hour) | Decoding becomes the batch's bottleneck |
| One footage job per scene on the homelab | Run on the PC (ADR 0063); one job per chapter; a cropped bottom band | ~0.45 GB upload per chapter hour; the homelab token needs footage clearance | The homelab is shared with anyone else, or uploads cost money |
| `boxes.json` joined by (event, order) | New fields in `lines.json` | One more file and a hash check | Every reader wants a single file |
| Fall back to the voice end, flagged | Refuse to pace or place without a detected box | Some lines keep mid-sentence ends | More than 5% of voiced lines fall back |
| Unvoiced lines placed only on equal counts | Best-effort alignment of every box | Some unvoiced lines stay unplaced | Unplaced unvoiced lines matter to players |

## Open questions for the maintainer
1. **Footage clearance for the homelab token:** widen the existing `homelab` token to `footage,open`, or add a second
   token? *Recommend widening it:* it is your own machine, and a second token on the same VM adds nothing revocable.
2. **Ground truth:** a mark mode in fleet-review, or marking frame numbers by hand in a player? *Recommend the review
   mode*: ~40 boxes over 3 scenes, reusable for chapter 2.
3. **Auto-advance:** the spike frames' button legend reads as if auto-advance was on in the recording. Was it? If so,
   the close is the game's timer, not a press. *Recommend checking two boxes by eye*; the design is unchanged.
4. **VM size:** keep 1 core (~5-6 min per chapter hour) or give the VM 2? *Recommend 1 core* until the full longplay
   runs.
5. **Unvoiced lines:** let `boxes.json` give unvoiced lines a time (equal counts only)? *Recommend yes*, flagged
   `by-count`, so the room can place their cue.
6. **Sequencing:** build after pass 2? *Recommend yes*: on demand is the default, so nothing waits on it.
