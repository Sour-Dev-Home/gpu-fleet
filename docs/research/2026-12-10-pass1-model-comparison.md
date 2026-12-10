# Which model should describe the action? Every try, measured (2026-12-09 to 2026-12-10)

**Status:** evidence for a decision the maintainer has not made yet. A pipeline change gets its own ADR.

**The question:** pass 1 writes notes on what each shot shows, and pass 2 writes the audio description from them. The
notes described poses and missed what *happens*: a creature lunging, a mouth opening, a fairy landing. This page sets out
everything tried to close that gap, the research behind each try, the numbers, and the conclusion.

## How everything was measured

- **Footage:** chapter 1 cutscenes of the game, cut into shots by the existing pipeline. Frames and descriptions stay
  on the maintainer's machines. This page holds only numbers, methods and kinds of error.
- **Two answer keys:**
  - **Small key (2026-12-09):** 24 events in 19 shots from four scenes, built by hand from 8 fps contact sheets. With
    so few events, a difference under 3 events is noise.
  - **Large key (2026-12-10):** a one-off Gemini run (ADR 0103) proposed 264 events for chapter 1. The maintainer
    checked 205 of them against the video, marking each *true*, *fix* (real, but worded wrong), *false* (not in the
    video) or *skip* (subtitles). That leaves 150 real events in three scenes. The *action subset* (two scenes: 40
    shots, 64 real events, 6 of them fast actions) is where every later try was compared.
- **Scoring:** an event counts as caught, partial (half) or missed. **Recall** is the share caught. *Strict* counts
  only full catches. A **false claim** is a statement the key contradicts: an event marked false, "stands still" over
  real movement, or a wrong direction or state. Appearance details were not checked, so false claims are a lower
  bound.
- **Statistics:**
  - 95% Wilson intervals on recall.
  - Head-to-head comparisons on the *same* events: a paired bootstrap (10,000 resamples) and a sign test on the
    events where the two differ.
