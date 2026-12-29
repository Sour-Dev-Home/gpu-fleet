# 0134. Sonnet judges scene drafts against a maintainer-approved reference set

**Status:** Accepted (maintainer, 2026-12-20: "yes to all": six re-approved chapter 1 scenes, Sonnet as the judge,
the starting bar); the bar is amended by [0143](0143-the-reference-bar-accepts-concise-3-and-one-partial.md),
the spot checks by [0144](0144-the-maintainers-spot-check-verdict-replaces-the-judges.md) and the gate for a chapter
without a score run by [0149](0149-a-chapter-without-a-score-run-uses-the-scored-chapters-gate.md)
**Date:** 2026-12-20
**Amends:** [0106](0106-pass2-written-by-sonnet-through-claude-code.md) (what goes to Anthropic)

## Context
Metaphor #1020 asks for a reference set and a scorer before any full-chapter run: 5-10 approved scenes and a rubric
(necessary, accurate, concise for the budget, timely), judged by a model with human spot checks. Until now drafts were
judged by ear, one scene at a time (the 2026-12-17 by-ear test found terse cues that way). Event recall already has an
answer key (150 events, maintainer-checked on 2026-12-10), but that scores shot descriptions, not the finished cues a
player hears. Design: `docs/superpowers/specs/2026-12-20-reference-set-and-scorer-design.md`.

## Decision
- **The reference set** is six chapter 1 scenes (movies s001, s003, s007; evt s002, s004, s005), taken from their
  current pass2-v8 files, approved by the maintainer in the scene editor, and frozen as a versioned copy in the footage
  folder.
- **Sonnet judges** each draft scene against its reference through Claude Code on the subscription, one isolated call
  per scene. It sees the draft's entries, the reference's entries and the scene's shot descriptions, with game lines
  filtered out, as in pass 2 (ADR 0106). Its answer is enums and 1-5 numbers.
- **Local checks** score what needs no judgement: gap fit and fragments (pass 2's own rules), cue timing.
- **The bar (v1):** coverage ≥ 90%, no false claims, every cue fits its gap, mean concise and timely ≥ 4/5. A full run
  waits until every reference scene passes. The maintainer spot-checks 2 judged cues per scene per run; the judge is
  trusted while agreement stays ≥ 80%. Agreement pools the answers across reference versions (trust is about the
  judge, not the reference) but counts only runs written by the current judge prompt version; each run file records
  it, and a run without the field counts as judge-v1.

## Consequences
- Each scoring run sends up to six scenes' derived text (draft and reference) to Anthropic, on the subscription: six
  calls, no metered spend.
- A trial run that names its scenes with `--scene` and writes to `--out` may draft a scene that is hand-made in
  `--data` (the reference scenes are); this amends ADR 0100's skip for that case only. Without `--out`, or with
  `--out` but no `--scene`, hand-made scenes are still skipped, and nothing is written under `--data`.
- Changes to pass 1 or pass 2 get a number per scene; the learning log records them.
- The maintainer's review time moves from every scene of every run to six approvals once, plus 12 spot checks a run.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Sonnet as the judge | The local 8B | Offline scoring; derived text stays home | A local model agrees with the spot checks as often |
| Six scenes | All eight | s006 (not re-run without asking) and s008 (like s002/s004) | A failure shows up only in a left-out scene |
| Frozen, versioned copies | Scoring against the live `pass2.json` | Edits after freezing are not the reference until a new version | The reference falls behind what the maintainer wants |
| Bar fixed up front | A bar set after the first run | It may be too strict or too loose at first | The first run's scores (revise once, with numbers) |

## Alternatives considered
- **Human scoring only:** the most trusted, but it costs the maintainer every scene on every run, which is what this
  replaces.
- **Gemini as the judge:** its credits end on 2026-12-25 (ADR 0103 used them once), and it adds a second provider.
- **Scoring with the event answer key:** it measures shot descriptions, not the finished, timed cues a player hears.
