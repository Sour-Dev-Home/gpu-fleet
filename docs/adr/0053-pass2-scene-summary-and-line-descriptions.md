# 0053. Pass 2: a scene summary and per-line descriptions, joined by code, run locally, names confirmed by the maintainer

**Status:** Partly superseded by [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) (2026-12-04: output
format, inputs, importance, bible, model choice). Was: Accepted (maintainer, 2026-12-03).
**Date:** 2026-12-03
**Builds on:** [0052](0052-chapter-to-pass1-shots-enqueue-results.md), [0051](0051-chapter-view-and-script-table-contract.md),
[0046](0046-local-review-app-and-corrections-log.md), [0042](0042-pass-1-instruct-model.md),
[0012](0012-context-hash-in-result-key.md). Mod side: metaphor-accessibility ADR 0027 and its amendment (#1425), #1018.
Design: `docs/superpowers/specs/2026-12-03-pass2-design.md`.

## Context
Pass 1 describes each shot. The mod needs, per scene, a short summary and descriptions it can hang on text boxes
(in-engine scenes) or speak in dialogue gaps (movies). The mod's runtime keys are a line's label and occurrence for
in-engine scenes, and time from the movie's first frame for movies, because movie subtitles skip the mod's hooks.
Derived text can't go through the cloud broker yet (ADR 0043).

## Decision
- **Code joins shots to lines.** In-engine: snap forward, so a shot belongs to the line whose time minus T
  (1.0 s, config) is at or before its start. Movies: the line before the gap, with `at`, `gap` and `firstLineAt`
  measured from the movie's first frame and the line's voice end. Shots before line 1 feed the summary. There is one
  entry per line with a new shot, and none for lines with nothing new.
- **One local model call per scene** (`fleet-pass2 run`, pinned `qwen3-vl:8b-instruct`, text only, `pass2-v1`). The
  model fills `{summary, lines[{key, brief, full}]}`. Code rejects missing or extra keys, empty text, text over its
  cap (summary 120/400, line 120/200, provisional), a name the game hasn't shown yet, and 6 or more consecutive
  script words. One repair retry.
- **Names:** the maintainer confirms per chapter, in fleet-review, what each speaker's box shows and where the real
  name first appears (`names.json`). Shown names carry across the chapter's scenes. The check guards table and
  context-card names. No confirmed list means no names.
- **Flags, not blocks:** `join-low` (anchor score under 0.6, or a shot within 0.25 s of a boundary) and
  `gap-overflow` (a movie brief longer than its gap minus 0.5 s at 15 characters per second). Both rank the scene in
  the review queue.
- **Output:** `<scene>/pass2.json` (machine output) and `<scene>/scene-card.json` (the reviewed export for the
  mod), both in the footage folder. fleet-review gets a pass 2 panel, edits through the corrections log, and a names
  page.

## Consequences
- Derived text never leaves the PC. No IAM change; a fleet runner can come later with the same code.
- The mod gets stable keys: label, occurrence and order for in-engine scenes; time for movies.
- Spoiler safety is a code check plus a short per-chapter review step, not a hope in the prompt.
- T, the caps, the speech rate and the margin are config values tuned after one sample scene of each kind.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A local runner | A fleet job | Leases, retries, Grafana | The derived path exists |
| One call per scene | One per line | One bad answer reruns the scene | Scenes outgrow the context |
| Snap forward, T as config | Last line at or before | A wrong T misplaces cues until tuned | The timing spike measures it |
| Maintainer-confirmed names | Trust the table; no names | Minutes per chapter, a names page | The table gives the box's name |
| Code-side name and script checks | Trust the prompt | Some valid text rejected | Rejections are frequent |
| The pass 1 model for text | A text model | Possibly weaker prose | The sample reads badly |

## Alternatives considered
- **One entry per shot:** the most detail, but many cues per box. Rejected for "merge per line".
- **The model picks anchors:** fewer code paths, but anchors would drift with the model. Rejected; code owns keys
  (ADR 0027).
