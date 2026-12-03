# Chapter view: strip, acceptance row and alignment plot (design)

**Status:** approved by the maintainer 2026-12-03; ADR 0051 (Accepted).
**Builds on:** ADR 0046 (review app), 0047 (its look, demo, browser check), 0048 (segmenter), 0050 (staleness).

## Why

fleet-review shows one scene at a time. A segmenter run's failures are chapter-wide: a scene the voice never found, a
neighbour running into the next scene, a stretch of weak matches. The maintainer needs one page that shows the whole
chapter, how far the run's borders moved from the confirmed ones (the acceptance check, ±2 frames), and why a scene
landed where it did (which line matched what was heard).

## Success

- One page per chapter shows every scene, the acceptance deltas and every matched line on one shared time axis.
- Clicking a dot shows the script line next to what the transcriber heard, with the score and a frame.
- The page payload, `lines.json`, the demo and every capture contain no game text. Script and heard text appear only on
  the maintainer's machine, one line at a time, on request.
- Wording is game-neutral ("game event", not "EVT"); the script-table format is written down so another game needs
  only an exporter.

## Data the segmenter writes (per run, in `<data>/<chapter>/`)

| File | New? | Content | Text? |
|---|---|---|---|
| `borders.json` | no | unchanged | no |
| `lines.json` | no | unchanged: `{chapter, lines: [{scene, event, order, t, end, score}]}` | no |
| `heard.json` | yes | `{chapter, source_sha256, heard: {"<event>:<order>": "<transcript text of the match's span>"}}` | yes, derived: stays local |
| `report.json` | yes | `{chapter, source_sha256, ...the printed report}` (byte-identical to stdout, incl. `vs_confirmed` and `runtime_s`; written by the CLI) | no |

- `align.Match` gains `heard: str`, the joined text of the 1-3 transcript segments the match spans. `lines.json` keeps
  ignoring it (its no-text test stays).
- The CLI writes `report.json` byte-identical to stdout; `run()` now also returns `chapter` and `source_sha256` (no text).
- Both new files are written with `write_atomic`, like the others.

## fleet-review

### Inputs

- `serve` gains an optional `--table <dir>` (the same folder `fleet-segment` takes). Only `script-table.jsonl` is read,
  only for `{(event, order) -> text}` of the chapter's scenes, and only when a line is requested. Without it the panel's script
  row says "start fleet-review with --table to see the script line".
- `lines.json`, `heard.json` and `report.json` are optional. A chapter without them shows the strip only, with a note
  ("no segmenter run yet").
- If `heard.json` or `report.json` carries a `source_sha256` different from `borders.json`'s, the page ignores it and
  says "from a run on another video". `lines.json` has no hash and is trusted with `borders.json` (same run).

### Routes

| Route | Returns |
|---|---|
| `GET /chapter/{chapter}` | the page (HTML); 404 for an unknown chapter |
| `GET /api/chapter/{chapter}` | JSON, no text: `{chapter, duration, scenes: [{scene, kind, start, end, state, reason, confidence, cuts, events}], lines: [{scene, event, order, t, end, score}], acceptance: [{scene, start_frames, end_frames, start_out, end_out}] or null, notes: [..]}` |
| `GET /api/chapter/{chapter}/line/{event}/{order}` | `{event, order, scene, t, score, script: str or null, heard: str or null}`; 404 when no `lines.json` entry has that event and order |

- `state` and `reason` come from the existing queue logic (`state.scene_views`, `build_queue`, `pages.status_of`), so the
  strip and the queue never disagree. Borders are the effective ones (after corrections), not the machine's.
- `duration` is the largest scene end or line end.
- `{chapter}` must be a chapter `load_scenes` found (a folder with a `borders.json`; the demo's is `d1`), else 404; files
  are only ever opened under that folder. `{order}` is an int; `{event}` is a string matched against `lines.json` entries by lookup only, never joined onto a path. The token guard covers every route.
- The queue page links to each chapter's page.
- The scene page accepts `?at=<seconds>` and opens its preview with the video at that time (clamped into the window).
- Added while planning (2026-12-03): `start_out`/`end_out` are true outside ±2 frames, computed on the server so the
  band test runs under pytest and `scripts/mutate.py`. A line's script text is found by its `lines.json` entry's
  `event` and `order`, not by the `eNN_` chapter prefix (the demo chapter `d1` has none). `run()` also returns
  `chapter` and `source_sha256` (no text), so the CLI can write `report.json` byte-identical to stdout.

### The page

Three rows share one time axis (video time):

1. **Strip.** One block per scene, filled with the queue's state colour (`--conflict`, `--neighbour`, `--stale`, `--low`,
   `--done`, muted for movies), cut and game-event ticks below. A block is a link to its scene page (Tab reaches it;
   its accessible name is the scene id and its state).