- **Blind judging for the final comparison:** the outputs of five versions were relabelled X, Y, Z, W (the mapping
  was kept out of the judge's reach). One judge scored them all with the same rules and recorded every judgement call.
- **Caveats:**
  - The large key grew from Gemini's proposals, so Gemini cannot be scored fairly on it. An event nobody proposed is
    invisible to it.
  - The judge was a Claude model. Blinding hides the labels, but a judge may still prefer prose in its own style.

## The scoreboard

**Final, blind-judged** (action subset: 64 real events, 40 shots, the same 220 frames for every version):

| Version | Runs where | Recall (95% CI) | Strict | Fast (of 6) | False claims | Cost per chapter |
|---|---|---|---|---|---|---|
| C: local Qwen3-VL 8B, prompt C | RX 9070 | 56% (44-68) | 38% | 2.5 | 12 | $0, ~33 min GPU |
| Claude Haiku 5.5 | API | 67% (55-77) | 50% | 2.0 | 8 | ~$0.17 ($0.09 batch) |
| Claude Sonnet 5.5 | API | 75% (63-84) | 67% | 4.5 | **1** | ~$3.40 ($1.70 batch) |
| Claude Opus 5.5 | API | **83%** (72-90) | **77%** | 4.5 | 3 | ~$6.80 ($3.40 batch) |

Head to head (same events):

| Pair | Wins each way | Recall difference (95% CI) | Sign test p |
|---|---|---|---|
| Opus vs C | 29 to 5 | +27 points | 0.00004 |
| Sonnet vs C | 26 to 9 | +19 (+9 to +29) | 0.006 |
| Haiku vs C | 14 to 5 | +11 (+2 to +20) | 0.064 |
| Opus vs Sonnet | 10 to 2 | +8 (+1 to +16) | 0.039, but 5 of Opus's 10 wins are one shot |
| Opus vs Haiku | 22 to 4 | +16 (+7 to +24) | 0.0005 |

**Every local try** (the same subset, judged by hand with the same rules before blinding; C scored 59% here and 56%
blind, so the hand judging ran about 3 points kinder):

| Try | Recall | Fast (of 6) | False claims | s/shot | vs C |
|---|---|---|---|---|---|
| A: pass 1 as shipped | 45% | 1 | 9 | 6.8 | worse (p=0.02) |
| C: plain-prose "what happens" prompt | 59% | 2.5 | 9 | 10.4 | baseline |
| E3: C plus two worked examples | 58% | 3 | 8 | 9.2 | same |
| E1: "what changed?" for every frame pair | 31% | 1 | 2 | 25.0 | worse (p<0.001) |
| E2: the 8B proposes events, then confirms them | 61% | 3 | 5 | 38.0 | same |
| 2b: Gemini proposes, the 8B confirms | 75% | 4 | 1 of 3 | 9.4 | better (p=0.003)\* |
| E5: native video, llama.cpp (9 frames) | 41% | 2.5 | 16 | 8.8 | worse (p=0.001) |
| E6: native video, llama.cpp (4-8 fps) | 45% | 3 | 13 | 12.0 | worse (p=0.007) |
| E7: native video, transformers bf16 (4 fps) | 52% | 3 | 12 | 78.9 | same (p=0.31) |
| E4: sound tags as an event finder | 8% relevant | 2 | n/a | CPU | no value |

\* 2b's recall is capped by Gemini's proposals and uses the key's own corrected wording, so it overstates what a real
pipeline would get.

On all 150 events of the large key: A 41%, C 58%, 2b 72%. Every difference was significant.

## Every try, why it was tried, what happened

### Round 1: prompt, frames and data (small key, then the large key)

- **A: pass 1 as shipped.** One frame every 2 s (2-8 a shot), a structured JSON record of setting, people, actions
  and camera. *Why:* the original design wanted fields pass 2 could merge. *Result:* 56% on the small
  key, 41% on the large one. The fields pull the model towards describing people's states, not events.
- **B: motion-picked frames, with "events" and "creatures" lists.** *Inspired by* keyframe selection: sample where
  the picture changes, not on a clock. *Result:* 63%, 6 false claims. The model ignored the new lists, and in
  cutscenes the camera moves all the time, so motion peaks rarely mark the moments.
- **C: a plain "describe what happens, in order" prompt, with the story bible's cast list.** *Inspired by* the
  audio-description literature: describe events in order, in the present tense. *Result:* 73% on the small key, but
  the pasted cast list put looks onto the wrong person. **C without the bible** kept most of the recall (63%) with no
  wrong-person claims, so prompt C ships without it (the pass1-v3 plan).
- **D: one targeted question per motion peak.** *Result:* A plus 1 event, 3 more false claims. The peaks miss the
  moments, for the same camera-motion reason as B.
- **Oracle frames:** hand-picked frames of the four missed fast events, asked open and as yes/no. *Why:* to split "the
  model can't see it" from "the frames don't show it". *Result:* open questions got 0 of 4, yes/no got 15 of 16 right.
  **The 8B can confirm an event but can't produce it.** This finding shaped everything after.
- **Self-verify: the 8B checks C's own claims.** *Inspired by* chain-of-verification (Dhuliawala et al., 2023).
  *Result:* it passed 7 of 13 false claims. A model shares the blind spots of its own claims.
- **2b: propose, then confirm.** Candidates come from another source (Gemini). The 8B answers yes/no on each.
  *Result:* the best local shape, 72-75%, and the only one that recovered fast events. But it needs a proposer the 8B
  is not, and there is none for later chapters.
- **Sound cues** (audio onsets outside speech) and **motion compensated for the camera**, as event finders. *Result:*
  2 of 4 fast events cued, the same as chance. Onsets run at about 4 a second, and the narration masks them.
- **Dense 360p frames plus context shots** (12-16 frames, "Shot N" labels). *Result:* +0.5 event for 5.7 times the
  time; 3 of 19 outputs looped.
- **Two-run agreement.** *Inspired by* self-consistency (Wang et al., 2022). *Result:* false claims fell 27%, but
  recall fell 14%. The errors that survive are the blind spots both runs share.
- **A bigger local model: Qwen3-VL 30B-A3B** (a mixture of experts, partly on the CPU). *Result:* 58%, 12 false claims,
  56 s a shot. It was the first local run to catch a mouth opening, but it was worse on close-ups.
- **Gemini 3.5 Flash on Vertex AI**, a video with its sound at 4 fps. *Why:* to set an upper bound. *Result:* 79% on
  the small key with 1 false claim, at about $1 a chapter. It is the source of the large key (ADR 0103: once, before
  the credits expire).
- **Benchmarks agreed with the failures.** FAVOR-Bench (2025) puts 7-8B models at 35-44% on fine motion and the best
  models at about 50%.

### Round 2: four more local ideas (action subset)

- **E3: few-shot.** Two worked examples of event-rich prose before the frames. *Inspired by* in-context learning
  (Brown et al., 2020). *Result:* the style changed (it stated times) but not the content: 58% against C's 59%.
- **E1: "what changed between these two frames?"** for every pair of frames at 4 fps. *Why:* the oracle test showed
  the 8B is good at narrow questions. *Result:* 31%. It misses every *state* (nothing changes, so it says nothing),
  steps over blinks on a 0.25 s grid, and answers without saying who. It is useful only as a flag for the scene editor.
- **E2: the 8B proposes widely, then confirms its own proposals.** It is 2b's shape with the 8B as its own proposer.
  *Result:* 61%, no different from C. It confirmed 83% of its own proposals. **Self-confirmation adds no information
  the proposer lacked.**
- **E4: sound events as a proposer.** An Audio Spectrogram Transformer (Gong et al., 2021) tagged the soundtrack
  against AudioSet's classes. *Result:* only 8% of events had a relevant tag nearby. The tags were mostly speech leaking
  through as "gasp" or "throat clearing". The music and voice bed hides footsteps and impacts.

### Round 3: native video (action subset)

- **E5, E6, E7: Qwen3-VL fed a video, not separate frames.** *Inspired by* Qwen3-VL's video training: time-aware
  position encoding (interleaved MRoPE) and text timestamps.
  - **E5, llama.cpp at 9 frames:** 41%. llama.cpp hard-codes 2 fps for Qwen3-VL. The `-itsscale` trick stretched the
    clip's clock to get past it.
  - **E6, llama.cpp at 4-8 fps:** 45%.
  - **E7, transformers in bf16** on PyTorch for ROCm on Windows (partly offloaded to the CPU), at 4 fps: 52%, at 79 s
    a shot (about 4 hours a chapter).
  - **Result:** more frames helped a little each time, but none passed C. At 4 fps the model still wrote "remains
    still" over blinks and head turns. **The errors are the model's, not the frame rate's.**
- **Tarsier2-7B**, the leader on the DREAM-1K fine-action benchmark: not tried. Its weights are gated behind a Hugging
  Face login.

### Round 4: frontier models on the same frames (blind)

- **Claude Opus, Sonnet and Haiku 5.5** were each given C's exact 220 frames and C's exact instruction, one shot at a
  time, with no other context. *Why:* every local try pointed at the model as the limit, so this tested that directly
  by holding the input fixed. It was a one-off experiment approved by the maintainer.
- **Result:**
  - All three beat the local 8B. Opus reached 83% with 3 false claims; Sonnet 75% with 1; Haiku 67% with 8.
  - Sonnet and Opus caught 4.5 of the 6 fast actions, where C caught 2.5.
- **Their remaining misses:**
  - Sub-second beats (blinks, a quick glance) that fall between the sampled frames.
  - Repeated mouth movements, which the models summarise as one action.
  - Haiku narrates frame by frame, so fast beats come out as states, and it repeats some of the 8B's misreads.

## Conclusion

1. **The gap is the model, not the input.** With the same frames and the same instruction, the local 8B scored 56% and
   Claude Opus 83%. Changing the frames (motion picks, dense, native video at 4-8 fps), adding data (cast list, sound
   tags, examples) or adding checks (self-verify, two runs) never moved the 8B past prompt C. Only an outside proposer
   did (2b).
2. **The best local setup is prompt C on motion-picked frames:** 56-59% at $0 and about 33 GPU minutes a chapter. It
   is already planned as pass1-v3. Fast actions go to the scene editor as "needs a human" flags.
3. **If a paid API is acceptable,** Sonnet 5.5 is the measured best value. It catches 19 points more than C with the
   fewest false claims (1), for about $1.70 a chapter through the Batch API. Opus adds about 8 points, not reliably
   separable from Sonnet here, for twice the price. Haiku is nearly free but makes 8 false claims.
4. **What decides it is policy, not money.**
   - The project's standing rules are $0 compute and copyrighted footage only on the maintainer's own backends.
   - A paid API breaks both: footage frames would leave the maintainer's machines for a third party, at a few
     dollars per chapter.
   - Either way the choice gets its own ADR. The numbers above are the evidence for it.

## Reproducing

The scripts, judgements and blinding map are in the maintainer's private working folder, because they quote derived
text. The method above is enough to rerun the comparison on any footage and key.
