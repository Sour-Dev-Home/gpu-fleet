# Event-level description pipeline: test plan and adoption path

**Status:** draft for the maintainer (2026-12-09). No pipeline change is approved yet; each adopted step gets its own
ADR (Proposed until approved).

**Goal:** descriptions that catch what happens in a shot (events, creatures, who does what), not only poses, without
more false claims, at $0 steady-state compute.

## Why (what we measured)

The 2026-12-09 spike: 19 shots in four chapter 1 scenes, scored against a hand-made answer key of 24 events.

| Version | Events | False claims | s/shot |
|---|---|---|---|
| A: today's pass 1 (pass1-v2, 1 frame per 2 s) | 56% | 2 | 6.5 |
| B: motion-picked timed frames, events and creatures lists | 63% | 6 | 9.7 |
| C: generic "what happens" prompt + bible cast list | 73% | 7 | 6.6 |
| D: one targeted question per motion peak | A + 1 event | +3 | +3.1 |
| E: Gemini 3.5 Flash on Vertex AI, video with audio at 4 fps | 79% | 1 | API, ~$0.006/shot |

- Every version missed the four fast events: a mouth opening, claws reaching, a character pulled away, a slash.
- Motion peaks don't mark them, because the camera moves throughout.
- With a frame of the action in hand, the 8B model still described poses.
- Fine-motion benchmarks agree: FAVOR-Bench (2025) puts 7-8B models at 35-44% and the best models at about 50%.

So the design catches widely, verifies each claim, and sends what's left to the scene editor.

## Target design (from the research report)

| Step | What | Signal carried forward |
|---|---|---|
| 0a cue track (CPU) | Audio onsets outside the script's speech; motion after removing camera movement | `cues[]` (t, kind, strength) |
| 0b event data | Who is on stage (ADR 0076/0097) | ground truth where it exists |
| 1a pass 1 | Unchanged | structured notes |
| 1b event pass | C's prompt without the bible; 12-16 deduplicated frames at about 360p, bunched at cues; "Shot N" context | `claims[]` with times and frames |
| 1c verify | One yes/no/unsure question per claim, frames at full size. Test 2: the verifier must not share the generator's blind spots, so the claims it checks come from a different source (test 2b) | verdict per claim |
| 1d coverage (code) | A strong cue with no verified claim | `uncovered_cues[]` |
| 2 pass 2 | Entries cite verified claims; names bound by code | `evidence`, `confidence` |
| 2v pass2rules | Evidence present; no entry built on a rejected claim; an uncovered cue in a gap gives `needs-human` | problems |
| 3 scene editor | Opens on `needs-human` spans first, with slow playback | final entries |

Estimated cost: about 9-13 GPU-hours per footage hour on the RX 9070, against about 3 today. That is an estimate,
not a measurement.

## Tests, in order, with decision gates

Every test runs against the answer key, in the job's scratch folder (no repo change). With 24 events, a difference
under 3 events is noise. Each configuration runs twice.

