# The script table: what the segmenter reads (ADR 0051)

`fleet-segment` (and `fleet-review serve --table`) read a **table folder** holding two JSONL files: UTF-8, one JSON
object per line, blank lines skipped. Any game can be segmented once an exporter writes these two files from its own
data; nothing else in the fleet knows which game it is. Both files must exist (the reader stops if one is missing); a
file may be empty.

## `script-table.jsonl`

One row per text box, in any order.

| Field | Type | Meaning |
|---|---|---|
| `scene` | str | The scene id. The chapter is taken from its prefix: `ch1` reads scenes starting `e01_`. |
| `source` | `"evt"`, `"movie"` or `"msg-only"` | An in-engine scene, a pre-rendered movie, or an in-engine scene with lines but no event file (read as `evt` without timing, ADR 0109). Any other value is an error. |
| `order` | int | The line's position in the game's script; with the scene id it identifies a line (an order may repeat across scenes; `heard.json` and fleet-review key on event and order). |
| `text` | str | The line as shown. Game text: the table folder stays on the maintainer's machine. |
| `voice` | bool (evt rows) | Whether the line is spoken (any non-empty value counts as spoken). Unspoken evt lines still count for `first_order`. |
| `speakerName` | str, optional | Who speaks the line: the character's default name. It equals the box label only for characters without aliases; the game picks the label at run time from story flags, so the table cannot carry it (a run-time capture from the mod, not filed). |
| `startFrame` | int or null | The frame, from the scene's start, at which the line's text box opens (evt rows). |

## `evt-timeline.jsonl`

One row per timed command in an evt scene: `scene` (str), `startFrame` (int), `duration` (int, frames). The scene's last
frame is the largest `startFrame + duration`. Other fields (`code`, ...) are ignored.

## What is Metaphor-specific

- The `eNN_` prefix rule that maps a chapter (`ch1`) to its scenes.
- That frames come from the game's event files.

A second game writes the same two files. Without event timing it omits `startFrame` and the `evt-timeline.jsonl` rows,
and scene starts come from the picture alone (ADR 0048, approach B). Revisit when a second game exists: replace the
prefix rule with an explicit `chapter` field.

## Who reads what

- `fleet-segment calibrate|run --table <folder>`: both files, every field above.
- `fleet-review serve --table <folder>`: `script-table.jsonl` only; the fields `scene`, `order`, `text` and
  `speakerName`. The chapter view reads one line's detail, for the line whose panel is open; the listening room, the
  bible and the names page read every row's `speakerName` and `text` (ADR 0070).
