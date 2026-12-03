# Segmenter: scene borders from voice anchors, EVT timing and the picture

**Date:** 2026-12-03. **Status:** design approved by the maintainer in chat (2026-12-03); written spec awaiting
review. **ADR:** [0048](../../adr/0048-segmenter-voice-anchors-evt-timing-picture-snap.md) (Proposed).
**Issue:** metaphor-accessibility #1016 (align chapter 1's cutscene video to the script table).

## Why
The description pipeline needs each cutscene's start and end in the longplay video. Today they are cut by hand: the
maintainer finds a scene, `cut-scene.ps1` splits it into shots, and `fleet-review import-manifests` turns the shot
manifests into `borders.json`. Chapter 1's two scenes took several tries each (ch1-s002 took three). A prototype
(`locate_scene.py`, on the footage drive) showed that transcribing the audio and fuzzy-matching the script table's
lines finds a scene's rough place; it did not give exact borders. The segmenter makes that the first stage of the
pipeline and hands its guesses to fleet-review, where the maintainer confirms or corrects them (ADR 0046).

## Scope
In: chapter 1 (8 scenes: 4 EVT scenes with voiced lines, 4 movies with subtitles only), built as a real tool that can
run on later chapters once chapter 1's review score is known. Commands `fleet-segment calibrate` and
`fleet-segment run`; outputs `borders.json` (existing contract) and `lines.json`.
Out: the rest of the longplay (decided after chapter 1's review); scenes with no voice and no subtitles (approach C
below); shot detection for pass 1 (`cut-scene.ps1` keeps PySceneDetect); running in CI or the cloud.

## Inputs and outputs
- **Video:** the longplay file in `<data>` (the footage folder, never in the repo).
- **Script table** (`--table <dir>`): the mod repo's git-ignored export, `script-table.jsonl` (scene, order, source
  `evt`/`movie`, startFrame, text, voice) and `evt-timeline.jsonl` (scene, code, object, startFrame, duration, line).
  The segmenter reads the folder it is given; it never reads the mod repo itself.
- **Ground truth:** `<data>/<chapter>/borders.confirmed.json`, fleet-review's export of the borders the maintainer
  confirmed.
- **Out:** `<data>/<chapter>/borders.json` (the contract in the review app spec, section "The `borders.json`
  contract", with `producer: "segmenter@<commit>"`), `<data>/<chapter>/lines.json` (scene, line index, time, score;
  **no text**), `<data>/<chapter>/calibration.json`, and the transcript cache `<data>/transcript/`.

## Approaches considered
| | Approach | For | Against |
|---|---|---|---|
| **A (chosen)** | Voice anchors place each scene; EVT timing predicts its edges; the picture snaps them | Uses everything known; each border carries a readable reason; checkable against 2 confirmed scenes | Depends on calibrating the EVT frame rate and the voice delay |
| B | Voice anchors, then the nearest fade or cut before the first line and after the last | Simpler; no EVT timing | A scene has many cuts; "nearest" often lands inside the scene, which is how ch1-s002 went wrong twice. Kept as A's fallback |
| C | Detect every shot, classify gameplay vs cutscene by the HUD, label stretches by voice | Finds scenes with no voice | HUD templates and a visual classifier: the biggest build, for almost no unvoiced scenes in chapter 1 |

**What would make B or C win:** B, if calibration misses by more than 0.5 s (EVT timing is then no help). C, when a
later chapter has many silent scenes, or when the review score shows voice anchors misplace scenes.

## Architecture
A new package `segmenter/` (Python, uv, its own tests), like `review/`. It runs only on the maintainer's PC.

```
video ──► 1 transcribe ──► <data>/transcript/ (cached per 10-min chunk)
                                  │
script-table.jsonl ─────────► 2 align ──► line times + scores
evt-timeline.jsonl ──┐            │
video ──► 3 edges (windows around predicted borders only) ──► fades, black frames, hard cuts
                     └───────► 4 borders ──► borders.json, lines.json, a report of counts
```

1. **transcribe:** faster-whisper `small`, CPU, int8, VAD on, word timestamps, the prototype's settings. Each 10-minute
   chunk is cached under a key of the source's sha256, the model and the chunk start, so a rerun transcribes nothing.
2. **align:** one global, order-keeping alignment of the chapter's lines (story order) against the transcript's words:
   dynamic programming over fuzzy scores (difflib ratio on normalised text), so a line cannot jump to an earlier scene
   and a weakly matched scene is held in place by its neighbours. Movies align on their subtitle lines the same way.
   Output per line: a time (voice onset) and a score.
