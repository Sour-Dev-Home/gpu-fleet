# 0051. A chapter view in fleet-review, two more segmenter files, and the script table as the per-game contract

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Builds on:** [ADR 0046](0046-local-review-app-and-corrections-log.md), [0047](0047-review-app-look-demo-and-browser-check.md),
[0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md), [0050](0050-review-staleness-from-border-fields.md).
Design: `docs/superpowers/specs/2026-12-03-chapter-view-design.md`.

## Context
fleet-review shows one scene at a time, but a segmenter run fails chapter-wide: a scene never heard, a neighbour
overrunning, a stretch of weak matches. The acceptance check (borders within ±2 frames of the confirmed ones) is only
printed to the terminal, and the alignment exists as a static SVG with no way to see which line matched what was heard.

## Decision
- fleet-review gets `/chapter/{chapter}`: a strip of scenes in their queue state, an acceptance row of frames moved per
  confirmed scene against a ±2-frame band, and an alignment plot (video time against table order) whose dots open the
  script line, the heard text, the score and a frame. One shared, drag-zoomable time axis; hand-built SVG, no library.
- The segmenter also writes `heard.json` (transcript text per matched line; derived text, local only) and `report.json`
  (the printed report). Both carry `source_sha256`; fleet-review ignores them if it differs from `borders.json`'s.
  `lines.json` stays text-free.
- `fleet-review serve --table <dir>` (optional) lets the panel show the script line. Text is served one line per
  request, never in the page payload, the demo or a capture.
- UI wording is game-neutral. `docs/script-table.md` documents the two JSONL files the segmenter reads; that format is
  the integration point for another game, which needs only an exporter.

## Consequences
- The acceptance run's result is one picture; misplacements can be traced to the lines behind them.
- Script and transcript text are visible in the local app (both already stay on the maintainer's machine).
- Two more files per run; a stale pair is detected by the hash, not trusted.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One chapter page with three rows on a shared axis | Three separate views (queue strip, alignment page, a segmenter SVG) | A bigger single page and script | The page is slow on a long chapter |
| Text per click, text-free payload | Text in the chapter payload | One request per click | A line search is wanted |
| `heard.json` beside a text-free `lines.json` | Heard text inside `lines.json` | Two files kept in step by a hash | - |
| Hand-built SVG | d3 or another chart library | More code to write and test | More chart types are needed |
| Document the table format now; Metaphor's `eNN_` prefix rule stays | A per-game config or plugin layer | A second game needs a small change (an explicit `chapter` field) | A second game is started |

## Alternatives considered
- **Number-only panel (no text):** simplest and fully text-free, but the maintainer would need the game or the table
  open to know which line a weak dot is. Rejected by the maintainer.
- **Click a dot to jump to the scene only:** smallest build; shows nothing about why a match is weak. Rejected.
