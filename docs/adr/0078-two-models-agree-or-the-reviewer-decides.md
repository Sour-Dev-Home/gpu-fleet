# 0078. Two models' agreement marks the picks the reviewer can trust

**Status:** Proposed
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
