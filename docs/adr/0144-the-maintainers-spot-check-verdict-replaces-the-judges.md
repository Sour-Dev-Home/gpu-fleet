# 0144. The maintainer's spot check verdict replaces the judge's

**Status:** Accepted (maintainer, 2026-12-21, to the four rules below)
**Date:** 2026-12-21
**Amends:** [0134](0134-sonnet-judges-drafts-against-an-approved-reference-set.md) (the spot checks and the gate)

## Context
In the first six-scene run (prompt v8) one claim in ch1-s002 was judged false, and that alone kept the gate shut. The
maintainer disagreed in the spot check, but the answer only lowered the judge's agreement: the scene still failed. The
other way round was worse, since a claim the maintainer called wrong could still pass.

A yes or no also lost the reason. The maintainer meant "true, but it should not be described", which the judge has a
verdict for (`unneeded`); the plain "no" was first read as "the claim is accurate".

The claim was in the random sample by luck. The two false claims of the run before it were not.

## Decision
1. **A "no" names the right verdict:** supported, unneeded or false for a claim; covered, partial or missing for a
   reference cue. A "no" without one, such as those saved before this change, counts as unanswered and is asked again.
2. **That verdict replaces the judge's when the gate adds up the scene**, in both directions. The run file keeps both.
3. **Every claim judged false is a spot check**, on top of the two random ones per scene.
4. **Unneeded claims are counted and shown, and do not fail a scene.**

A corrected scene still has to meet the whole bar (ADR 0143), and the judge's agreement still has to be at least 80%.

## Consequences
- One wrong verdict by the judge no longer blocks a full run, and one wrong "supported" that the maintainer catches does.
- More questions when the judge finds more false claims.
- Agreement now includes every false claim, not only a random sample, so it leans towards the judge's hardest calls.
- `spot` prints each corrected scene and the gate's answer at the end.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The maintainer's verdict decides | The judge's verdict decides, the answer only measures trust | A wrong keypress can pass a false claim; the file keeps both verdicts, so it can be found | A false cue reaches the game after a correction |
| Every false claim is asked | Random checks only | More of the maintainer's time on a bad draft | A run regularly has more than about ten |
| Unneeded is reported only | A limit on unneeded claims | Clutter can pass the gate; it is cut in the scene editor | The maintainer cuts such cues in most scenes |

## Alternatives considered
- **Score again until the judge agrees:** it spends calls to find a lucky answer, and hides the disagreement.
- **Change the writer prompt over this claim:** one example is not a pattern (see the dropped v9 in the learning log).
