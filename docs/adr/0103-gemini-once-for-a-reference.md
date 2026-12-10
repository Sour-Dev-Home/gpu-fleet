# 0103. Gemini on Vertex AI runs once, before the credits expire, to build a reference; the pipeline stays local

**Status:** Accepted (the maintainer, 2026-12-09: "use gemini once before the 25th. keep working on the local pipeline")
**Date:** 2026-12-09
**Builds on:** ADR 0082 (frames go only to local model hosts unless a run says otherwise), the data-class rule in
`CLAUDE.md`, and the plan `docs/superpowers/plans/2026-12-09-event-description-pipeline.md`.

## Context
Experiments on 19 shots in chapter 1, scored against a 24-event answer key:
- **The local 8B model** (pass 1 today) caught 56% of events and missed every fast action. Asked yes/no about an
  action, it recognises most of them, but it doesn't come up with them when describing.
- **Gemini 3.5 Flash on Vertex AI**, given each shot as video with sound at 4 fps, caught 79% with 1 false claim. It
  caught two of the four fast actions, for about $0.006 a shot. All four test runs together cost $0.24, from the
  Google Cloud credits.
- **The credits expire on 2026-12-25;** after that, Google Cloud bills the card.

Two standing decisions argue against Gemini in the steady state: compute is $0, and no paid frontier API. The
footage would also leave the maintainer's machines for Google's model, inside the maintainer's own project.

## Decision
- **Gemini runs once, before 2026-12-25,** on chapter 1's movie shots. It produces:
  - a **reference description** per shot (video with sound, 4 fps);
  - **candidate events** for a larger answer key (about 60 events), which the maintainer corrects by hand.
- **The output is evaluation data,** not pipeline output. It stays with the experiment files, outside the repo, like
  all derived text. It feeds the propose-then-confirm test (plan test 2b), where the local model confirms candidates
  against the frames.
- **The pipeline itself stays local:** pass 1 and pass 2 run on the maintainer's GPU at $0.
- **The run has a hard cap:** it stops before $5. Billing → Reports is checked afterwards to confirm the charge went
  to credits.

## Consequences
- **Local changes are judged against a better yardstick:** about 60 hand-checked events, not 24, and a strong
  reference for every chapter 1 shot.
- **Chapter 1's footage has been sent to Vertex AI once,** in the maintainer's project. Later chapters aren't sent
  unless a new ADR says so.
- **Nothing in pass 1 or pass 2 depends on Gemini;** losing access after the 25th breaks nothing.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Gemini once, as a reference | Gemini in the pipeline (79% vs 56%) | The better recall in the steady state | The local pipeline can't get near the reference, and a recurring cost is acceptable |
| Gemini once | No Gemini at all | A strong reference and a larger answer key, so close calls between local variants would be guesses | n/a |
| Chapter 1 only | Every chapter now | References for later chapters | The answer key needs scenes from later chapters |
| Cap at $5 | No cap | Nothing; the expected cost is about $1-2 | A run needs more |

## Alternatives considered
- **A paid third-party describer** (a web service reselling Gemini): footage would go to a third party, so it breaks
  the data-class rule.
- **A larger local model on Kaggle:** ruled out by the maintainer.