| # | Test | GPU | Adopt if | Drop if |
|---|---|---|---|---|
| 1 | **Oracle frames:** hand-picked frames of the 4 missed events; open and yes/no questions to the 8B (**done 2026-12-09**) | 103 s | n/a: it tells us whether the problem is the model or the sampling | **Result: the model.** Open form: 0 of 4 fast events fully right, with the frames in hand. But yes/no: 15 of 16 right, including 3 of 4 fast events, and all 8 false statements rejected. |
| 2 | **Verify C's claims with the same 8B** (1c alone) (**done 2026-12-09**) | 251 s | False claims drop to 2 or fewer, and recall stays at 70% or more | **Failed, narrowly.** It passed 7 of 13 false claims (it shares C's blind spots), killed no true event, and costs about 0.4 s per claim after the first. |
| 2b | **Propose, then confirm.** Candidate events come from somewhere other than the 8B's free description (sound cues, motion, the event data, Gemini's draft, or a second model). The 8B answers yes/no on each. | ~15 min | The fast events are confirmed and the false candidates rejected, at test 1's yes/no accuracy | Candidates miss the events (back to test 4), or yes/no accuracy collapses without hand-picked frames  **Done: partial.** 69%; every proposed fast event confirmed (mouth, slash, claws half); nothing proposed the pull; 5 of 20 false candidates accepted (shared blind spots). |
| 3 | **C without the bible** | ~5 min | Recall within 1 event of C, with no wrong-person claims | Recall falls to A's level (identity marks move up)  **Done: pass.** 63% vs 67%, no wrong-person claims, fewer false claims (9 vs 13). |
| 4 | **Cue coverage** (no model): does an audio onset or camera-compensated motion peak fall within 0.5 s of each key event? | 0 | 70% or more of the fast events have a cue | under 50% (flag by shot type instead)  **Done: fail.** 2 of 4 fast events cued, the same as chance; audio onsets ~4/s and masked by narration. Keep motion only as a "needs-human" hint. |
| 5 | **Dense 360p sampling + context shots + "Shot N" labels** | ~15 min | 2 or more events over C, with false claims not rising | fast-event recall unchanged  **Done: fail.** +0.5 event for 5.7x the time; needs num_ctx 32768; 3 of 19 outputs looped. |
| 6 | **Qwen3-VL 30B-A3B for 1b** (partial offload; also ADR 0068's pending spike) | ~45 min | 2 or more events over the 8B, at no more than twice the time | otherwise  **Done: fail.** 58%, 12 false claims, 56 s/shot (19.6 GB, 15 GB on the GPU); first local run to catch the mouth opening. |
| 7 | **Gemini 3.5 on Vertex**, per shot with audio, 1 and 4 fps (**done 2026-12-09**, $0.24 for four runs) | cloud | Sets the upper bound: **3.5 Flash at 4 fps caught 79% of events with 1 false claim** (Flash-Lite at 4 fps: 73%, 4 false claims). It caught the mouth opening and the slash; no run caught the pull. About $1.05 (Flash) or $0.22 (Flash-Lite) per chapter 1 pass. | It is within 2 events of the local pipeline (cloud adds nothing) |
| 7b | **Oxford's animated-character AD code** (public, 2025): does it run on the RX 9070 under Windows, or on free Colab? (**done 2026-12-09**) | 0 | It runs: test 10 becomes adaptation, not a build | **Result: CPU works, measured.** OWLv2-large about 12 s a frame, DINOv2 0.12 s; about 1-3 min a shot with SAM 2 (estimated). Colab T4 should run it. ROCm on Windows is listed for the RX 9070 but untested for SAM 2. The visual path has no hard CUDA calls. **The repo shows no license,** so we reimplement the method from the paper with our own code rather than vendoring theirs. |
| 8 | **Two-run agreement** on 1b | ~15 min | Agreed claims clearly more precise | otherwise  **Done: fail.** Agreement cut false claims 27% but recall 14%. |
| 9 | **Grow the answer key** from 24 to about 60 events (Gemini drafts, the maintainer corrects) | cloud, cents | Needed before trusting differences of 1-3 events | n/a |
| 10 | **Identity marks** (OWLv2 + SAM 2 + DINOv2, neutral P1/P2 tags) | 1-2 days of work | Wrong-person errors near zero | the tracker fails on stylised creatures, or the tools don't run on ROCm under Windows |

Gates:
- **After tests 1-4:** decide whether a cue track and a verify pass are worth building. Steps 0a, 1c and 1d each
  get an ADR.
- **After tests 5-8:** fix the frame budget and the model for 1b, then write one ADR for pass1-v3 and the claim format.
- **Test 9** runs before any close call (under 3 events) is decided. Test 10 is optional, and supersedes part of ADR
  0079's scope if adopted.

## Build order once the gates pass

1. The cue track (CPU) and coverage check, with their own tests, behind a flag.
2. 1b and 1c as new pass 1 steps writing `claims.json` per shot (a new schema, with golden files shared by the worker
   and the review app).
3. Pass 2 reads claims, cites evidence and emits `needs-human`; pass2rules checks it.
4. The scene editor lists `needs-human` spans first, with slow playback.
5. Re-run chapter 1, then compare against the answer key and the time per footage hour.

## Open questions for the maintainer

- Does Vertex AI in your own project count as "your own backend" for footage, in the steady state? Today it is
  approved only as an experiment.
- Is about 3-4x today's GPU time per footage hour acceptable for the gain? The standing rule says quality first;
  the numbers come from tests 5-8.
- Do the fast events go to you as `needs-human` flags, even after the pipeline improves? The benchmarks suggest about
  half of them will.

## Where the tests leave us (2026-12-09)

- **Propose, then confirm** is the only local shape that recovered fast events. It needs a proposer other than the
  8B: for chapter 1 that is Gemini's one-off reference (ADR 0103). For later chapters there is no proposer yet.
- **Dropped:** the bible in the event pass, the cue track as an event finder, dense frames, two-run agreement, and
  the 30B-A3B model.
- **Kept for the build:**
  - C's prompt without the bible as an optional event pass;
  - motion as a cheap "needs-human" hint for the editor;
  - a repetition guard on long image prompts.
- **Next, gated on the maintainer:** correct `candidates.csv` (264 Gemini events) into the larger answer key
  (test 9). Then re-score A, C without the bible, and 2b on it before any build ADR.