3. **edges:** ffmpeg's `blackdetect` (fades and black frames) and `scdet` (hard cuts), run only on windows around each
   predicted border. No new dependency.
4. **borders:** the rule below, per scene; writes the files atomically (temporary file, then rename).

## The border rule
**Calibration (`fleet-segment calibrate`):** on the confirmed scenes, fit the EVT frame rate (30 or 60) and the voice
delay (seconds from a line's EVT frame to its voice onset), and print the residual error per scene in milliseconds.
If neither frame rate predicts a confirmed start within 0.5 s, starts fall back to approach B and every scene is low
confidence; the command says so.

**Start** (EVT scenes) = the first text box's voice onset − (its EVT startFrame ÷ fps) − voice delay, then snapped
to the nearest black-frame end or hard cut within ±1 s. Before the first text box nothing waits for the player, so this
offset is fixed. The anchor is the scene's first text box only (unvoiced boxes count), and only when it is voiced and
aligned well; otherwise the start comes from the picture alone (approach B), with the reason "first line not heard
clearly". A later line would include the player's reading time and skew the delay.

**End** (EVT scenes): after the first text box the player's clicks stretch the scene (e01_007_001: 37 s of EVT time,
62 s of video), so the end is searched, not predicted. Window: from the last line's last word to that word + the EVT
tail after the last line (frames ÷ fps) + 4 s. A fade-out (EVT `Fd__` near the end plus `blackdetect`) wins;
otherwise the first hard cut after the tail; no edge in the window → low confidence.

**Movies:** the black frames or cuts around the first and last subtitle lines, windows of ±3 s.

**Scene not found by voice:** still written, placed in the gap between its neighbours, low confidence, reason "not
found by voice".

**Confidence:** `high` only if ≥ 60% of the scene's lines aligned with a score ≥ 0.6, the start snapped, and the end
is a fade. Anything else is `low`, with one reason per failed condition, e.g. "end: no fade within 4 s; took the cut
at +1.20 s". `reasons` also records how each border was made, e.g. "start = first line − 2.40 s (EVT), snapped
−0.07 s to a hard cut".

## Commands
- `fleet-segment calibrate --data <data> --chapter ch1 --table <dir>` → `calibration.json`; prints errors in ms.
- `fleet-segment run --data <data> --chapter ch1 --source <video> --table <dir> [--from SECONDS]` → transcribes from
  `--from` (default 0) chunk by chunk until the chapter's last scene has aligned lines and one more chunk is done (the
  prototype's stop rule), then aligns, finds edges and writes the outputs. Prints counts and seconds only: scenes
  placed, high/low, lines aligned, minutes transcribed, runtime.