2. **Acceptance.** For each confirmed scene the run placed: a mark at the scene's start and one at its end, height =
   frames moved (placed minus confirmed), a shaded ±2-frame band; a mark outside the band uses `--conflict`. Titled "At
   the run (frames moved from your confirmed borders)" because these are the run's numbers, not today's.
3. **Alignment.** x = video time, y = table order. A dot per matched line; `score >= 0.6` filled, weaker hollow.
   Clicking a dot (or Enter on the selected one; the plot is one tab stop and the arrow keys move between dots in time
   order) opens the side panel: order, scene, score, time, script, heard, a frame (`/media/{scene}/frame?t=`) and
   "Open scene at this moment" (`/scene/{scene}?at=t`).

- **Zoom.** Drag across the strip to zoom all three rows; "Whole chapter" resets. No wheel zoom (it fights page scroll).
- **Rendering.** `static/chapter.js` builds SVG by hand from the JSON, no library; added to `assets()`. Styles go in
  `review.css` with the existing tokens. Text is set with `textContent`, never `innerHTML`.

## Demo and checks

- The demo writes `d1/lines.json`, `d1/heard.json`, `d1/report.json` (one delta outside ±2) and a two-file invented
  table folder, and serves with that table. All lines are invented. The new files join `written`.
- Tests (pytest): the two API routes (shape, no text in the chapter payload, 404s, hash mismatch ignored, missing files,
  `--table` absent), `?at=` clamping, the segmenter's `heard`/`report.json` (and `lines.json` still text-free).
- Browser check (`browser-check.mjs`): the chapter page loads; block count = scenes; dot count = lines; the one
  out-of-band mark is red; clicking a dot shows the invented script and heard text; a drag zooms (the axis labels
  change) and "Whole chapter" restores; the keyboard path selects a dot; no off-site requests.
- `capture.mjs` adds `chapter-light.png` and `chapter-dark.png`.
- Mutation checks on the state mapping, the band test and the hash check.

## Script-table format (`docs/script-table.md`)

The segmenter reads a table folder with two JSONL files (UTF-8, one JSON object per line, blank lines skipped):

- `script-table.jsonl`: one row per text box, in any order.
  - `scene` (str): the scene id. The chapter is taken from its prefix: `ch1` reads scenes starting `e01_`.
  - `source` (`"evt"` or `"movie"`): an in-engine scene or a pre-rendered movie.
  - `order` (int): the line's position in the game's script; with the scene id it identifies a line (an order may repeat across scenes).
  - `text` (str): the line as shown.
  - `voice` (bool, evt rows): whether the line is spoken. Unspoken evt lines still count for `first_order`.
  - `startFrame` (int or null): the frame, from the scene's start, at which the line's text box opens (evt rows).
- `evt-timeline.jsonl`: one row per timed command in an evt scene: `scene`, `startFrame` (int), `duration` (int,
  frames). The scene's last frame is the largest `startFrame + duration`.

What is Metaphor-specific: the `eNN_` prefix rule, and that frames come from the game's event files. A second game
writes the same two files from its own data. Without event timing it omits `startFrame` and `evt-timeline.jsonl` rows,
and starts come from the picture alone (ADR 0048, approach B). Revisit when a second game exists: replace the prefix
rule with an explicit `chapter` field.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One chapter page, three rows on one axis | Strip on the queue page, separate alignment page, an SVG from the segmenter | A bigger single page | The page gets slow on a long chapter |
| Text fetched per click; payload text-free | Text in the payload | One request per click | Never for captures; maybe for search |
| `heard.json` separate from `lines.json` | Heard text inside `lines.json` | Two files to keep together (hash check) | - |
| Hand-built SVG | d3 or another library | More code to write and test | The page needs more chart types |
| Drag-to-zoom only | Wheel zoom | Less fluid navigation | Maintainer asks for it |
| Table read by fleet-review (`--table`) | Copying script text into the footage folder | One more flag | - |

## Out of scope

Editing borders on the chapter page; a search over lines; changing `alignment.svg`; per-game configuration.
