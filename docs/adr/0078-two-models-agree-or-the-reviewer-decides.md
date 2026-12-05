# 0078. Two models' agreement marks the picks the reviewer can trust

**Status:** Rejected (the maintainer, 2026-12-05). Both models share the first-listed bias seen on ch1, so agreement can still be wrong (0080, alternatives); geometry and placing replace the model's pick. Revisit when place-me cards (ADR 0080) are a large share of a chapter.
**Date:** 2026-12-04
**Builds on:** [0072](0072-speaker-first-story-bible.md), [0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md).

## Context
On ch1 qwen3:14b and qwen3-vl:8b-instruct agreed on Russell, the Gossipy Lady and the Resting Soldier, and disagreed
on Gallica, the speaker both got wrong. Where two different models agree, a pick is more likely right. Where they
disagree is where the reviewer's time is best spent.

## Decision
- `fleet-pass2 bible` may run a second model (`--second-model`). The draft keeps the first model's entities and marks
  each picked shot `agreed: true | false`. Shots only the second model picked are listed per entity as `disputed`.
- The bible page shows agreed shots plainly and disputed or disagreed ones highlighted, and sorts speakers with the
  most disagreement first.
- Agreement never confirms anything by itself: the maintainer still confirms the bible.

## Consequences
- Twice the bible's calls (ch1: under two minutes more on the PC).
- [0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md) measures whether "agreed" is in fact more
  precise. If agreed shots are not markedly more precise than the rest, this is dropped.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Mark agreement for the reviewer | Auto-accept agreed picks | Review time is focused, not removed | Agreed precision on gold stays at or above 0.95 over two chapters |
| Two models | Three or more | Fewer votes, cheaper | Two models often split with neither right |

## Alternatives considered
- **One model sampled twice** (temperature above 0): cheaper, but the same model repeats the same blind spot.

## Amendment (2026-12-05): agreement counts only when the second opinion is blind and independent
The maintainer's ch1 review showed two ways agreement can be false:
- **Shared input.** Both models agreed on Russell, and both were wrong: they read the same pass 1 text, which never
  listed him as a person. Two models given the same text inherit its errors together.
- **A leading prompt.** Asked about Russell with his traits written into the prompt ("dark coat, key-shaped pendant,
  black shoulder bag"), a vision model confirmed the pendant in two shots; the maintainer could see none. The
  pendant came from pass 1's text through the prompt, not from the frame.

So: the second opinion gets **different evidence** (frames, per ADR 0074, when the first had pass 1's text) and a
**neutral question** (list who is in the shot; the code compares the answer with the first model's description).
It never sees the first model's answer or the traits it is asked to confirm. A check that fails either rule is
not counted as agreement.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Blind, different-evidence second opinion | A second model reading the same text | A vision call per candidate shot (slower) | Measured agreement precision is no better than one model's |
| A neutral question, compared in code | Asking "is this person here?" | Matching free text in code is fuzzier | Never: a leading question is no evidence |
