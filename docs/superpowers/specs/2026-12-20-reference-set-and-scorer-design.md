# Reference set and scorer for scene descriptions (Metaphor #1020)

Decided by the maintainer on 2026-12-20 ("yes to all"): six re-approved chapter 1 scenes, Sonnet as the judge with an
ADR (0134), and the starting bar below. Part of Metaphor #1013; gates any full-chapter run.

## Goal
A draft of a scene's descriptions (any prompt version, any model) gets a number against a frozen, maintainer-approved
version of the same scene, so a change to pass 1 or pass 2 is judged by a score, not by ear one scene at a time. No
full 20-hour run starts until drafts meet the bar on every reference scene.

## The reference set
- **Scenes (chapter 1):** movies s001, s003, s007; in-engine (evt) s002, s004, s005. s006 is left out (maintainer
  rule: not re-run without asking); s008 duplicates s002/s004.
- **Source:** each scene's current `pass2.json`, already pass2-v8 by Sonnet (checked 2026-12-20). No pass 2 re-run.
- **Approval:** the maintainer reviews each scene in the scene editor (by ear and by edit) and saves it with Use, which
  makes it hand-made (ADR 0100). Only a scene whose `pass2.json` says producer `hand` can be frozen.
- **Freeze:** `fleet-pass2 reference freeze --chapter ch1 --scene ch1-s001 ...` copies each approved `pass2.json` to
  `<footage>/ch1/reference/v1/<scene>.json` and writes `reference/v1/manifest.json`: scene, sha256, prompt version,
  frozen-at. A frozen version is never edited; a new approval makes `v2`. All of it is derived text: footage folder
  only, never committed, never printed.

## The scorer
`fleet-pass2 reference score --chapter ch1 --draft <dir of per-scene drafts>` (then `reference spot` for the spot checks) scores each draft scene against its
reference and writes `<footage>/ch1/scores/<run-id>.json`. Stdout carries numbers and enums only.

| Rubric item | How it is measured | Bar (v1) |
|---|---|---|
| Necessary (coverage) | Judge: each reference cue is covered (1), partial (0.5) or missing (0) by the draft | ≥ 90% |
| Accurate | Judge: each draft cue is supported, unneeded, or a **false claim** against the reference and the scene's shot descriptions | 0 false claims |
| Concise for the gap | Local: every cue passes pass 2's own gap-fit and fragment checks (`pass2rules`) | 100% |
| Timely | Local: each covered cue's time against its reference cue's time, plus the judge's 1-5 | mean ≥ 4 / 5 |
| Concise (style) | Judge 1-5 | mean ≥ 4 / 5 |

- **The judge:** Sonnet through Claude Code on the subscription, one isolated call per scene, the ADR 0104/0106 pattern.
  Its input is the draft's entries and the reference's entries with game lines filtered out, plus the scene's shot
  descriptions for checking false claims. Its answer is JSON with enums and 1-5 numbers, schema-checked; a malformed
  answer is retried once, then the scene is reported unscored (never passed).
- **Human spot checks:** each run picks 2 judged cues per scene at random for the maintainer to confirm or overrule in
  the terminal with `fleet-pass2 reference spot` (the maintainer runs it; it prints scene text, so never through an agent).
  It reads the draft folder the run scored and refuses a draft changed since. Agreement is recorded; the judge's
  verdicts are trusted for the gate while agreement stays ≥ 80%.
- **The gate:** `fleet-pass2 reference gate` exits 0 only when the latest run is of the latest reference version, every
  reference scene passes every bar, every spot check is answered (at least one exists) and agreement is ≥ 80%. Every
  `run` without `--scene`, `--out` or not, checks it first. A draft that is hand-made, a copy of the reference, or names
  another scene is reported `not_a_draft` and never passes.

## Facts this rests on

| Fact | Where |
|---|---|
| Freezing copies approved scenes into a new reference version | function `freeze`, `worker/src/fleet_worker/pass2/reference.py:72` |
| The judge is one isolated Sonnet call per scene | function `judge`, `worker/src/fleet_worker/pass2/judge.py:61` |
| A score run writes its file under `<chapter>/scores/` | function `score_run`, `worker/src/fleet_worker/pass2/refscore.py:127` |
| The gate reads the latest run and the spot-check agreement | function `gate`, `worker/src/fleet_worker/pass2/refscore.py:92` |
| A run without `--scene` is refused until the gate passes | the `run` branch of `main`, `worker/src/fleet_worker/pass2/cli.py:549` |

## Out of scope
A new pass 2 version; chapters other than 1; sound effects (decision 4 of 2026-12-19); the mod side.

## Testing
Fixtures with invented text (never game text): freeze refuses a model-made file and never overwrites a version;
scores from a fake judge; the gate's exit codes; a malformed judge answer is unscored, not passed; nothing derived
reaches stdout.
