# 0050. A scene is stale only when its border fields change

**Status:** Proposed (maintainer chose the direction on 2026-12-03; awaiting approval)
**Date:** 2026-12-03
**Amends:** [ADR 0046](0046-local-review-app-and-corrections-log.md) (its staleness rule; 0046 is not superseded)

## Context
ADR 0046 ties every correction to the hash of the machine output it corrects; if the output's hash changes, a
confirmation is stale, is not applied, and drops out of `borders.confirmed.json`. For scenes the hash covered the whole
`borders.json` entry. The new segmenter (ADR 0048) writes `reasons` (text with numbers such as "snapped +0.05 s") and an
`explain` object holding calibration values. Any recalibration changes those for every scene, so every confirmation
would go stale even when `start` and `end` did not move.

## Decision
- A scene's hash (`border_sha` in `review/src/fleet_review/sources.py`) covers exactly `scene`, `event`, `kind`, `start`
  and `end`; a missing key counts as null. `reasons`, `explain`, `cuts` and `confidence` are explanation and are not
  hashed.
- Everything that compares against a scene's hash uses it: `SceneBorders.sha256`, the manifest import's confirmations
  and the demo's seeded corrections. Card hashing (`canonical_sha` of the card) is unchanged.

## Consequences
- Re-fitting the segmenter does not re-queue a confirmed scene whose times did not move.
- Existing confirmations go stale once on upgrade, because the old hashes covered the whole entry. That is the same
  moment the first segmenter run would have staled them anyway.
- `cuts` are not in the hash; they only aid the review and the border times are what a person confirms.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Hash only the border fields (`scene`, `event`, `kind`, `start`, `end`) | Hashing the whole entry; the segmenter writing explanation to a sibling file | A changed reason or confidence with unchanged times does not re-queue a confirmed scene; one-time staleness of existing confirmations on upgrade | A producer field other than the five starts to change what a border means, or a low-confidence flip should force a re-look |

## Alternatives considered
- **(a) The segmenter moves `explain` and `reasons` to a sibling file:** keeps the hash simple, but splits one
  scene's output over two files that must stay in step, and every other producer would have to follow the same
  convention. Rejected.
- **(b) Keep whole-entry hashing and re-confirm after every re-fit:** nothing new to reason about, but each
  recalibration discards all human work and the maintainer re-confirms scenes whose borders did not move. Rejected.
