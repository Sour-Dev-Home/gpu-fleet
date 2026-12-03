# 0040. The final pass 1 prompt is a new version, pass1-v2

**Status:** Accepted (maintainer, 2026-12-01; decisions Q163, Q164)
**Date:** 2026-12-01
**Builds on:** [0039](0039-pass-1-footage-jobs.md) (pass 1 jobs; the prompt version is part of the result key; Q160, the
guides come first).

## Context
ADR 0039 shipped the pass 1 prompt as a draft under `pass1-v1`, to be finished once the Metaphor repository held the
audio description guides and a checklist citing them (Q160). That checklist merged (Metaphor #1299, PR #1300, commit
`c9f36b16`): 13 rules cited to Netflix, DCMP and ACB; Ofcom's guidance could not be fetched, so no rule rests on it.
Worker 0.0.3, already released, contains the draft as `pass1-v1`. No `pass1-v1` job has run on the live broker.

## Decision
- **A new version, not an edit (Q163).** The final prompt is `pass1-v2`, and the runner implements only `pass1-v2`; the
  v1 prompt and schema files are removed. A worker declares the prompt versions it runs in `/lease`, so a 0.0.3 worker
  (v1 only) can never claim a v2 job, and v1 output can never sit under a v2 result key. Worker 0.0.4 carries v2.
  Sampling and the schema's fields are unchanged.
- **Which checklist rules apply to pass 1.** Pass 1 sees the silent frames of one shot, so it takes the visual rules:
  present tense and third person (rule 3), what is seen and not what it means (4), time of day, weather and lighting
  in `setting` (8), a short descriptor instead of a pronoun when more than one person is on screen (10), an altered
  image described literally and never called a flashback or dream (11), the general term for anything it cannot
  identify (12), and the camera kept as raw data (13). For rule 4 the prompt asks for the expression or posture and
  forbids naming the emotion. The rules about sound, dialogue, music, silence and naming
  (1, 2, 5, 6, 7, 9 and the naming disagreement) belong to pass 2.
- **Identity (Q164).** People are described by visible traits: apparent age, build, skin tone, hair, clothing, colours
  and marks. Race and ethnicity are never stated. Gender only as "appears to be a man" or "appears to be a woman" when it
  is visually clear, otherwise "person" (checklist rule 12; Netflix §1.2 Who, DCMP Characters/People).
- The prompt file's header names the checklist and its commit; the header is not sent to the model.

## Consequences
- A v1 job enqueued by mistake shows as unclaimable once only 0.0.4 workers run, instead of being answered with the
  draft. The runbook says both footage workers need 0.0.4 or later.
- Releasing 0.0.4 is a tag push by the maintainer (the `worker-v*` ruleset), then a new `WHEEL_SHA256` for the notebook.
- Measured on the PC (a synthetic 18 s 720p clip): the 2577-character prompt gave a valid v2 answer from 8 frames in
  26.4 s cold and 7.1 s on the repeat, inside `num_ctx` 12288. The clip is a test pattern, so this proves the plumbing
  and the context budget, not description quality; the chapter 1 trial judges that.
- The checklist's version is pinned by commit in the prompt header. A later checklist change does not change v2; it is
  a v3 if the prompt follows it.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A new version, `pass1-v2` (v1 no longer run) | Rewriting `pass1-v1` in place; keeping v1 beside v2 in the runner | A v1 job enqueued by mistake shows as unclaimable; both footage workers need 0.0.4 or later; releasing 0.0.4 is a tag push by the maintainer | A checklist change: a v3 |
| Identity by visible traits only | No gender at all ("person" always); saying nothing (the draft) | Pass 2 keeps a strong cue for matching characters, at the cost of the prompt stating visible traits | The chapter 1 trial judges description quality |

## Alternatives considered
- **Rewrite `pass1-v1` in place.** Nothing cached is wrong today, but a 0.0.3 worker would still claim v1 jobs and
  answer them with the draft under the same result key; the safeguard would be a rule to remember, not the protocol.
- **Keep v1 beside v2 in the runner.** Rejected: there is no v1 work worth running, and keeping it would let a 0.0.4
  worker produce draft output too.
- **No gender at all ("person" always).** Strictest reading of the guides, but pass 2 loses a strong cue for matching
  characters across shots. **Saying nothing** (the draft) leaves the model to state race and gender unprompted.