- Missing or malformed input → exit 2 with one sentence (the review app's style). Without `calibration.json`, `run`
  refuses and says to run `calibrate`.

## Explaining a border (data for two views)
Each scene in `borders.json` gains an optional `explain` object next to the human-readable `reasons`:
`{"start": {"anchor": 812.40, "offset": -2.40, "delay": 0.12, "predicted": 809.88, "snapped": 809.81, "edge": "cut"},
"end": {"from": 838.10, "to": 845.30, "edge": "fade", "at": 841.58}}` (seconds; `edge` is `fade`, `cut` or
`none`). fleet-review ignores unknown fields today, so the contract stays compatible.
- `fleet-segment run --plot` writes `<data>/<chapter>/alignment.svg`: line index (story order) against video time,
  one dot per aligned line, scene bands and borders. A local debug view; no text, so the made-up-data version can go
  to the portfolio.
- A later fleet-review change (its own small design) draws `explain` on the scene page: anchor, offset arrow,
  search window, snap.

## Reruns and fleet-review
Each scene's `based_on` hash covers only that scene's entry in `borders.json`, not the producer or the file. A rerun
that gives the same borders leaves the maintainer's confirmations valid; only scenes whose borders changed become
**stale** and return to the review queue. The segmenter never reads or writes the corrections log.

## Privacy
Transcripts and line times are derived from copyrighted footage: they stay in `<data>`. `lines.json` holds IDs,
indexes and times, no text. The commands print counts and seconds, never words. Tests use invented lines and a
synthetic clip. Nothing is uploaded.

## Testing
- **align:** invented lines against synthetic transcripts with missing lines, extra chatter, a line repeated in two
  scenes, words split across segments. Checks: order kept, each line in its scene, missing lines reported.
- **edges:** an ffmpeg-made clip with fades and hard cuts at known frames; each edge found within 1 frame; an edge
  outside the window not found.
- **borders:** a fixture EVT timeline. Start = onset − offset − delay, snapped; the end prefers a fade over a cut; each
  low-confidence condition gives its reason; a scene not found is placed between its neighbours.
- **calibrate:** recovers a known fps and delay from fixture scenes; the 0.5 s fallback triggers.
- **reruns:** the same borders keep the same per-scene hash; a moved border changes only its scene's hash.
- **Mutation checks** (`scripts/mutate.py`) on each rule; every test fails without its rule.

**Acceptance** (maintainer's PC, numbers only):
1. `calibrate` on ch1-s001 and ch1-s002: frame-rate error and voice delay.
2. `run` on chapter 1: all 8 scenes placed in story order; ch1-s001 and ch1-s002 within ±2 frames of the confirmed
   borders.
3. The maintainer reviews chapter 1 in fleet-review. **The review score:** scenes confirmed as they are, nudged (and
   by how much), moved a lot.

**Learning log numbers:** transcription speed (seconds per audio hour on this CPU), total runtime, the review score.

## Trade-offs
| Decision | Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|---|
| Scope | Chapter 1, built to grow | A throwaway spike; the whole longplay now | No proof it scales until chapter 2 | Chapter 1's review score is known |
| Method | A: voice + EVT + picture | B: picture only; C: HUD classifier | Needs calibration; silent scenes unsupported | Calibration misses > 0.5 s (B); many silent scenes (C) |
| Home | New `segmenter/` package | Inside `review/`; loose scripts | One more package to test and audit | Never: the review app should not carry a speech model |
| Speech-to-text | faster-whisper `small`, CPU int8 | `large-v3`; the fleet's CUDA GPUs | Accuracy on names and over music. Large is several times slower; faster-whisper has no ROCm build, so the RX 9070 cannot run it and a GPU means Colab | Alignment scores on chapter 1 come out low |
| Alignment | One global, order-keeping pass per chapter | The prototype's per-scene search | No early stop per scene: the chapter's audio is transcribed first (once, cached) | Never at chapter size (about 120 lines × 2,000 segments) |
| Edges | ffmpeg `blackdetect`/`scdet` in windows | PySceneDetect over the whole video | Less tunable than `detect-adaptive`; may disagree with `cut-scene.ps1` by a frame | Snapped borders and shot cuts disagree |
| `lines.json` | IDs and times, no text | Store the matched words | Checking an alignment means opening the transcript on the PC | Never: footage-derived text stays local |
| Start | EVT-predicted, then snapped | Nearest edge before the first line | Depends on fps and voice-delay calibration | Calibration misses > 0.5 s |
| End | Searched window, fade preferred | A predicted end | More low-confidence ends: player timing is unknowable | Many ends land in the queue |
| Snap windows | ±1 s start, +4 s end | Wider windows | A fade just outside is missed and the border flagged | Flagged ends often sit just past the window |
| Thresholds | Fitted on 2 confirmed scenes | A labelled set first | Overfitting risk: two examples cannot validate thresholds | After chapter 1's review: re-fit on every confirmed scene |
| Confidence | Two levels, as fleet-review uses | A numeric score | Less nuance; anything not `high` is queued | The queue floods with near-misses |
| Ground truth | Confirmed borders via `calibrate` | A hand-labelled set up front | Early calibration rests on 2 scenes | — (improves with each review) |
| Stopping | Last scene's lines + one chunk | Whole video; a required `--to` | A scene later than expected shows only as missing lines | Chapters overlap in the longplay |
| Not found | Placed between neighbours, flagged | Left out | A guessed position can mislead; its reason says so | It happens often |
| Reruns | Per-scene hashes | Invalidate all on rerun | Trusts an unchanged entry to mean an unchanged decision | — |
| Test data | Synthetic only | Real footage in tests | Tests cannot prove real accuracy | — (footage cannot enter tests or CI) |
| Pass mark | ±2 frames on 2 scenes, then the review score | A fixed accuracy target | No pass/fail number before the first run | After chapter 1: set a target from the score |
| Explain data | Structured `explain` beside text `reasons` | Parse the reason strings | A second field to keep in step with `reasons` | — |
| Alignment plot | SVG written by `--plot` | An interactive page | No zoom or hover; one static image per run | Debugging needs per-line detail |
| Where it runs | The maintainer's PC | Also CI | CI never sees real alignment | — |
