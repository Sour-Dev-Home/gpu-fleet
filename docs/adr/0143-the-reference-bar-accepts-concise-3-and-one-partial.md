# 0143. The reference bar accepts concise 3, and one partly covered cue in a scene

**Status:** Accepted (maintainer, 2026-12-21: "yes, change the bar and score all six")
**Date:** 2026-12-21
**Amends:** [0134](0134-sonnet-judges-drafts-against-an-approved-reference-set.md) (the bar only)

## Context
ADR 0134 fixed the bar before any score and planned to revise it once, with numbers. The numbers:
- The v8 draft of ch1-s003 failed on concision alone (3 of 5). The maintainer finds the
  v8 output good enough, so the bar was stricter than the person it stands in for.
- A new writer prompt that asked for shorter cues did not help: s003 stayed at 3 and its movie cues went from a median
  of 8.5 words to 10 (the approved text has 5.5). One draft per version, so chance is not ruled out. It was dropped.
- The judge's concise score moves by a point on its own: the same v8 draft file of s003 got 3 against reference v1 and 4
  against v2, whose s003 is identical. A bar of 4 sat inside that noise.
- ch1-s005 has four entries, so one partly covered entry is 87.5% and fails a 90% bar. A short scene had to be perfect.

## Decision
A scene passes when all of these hold:
- coverage is at least 90%, **or exactly one reference cue is partly covered and none is missing**;
- no claim is false (unchanged);
- every cue fits its gap (unchanged);
- concise is at least **3** (was 4);
- timely is at least 4 (unchanged).

The spot checks and the 80% agreement rule stay as in ADR 0134. The rule about false claims does not move: a wordy cue
is a matter of taste, a false one misleads a blind player.

## Consequences
- A full run may write cues that are longer than the maintainer would write. The scene editor remains the place to
  trim them.
- A saved score run keeps the result it was given under the old bar. The gate reads the latest run, so score again.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Concise at least 3 | Keep 4 and go on tuning the prompt | Some wordy cues pass the gate | The maintainer trims most cues in a new chapter, or a by-ear test finds them tiring |
| One partly covered cue never fails a scene | A lower percentage for every scene | A one- or two-entry scene can pass with half its content blurred | The reference set gains scenes that short |
| No false claims, unchanged | One allowed in a long scene | One wrong verdict by the judge blocks a full run | The spot checks show the judge calls true claims false |

## Alternatives considered
- **Coverage of 85% for all scenes:** in a 30-entry scene that lets four cues go missing.
- **Average the scores over the scenes:** a bad scene could hide behind good ones.
