# Pass 2: scene summary and per-line descriptions (design)

**Status:** approved by the maintainer 2026-12-03 after the Metaphor session's contract check; ADR 0053 (Accepted).
**Builds on:** ADR 0052 (shots and local pass 1 results), 0051 (`lines.json`, the script table), 0046 (fleet-review),
0040/0042 (pass 1 prompt and model), 0012 (result keys).
**Mod side:** metaphor-accessibility ADR 0027 and its amendment (PR #1425), #1018 (layout, length caps), the review
`pass2-review-and-player-walkthrough-2026-12-03.md`.

## Decisions this design carries (maintainer, 2026-12-03)

- **In-engine scenes:**
  - a short scene summary plays automatically;
  - a detail key reads the description in effect at the current text box, and a soft cue marks a new description;
  - auto-detail is off.
- **Movies:** the summary, plus brief text in the dialogue gaps (ADR 0027, unchanged by the amendment).
- **Descriptions per shot change,** merged per line: one entry per line that has at least one new shot, and no entry
  (never "no change") for a line with nothing new.
- **Brief and full** on the summary and on every entry.
- **Provisional caps** until a sample scene is heard: summary brief ≤ 120 characters, summary full ≤ 400, line brief
  ≤ 120, line full ≤ 200.
- **Names (contract check, 2026-12-03):** the maintainer confirms per chapter which names the game shows and where;
  shown names carry across the chapter's scenes; the spoiler check covers table and context-card names. Until a
  chapter's names are confirmed, pass 2 names nobody.
- **The seven review points:**
  1. movie entries carry `at` and `gap`;
  2. a gap-fit flag;
  3. no names before the game reveals them;
  4. no runs of 6 or more script words;
  5. snap forward with T = 1.0 s;
  6. keep `label` and `order`;
  7. movie gap text is anchored to the line before the gap.
- **Pass 2 runs locally on the PC first.** The cloud broker can't sign `derived` links yet, so derived text never
  leaves the machine.
- **Code owns** scene ids, line keys, anchors and boundaries. The model fills text only, and empty or malformed text
  is rejected.

## Inputs (all in the footage folder)

| Input | From |
|---|---|
| Confirmed scene window and kind (`evt`/`movie`) | `<chapter>/borders.confirmed.json` |
| Shots with start, length, piece | `<scene>/manifest.tsv` (ADR 0052) |
| Pass 1 result per shot piece | `<scene>/pass1/<shot>-<piece>.json` (ADR 0052) |
| Matched lines: event, order, t, end, score | `<chapter>/lines.json` (segmenter) |
| Per line: label, speakerName, text, source | the script table, `script-table.jsonl` (`--table`) |
| Context card, optional | `<scene>/card.json` (fleet-review export) |
| Confirmed names: per speaker, what the box shows and the first scene and line where the name is shown | `<chapter>/names.json` (fleet-review) |

A scene whose inputs are incomplete (a pass 1 result missing, no `lines.json`) is skipped with its reason. It is never
run on partial data.

## The join (code)

- **Lines of a scene:** the scene's lines from `lines.json`, in table order. A line's key is `event:order`. Its
  `occurrence` is the count of earlier lines in the scene with the same `label`, plus 1. This is how the mod tells
  apart a label the game shows twice.
- **Shots:** the pieces of one shot are merged (their pass 1 observations go together, in piece order). A shot's
  time is its first piece's start.
- **In-engine (`evt`) scenes, snap forward:** a shot belongs to line N when N's time minus T is at or before the shot's
  start, and line N+1's time minus T is after it. T is a config value, starting at 1.0 s. A shot before the first
  line's time minus T goes to the summary.
- **Movies:** a shot belongs to the last line whose time is at or before the shot's start; that's the line before the
  gap. A shot before the first line goes to the summary. Each movie entry gets:
  - `at`: the line's end, in seconds from the scene's start;
  - `gap`: the next line's time minus the line's end, or the scene's end after the last line.
  - A line's end is the end of its **voice**, not the subtitle's disappearance: the mod speaks after the voice.
    [NEEDS VERIFICATION in the plan: that `lines.json`'s `end` is the heard voice end; if not, the plan derives it.]
  - The scene start is the movie's **first frame**: border review places a movie's start there, and the mod's movie
    clock can only start at a movie event. Each movie scene also gets `firstLineAt` (seconds from the first frame to
    line 1), so the mod can re-anchor on a later signal.
- **Shown names** come from the confirmed `names.json`, never straight from the table (whose `speakerName` may be
  the real name, not what the box shows). For a group, they are every name first shown in an **earlier scene of
  the chapter** (scene order = the confirmed borders' time order), plus names first shown in this scene up to and
  including the anchor line. The summary uses the names up to line 1 by default; a config switch
  (`summary_before_line1`) makes it "before line 1", for when the mod plays the summary earlier (spike #1424).
- **Names to guard:** every speaker name in the table and every name the context card holds, in any form the
  `names.json` lists. If a chapter has no confirmed `names.json`, the shown list is empty: pass 2 names nobody.
- **Groups:** one group per line that has at least one shot, plus the summary group. Lines without shots get no
  group.
- **Flags** (per scene, with reasons):
  - `join-low`: an anchor line's score is under 0.6 (`fleet_segment.align.GOOD`), or a shot starts within 0.25 s of
    a boundary (a line time minus T for evt; a line time for movies).
  - `gap-overflow` (movies): an entry's `brief` would take longer than its `gap` minus a 0.5 s margin (config) at
    the provisional speech rate.
    Computed after the model answers.
  - Flagged scenes rank in fleet-review's queue. A flag never blocks the export.

## The model call

- One call per scene, **local**: `fleet-pass2 run --data <footage> --chapter ch1 --table <dir> [--scene <id>...]`.
  It's a worker-package command, so it reuses the worker's Ollama client and its model checks: the pinned digest in
  `models.lock` and the refusal of models whose card lists `thinking`.
- **Model:** the pinned pass 1 model (`qwen3-vl:8b-instruct`, ADR 0042), text only. No new model download.
  [NEEDS VERIFICATION in the plan's first task: one sample scene's text quality; if it's poor, a text model gets its
  own ADR.]
- **Prompt and schema:** `pass2-v1`. The input is a JSON bundle built by code: the scene kind, the context card,
  and, per group, its key, the pass 1 observations of its shots, and the speaker names the game has shown up to that
  line. It never includes the script text. The output schema is
  `{summary: {brief, full}, lines: [{key, brief, full}]}`.
- **Validation (code; one repair retry, as in pass 1):**
  - The keys must be exactly the requested groups: none missing, none extra.
  - Every text must be non-empty and within its cap (config): summary brief 120, summary full 400, line brief 120,
    line full 200.
  - **Names:** a text that contains a guarded name (whole word, any case) that isn't in that group's shown-names
    list is rejected.
  - **Script runs:** a text that repeats 6 or more consecutive words of the scene's script (normalised: lowercase,
    punctuation stripped) is rejected.
  - A scene that still fails after the retry is reported failed. Its old `pass2.json`, if any, stays.
- **Cache:** the bundle's SHA-256, the model digest and the prompt version form the scene's key, the same shape as
  ADR 0012's. A rerun skips scenes whose key matches the existing `pass2.json`.
- **Provisional speech rate** for `gap-overflow`: 15 characters per second (config), until it's measured at the
  player's Prism/NVDA rate.

## Files

- **`<scene>/pass2.json`** (machine output, derived text, local):
  - `scene`, `kind`, `key`, `model`, `model_digest`, `prompt_version`, `flags[]`;
  - `summary {brief, full}`;
  - `lines[]`: `{event, order, label, occurrence, shots[], brief, full}`, plus `at` and `gap` for movies;
  - `firstLineAt` for movies.
- **`<scene>/scene-card.json`** (the export for the mod, written by `fleet-review export` from the reviewed state):
  - `{scene, kind, summary {brief, full}, lines: [{event, order, label, occurrence, brief, full}]}`;
  - movie entries also carry `at` and `gap`, and a movie scene carries `firstLineAt`.
  - The mod's own folder and table format are open in its issue #1018; its tool converts these files.

## fleet-review

- A **pass 2 panel** on each scene page shows the summary (brief, full) and, per entry: the line's time, a frame at
  the first shot, the anchor's speaker, and the brief and full text. Movie entries also show `at`/`gap` and the
  overflow flag.
- **Editing:**
  - Every text can be edited. **Accept as is** and **Save** record a correction in the log against the hash of
    `pass2.json`, as cards are today.
  - The same caps, name check and script-run check apply to edits. The script check needs `--table`; without it,
    Save explains why.
- **Names page** (`/chapter/{chapter}/names`): one row per speaker in the chapter, prefilled from the table's
  `speakerName`. The maintainer records what the box shows (the name, `???`, or a descriptor) and the scene and line
  where the real name is first shown, or "never in this chapter". Confirming writes `<chapter>/names.json`; a later
  edit makes the chapter's pass 2 results stale (their key includes the names).
- **Queue reasons:** pass 2 `join-low`, `gap-overflow`, "pass 2 not reviewed", and "names not confirmed" on the
  chapter.
- **Chapter view:** a small tick on the alignment row for each line that has an entry.
- **Demo:** invented `pass2.json` files for the demo scenes, including one flagged scene. The browser check covers
  the panel (edit, cap refusal, Save) and the queue reason.

## Order of real runs

1. ADR 0052's pipeline for chapter 1: shots, pass 1, fetch.
2. `fleet-pass2 run` on **one sample evt scene and one movie**. The maintainer listens to the lengths, and the caps,
   T and the speech rate are tuned.
3. Then the rest of chapter 1.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A local runner | A fleet job (needs `derived` signing, IAM) | No leases, retries or Grafana for pass 2 | The derived path exists, or volume grows |
| One call per scene | One call per line group | One bad answer reruns the scene | Scenes outgrow the context |
| Entries merged per line | One per shot; first shot only | Detail within a line is joined into one text | Players ask for finer cues |
| Snap forward, T as config | "Last line at or before" | A wrong T misplaces cues until tuned | The timing spike measures it |
| Maintainer-confirmed names, carried across scenes | Trust the table's `speakerName`; no names at all | A few minutes per chapter, and a names page to build | The table is shown to give the box's name |
| Code-side name and script-run checks | Trusting the prompt | Some valid text rejected (a common word that is also a name) | Rejections are frequent |
| The pass 1 model for text | A dedicated text model | Possibly weaker prose | The sample scene reads badly |
| "Scene summary" in gpu-fleet | Reusing "card" | Two names for one idea across repos (documented) | - |

## Out of scope

`msg-only` scenes (chapter 0; the maintainer's decision later). The cloud broker's `derived` signing and a pass 2
worker runner. Translations (ADR 0025: later, from these English
files). The mod's table tool (#1018). pass1-v3 (the card runner).
