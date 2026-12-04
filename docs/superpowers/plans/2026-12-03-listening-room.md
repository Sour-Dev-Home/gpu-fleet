# Listening Room Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A fleet-review page, `/scene/{id}/listen`, that plays a scene's preview clip and speaks what the mod would
say, when it would say it, through the browser's speech API; with an overlap strip, an editable entries panel (hand
drafts and pass 2 corrections), a T slider that previews pass 2's join, and a measured speech rate.

**Architecture:** Pass 2's code-side rules (the join, the gap check, the text checks) go into a pure module,
`fleet_review/pass2rules.py`, pinned by golden JSON files (`review/tests/golden/pass2/`, one case per file, in pass 2's
shapes) that pass 2 will later pin its own copy to; a JS twin of the join (`static/pass2join.js`) is pinned to the same
files. `fleet_review/listen.py` reads a scene's files (lines, shots,
script table, drafts, `pass2.json`, names, speech rate, local config) into one JSON payload and writes drafts, the
speech rate and T. The page is a server-rendered shell; four plain scripts fill it: `listen-plan.js` (pure: the
schedule of what is said when, estimates, the settings summary), `listen.js` (the runtime: the speech queue with the
mod's cut rules, pacing, keys, gamepad, switches, log), `listen-strip.js` (the overlap strip) and `listen-panel.js`
(entries, T slider, speech rate, copy settings). Behaviour values come from a cited `player-model.json`.

**Tech Stack:** Python ≥ 3.11, FastAPI, pytest, uv (review package; no new dependencies); plain browser JavaScript
and SVG, Web Speech API, Web Audio, Gamepad API (no library, no npm); Node 22+ (`node:test`, `node:vm`) for the JS
rule checks; headless Microsoft Edge over CDP for the browser check and captures; ffmpeg for the demo media.

**Spec:** `docs/superpowers/specs/2026-12-03-listening-room-design.md` (binding) and `docs/adr/0054-listening-room.md`
(Accepted). Pass 2's rules come from `docs/superpowers/specs/2026-12-03-pass2-design.md` (ADR 0053; pass 2 itself is
not built). Read all three before Task 1.

## Global Constraints

**Rulings already made (2026-12-03, binding):**
1. Pass 2 is not built; the room needs its rules now. Pure Python rules live in `review/src/fleet_review/pass2rules.py`
   (draft validation: exact groups, caps, the name check, the script-run check; the join that makes a blank draft from
   `manifest.tsv` shots + `lines.json` + T). Golden cases live in `review/tests/golden/pass2/`, one case per file
   (`join-<name>.json`, `validate-<name>.json`), in the shapes of pass 2's plan (its Prerequisites table), so pass 2
   (worker package, which cannot import `fleet_review`) can pin its own copy to them. The room provides no shared
   Python module to pass 2: the golden files are the only link. The T slider re-runs the join in the browser
   (`static/pass2join.js`); `review/tools/js-check.mjs` (run by pytest through `review/tests/test_js.py`) and the
   listen browser check pin JS and Python to the same files.
2. Pass 2's values live in one file, `review/src/fleet_review/pass2-config.json`, verbatim, a flat object with exactly
   these keys: `snap_t 1.0`, `summary_brief_cap 120`, `summary_full_cap 400`, `line_brief_cap 120`,
   `line_full_cap 200`, `gap_margin 0.5`, `fallback_cps 15.0`, `low_score 0.6` (= `fleet_segment.align.GOOD`, pinned
   by a test), `near_boundary 0.25`, `script_run_words 6`, `summary_before_line1 false`. Pass 2 reads the same file
   and keys. The room's "Save T" writes only `<data>/review/pass2-config.json` (`{"snap_t": <seconds>}`), which
   `listen.load_config` lays over the defaults. Both files are checked by `pass2rules.check_config`: an unknown key is
   refused (package and data file), the package file needs every key, the data file may hold any subset. The room
   writes only the keys in `pass2rules.TUNABLE = ("snap_t",)` (0 to 3 s). The package file is never written at run time.
3. Names: when `<chapter>/names.json` is absent, nobody is shown, so every guarded name is refused. The names page
   is pass 2's scope; the room only reads `names.json`, in pass 2's shape
   `{"chapter", "speakers": [{"speaker", "box", "forms": [..], "shown_from": {"scene", "order"} | null}]}`. The names
   the room says come only from `names.json`, never from the table (the game showed "Travelling Boy" where the table
   says "Protagonist"): a line's `speaker` is what its box shows, the speaker's name from `shown_from` on, `box`
   before it, and `null` without `names.json` or an entry for the table row's `speakerName`.
4. Draft edits write `<scene>/pass2-draft.json` atomically (temp file + `os.replace`). Edits to `pass2.json` go
   to the corrections log as target `pass2` (value `{summary, lines: [{event, order, brief, full}]}`, `based_on` =
   the SHA-256 of the `pass2.json` file's bytes (not canonical JSON), `producer` = its `model`; `confirm` when
   unchanged, else `set`). `pass2.json` is never written. A correction made on another `pass2.json` is kept in the
   log but not shown (a note says so).
4a. `occurrence` is an input to the join, never computed inside it. A placed line's occurrence is 1 plus the number
   of earlier lines of the same event with the same label among the lines the recording played (`lines.json`'s
   matched lines), in table order (`pass2rules.occurrences`). Unplaced rows (unvoiced lines, untaken branches, any row
   without a time) get no occurrence. Every line entry also carries `order` (table order), so the mod can fall back
   to it. (Decided 2026-12-03 with the Metaphor session; pass 2 finds this contract.)
5. A side-by-side panel (Draft | Pass 2) is built against `pass2.json` fixtures (the demo writes one). "Run pass 2
   again" is rendered disabled with the reason, verbatim: `Pass 2 is not built yet (ADR 0053); this runs it again once it is.`
6. The script table is optional (`serve --table`). Without it, an unplaced line reads `(script table not loaded)`,
   and Save refuses with `the script-run check needs the script table: start fleet-review with --table`.
7. Demo: the demo video gets a tone track (ffmpeg lavfi `sine` gated by `volume` at every invented line's voice
   span). The movie `d1-s001` and the in-engine scene `d1-s002` get shots, invented drafts (one brief overruns its
   gap; one unvoiced line is unplaced), and `d1-s002` gets an invented `pass2.json`.

**Contracts (verbatim):**
- Routes: `GET /scene/{scene}/listen` (HTML; 404 unknown scene); `GET /api/scene/{scene}/listen` (JSON, header
  `Cache-Control: no-store`); `POST /api/scene/{scene}/draft` with `{"action": "create"}` or
  `{"action": "save", "summary", "lines"}`; `POST /api/scene/{scene}/pass2` with
  `{"action": "save", "summary", "lines", "reason"?}`; `POST /api/speech-rate` with `{voice, rate_setting, samples}`;
  `POST /api/pass2-config` with `{snap_t}`; `GET /media/cue/{name}` (files of `serve --cues <dir>` only, by allow-list).
  Unknown body keys are refused with 400; an unknown scene is 404 on every scene route.
- Files: `<scene>/pass2-draft.json` = the shape of `pass2.json` with `producer: "hand"` and `snap_t` (the T it was
  joined at); allowed keys `scene, kind, producer, snap_t, flags, summary, lines, firstLineAt`; entry keys `event,
  order, label, occurrence, shots, brief, full, at, gap`. `pass2.json` additionally allows `key, model, model_digest,
  prompt_version, names_sha256` (`producer` is allowed in both; pass 2 writes `"fleet-pass2"`).
  `<data>/review/speech-rate.json` = `{voice, rate_setting, chars_per_s, samples}` (`samples` is a count).
- Flags: `{"flag": "join-low" | "gap-overflow", "reasons": [..]}`. The golden files pin the flag kinds only; the
  room's reason texts are pinned by room-only tests in `test_pass2rules.py`.
- Text checks: `pass2rules.validate` returns `[{path, code, message}]` with pass 2's paths and codes (`schema`,
  `missing`, `extra`, `duplicate`, `empty`, `cap`, `name`, `script-run`) and the room's sentences as `message`; the
  golden files pin `(path, code)` only.
- Speech sources (the cut rules act on these names): `reading`, `description`, `summary`, `gap`, `cue`.
- `player-model.json`: `{"checked", "entries": {name: {value, decided, source, label, choices?}}}`; every entry
  cites a source; `decided: false` entries are the page's switches, their `value` the default.
- Times: `lines.json` `t`/`end` and shot starts are source-video seconds; the room's clip runs from the scene's
  effective start to its end, so clip time = source seconds − scene start. Movie `at`/`gap`/`firstLineAt` are seconds
  from the scene's start.
- Text length is counted in code points (Python `len`, JS `[...s].length`).
- Overlap warning: a speech span is in the warning colour when it was cut, or when it overlaps a voice span; the line
  reading (the name said as a box opens) and the cue are exempt, since they sit on the voice by design.
- UI strings, verbatim: close note `Box close times are estimates: the recording does not mark them, so a box is taken
  to close when the next line starts, the latest it can.`; no-voices note `No speech voices are installed, so nothing is
  spoken; the log and the strip still show what the mod would say. Add a voice in Windows Settings, Time and language,
  Speech.`; unplaced heading `N lines unplaced` (`1 line unplaced`); F with nothing in effect logs
  `F: no description in effect at this box`; T toast `T saved: 2.00 s; pass 2 reads it on its next run`.

**Repo rules:**
- Invented data and generated media only: no footage, no game text, no absolute user paths, no personal information,
  never the portfolio domain. Demo names (`Ilse`, `Bram`, `Tam`, `Wren`, `Pell`) and lines are invented.
- JavaScript sets every string with `textContent`; no `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
  `document.write` in any `listen*.js` or `pass2join.js` (a test greps). Every server value goes through `esc()`.
- Styles in `review.css` with existing tokens only; UI wording is game-neutral ("in-engine scene", "movie").
- Python 3.11 syntax, ruff line length 100 (long data rows may carry `# fmt: skip`, as `demo.py` does), no new
  dependencies, no npm packages.
- Every behaviour change has a test that fails without it; narrow tests while iterating, the full suite at the end
  (`scripts/check.sh`, Task 8). Mutation checks: `uv run --no-project scripts/mutate.py FILE FROM TO --pkg review`
  must print `CAUGHT` (it runs pytest, so JS mutants are judged through `test_js.py`).
- Conventional commit subjects. Every commit body ends with exactly these two lines:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.

**Resolutions of spec-vs-code gaps (recorded in ADR 0055, Task 8):**
- F: "a second press repeats it" is taken literally (the same text again); the undecided "which text F reads first"
  is a choice of `brief`, `full` or `brief then full`.
- `lines.json` lists heard lines only, so an unvoiced line has no time: it is an unplaced line, and its click reads
  the speaker and the full line (the spec's line reading for unvoiced lines).
- Without the table, unplaced lines are the orders missing between the scene's placed ones, text unknown.
- fleet-review's scene card holds appearances, not names, so the guarded names are the table's `speakerName`s of the
  chapter plus every speaker and form in `names.json`.
- A hand draft may hold empty texts ("not written yet"); pass 2's output and its corrections may not. This
  (`allow_empty`) and the refusal to save without the script table (code `no-script`, path `$`) are room-only: no
  golden file holds either.
- The script-run check compares within each script line (a 6-word run never spans two lines).
- Pacing "wait at boxes" applies to in-engine scenes; movies have no boxes and play as recorded.

## Review Focus

1. **A scene with no `lines.json`:** the room loads, the video plays, nothing is scheduled, the note
   `no segmenter run yet` shows, "Start a draft" is refused with a sentence naming `lines.json`. Tests: Task 3
   `test_a_scene_without_lines_json_still_plays`; Task 6 node test `no lines: only the summary, at 0`.
2. **All lines unplaced:** every table line is listed as unplaced, the draft gets only the summary group (all shots),
   no entry is scheduled. Test: Task 3 `test_a_scene_whose_lines_are_all_unplaced`.
3. **A movie with zero gaps:** voices back to back give `gap: 0.0` (never negative), the brief is flagged, and its
   spoken span is marked as over the next voice. Tests: Task 2 golden `join-movie-zero-gap.json`;
   Task 6 node test `zero gap: gap text runs over the next voice`.
4. **A brief longer than its gap:** saving flags `gap-overflow` with the numbers; the strip draws the overrun; the
   entry says how long the brief needs. Tests: Task 3 `test_a_movie_draft_flags_a_brief_longer_than_its_gap`;
   Task 7 browser check `[strip] the overrunning brief is marked`.
5. **F pressed with no description in effect:** nothing is spoken, nothing is cut, the log says why. Tests: Task 6
   node test `inEffect` and browser check `[F] with no description in effect ...`.
6. **A pressed during the summary:** the summary is cut, the video jumps to the next line's start minus 0.3 s, and the
   next box's speech replaces it. Test: Task 6 browser check `[A] A cuts the summary`.
7. **Speech API with no voices installed:** the page says so, playback and scheduling still run, every item is logged
   as not spoken, the strip stays on estimates. Test: Task 6 browser check `[no voices] ...`.
8. **A draft with unknown keys:** in a request body, 400 naming the key; in the file on disk, the payload reports
   `draft_error`, the room still plays, Save is 409. Tests: Task 3 `test_save_draft_refuses_unknown_body_keys`,
   `test_save_draft_refuses_and_leaves_the_file[unknown line key]`, `test_a_draft_file_with_unknown_keys_is_reported_not_served`.
9. **The window-close estimate is labelled:** the close note is on the page under the strip. Tests: Task 4
   `test_listen_page_carries_the_room`; Task 7 browser check `[strip] the close times are labelled as estimates`.

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `review/src/fleet_review/player-model.json` | create | the mod's behaviour, each value with its source |
| `review/src/fleet_review/pass2-config.json` | create | pass 2's provisional numbers |
| `review/src/fleet_review/pass2rules.py` | create | pure: join, gap check, names, text validation, speech rate fallback |
| `review/src/fleet_review/listen.py` | create | player model loader; a scene's room data; drafts, corrections, speech rate, T, cues |
| `review/src/fleet_review/app.py` | modify | `cues=`; the listen page, API and write routes |
| `review/src/fleet_review/cli.py` | modify | `serve --cues` |
| `review/src/fleet_review/pages.py` | modify | `listen_page`, the scene page's and chapter panel's links, assets |
| `review/src/fleet_review/demo.py` | modify | tone track, shots, drafts, `pass2.json`, an unplaced line, speakers, `d1/names.json` |
| `review/src/fleet_review/static/pass2join.js` | create | the join in the browser (T slider) |
| `review/src/fleet_review/static/listen-plan.js` | create | pure: schedule, estimates, F texts, settings text |
| `review/src/fleet_review/static/listen.js` | create | runtime: speech queue and cuts, pacing, keys, gamepad, switches, log |
| `review/src/fleet_review/static/listen-strip.js` | create | the overlap strip |
| `review/src/fleet_review/static/listen-panel.js` | create | entries panel, side by side, T slider, speech rate, copy settings |
| `review/src/fleet_review/static/chapter.js`, `review.css` | modify | panel link; room styles |
| `review/tests/golden/pass2/join-*.json`, `validate-*.json` | create | the shared golden cases, one per file, in pass 2's shapes |
| `review/tests/test_player_model.py`, `test_pass2rules.py`, `test_listen.py`, `test_js.py` | create | unit and route tests |
| `review/tests/test_pages.py`, `test_cli.py`, `test_demo.py` | modify | page HTML, `--cues`, demo |
| `review/tools/js-check.mjs` | create | Node checks of the JS rules |
| `review/tools/listen-check.mjs` | create | the room in headless Edge with stubbed speech |
| `review/tools/cdp.mjs`, `capture.mjs` | modify | keys F, A, Space; listen captures |
| `docs/adr/0055-pass2-rules-shared-with-the-listening-room.md`, `docs/adr/README.md` | create/modify | the decisions this plan makes |
| `docs/runbook.md`, `docs/learning-log.md` | modify | operations, what was learned |

Test commands (from the worktree root):
- One file: `uv run --project review pytest review/tests/<file> -q`
- All review tests: `uv run --project review pytest review/tests -q`
- JS rules: `node review/tools/js-check.mjs` (prints node:test's summary; exit 0 = pass)
- Browser: `node review/tools/listen-check.mjs` (needs uv, ffmpeg, Node 22+, Edge; prints `ALL PASS (n)`)
- Mutation: `uv run --no-project scripts/mutate.py <FILE> '<FROM>' '<TO>' --pkg review` (expects `CAUGHT`)

---

### Task 1: The player model and its loader

**Files:**
- Create: `review/src/fleet_review/player-model.json`
- Create: `review/src/fleet_review/listen.py`
- Test: `review/tests/test_player_model.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `listen.player_model() -> dict` (cached; `{"checked": str, "entries": {name: entry}}`),
  `listen.check_model(doc: dict) -> None` (raises `listen.ModelError(ValueError)`), `listen.MODEL_KEYS`.
  Entry names used by later tasks (exact): `voiced_name_every_box`, `name_once_per_scene`,
  `unvoiced_reads_speaker_and_line`, `f_reads_description_in_effect`, `f_second_press_repeats`,
  `nothing_automatic_over_voice`, `f_first_text`, `summary_mode`, `summary_when`, `cue_order`, `cue_sound`,
  `cue_tone_hz`, `cue_tone_ms`, `cue_only_on_new_description`, `a_cuts_all_speech`, `next_box_replaces`,
  `next_line_lead_s`, `window_close_stops_reading`, `window_close_stops_descriptions`, `movie_gap_text_auto`,
  `movie_summary_at_start`, `movie_pause_for_overflow`, `movie_f_reads_gap`, `movie_no_subtitle_cuts`.
  Choice strings (exact): `f_first_text`: `brief | full | brief then full`; `summary_mode`: `queue | interrupt`;
  `summary_when`: `after line 1's voice | before line 1`; `cue_order`: `before the name | after the name`;
  `cue_sound`: `tone | cue folder | off`.

- [ ] **Step 1: Write the failing test**

Create `review/tests/test_player_model.py`:

```python
"""player-model.json (ADR 0054): the mod's behaviour as the room plays it, each value with its source."""

import copy

import pytest
from fleet_review.listen import ModelError, check_model, player_model


def test_every_entry_cites_a_source_and_every_switch_has_a_default():
    entries = player_model()["entries"]
    assert len(entries) == 24
    for name, e in entries.items():
        assert e["source"].strip(), name
        assert e["label"].strip(), name
        if not e["decided"]:
            assert e["value"] is not None, name
            if isinstance(e["value"], str):
                assert e["value"] in e["choices"], name


SPEC = {  # (value, decided), as checked with the Metaphor session on 2026-12-03
    "voiced_name_every_box": (True, True),
    "name_once_per_scene": (False, False),
    "unvoiced_reads_speaker_and_line": (True, True),
    "f_reads_description_in_effect": (True, True),
    "f_second_press_repeats": (True, True),
    "nothing_automatic_over_voice": (True, True),
    "f_first_text": ("brief", False),
    "summary_mode": ("queue", False),
    "summary_when": ("after line 1's voice", False),
    "cue_order": ("before the name", False),
    "cue_sound": ("tone", False),
    "cue_tone_hz": (660, False),
    "cue_tone_ms": (120, False),
    "cue_only_on_new_description": (True, True),
    "a_cuts_all_speech": (True, True),
    "next_box_replaces": (True, True),
    "next_line_lead_s": (0.3, True),
    "window_close_stops_reading": (True, False),
    "window_close_stops_descriptions": (False, False),
    "movie_gap_text_auto": (True, False),
    "movie_summary_at_start": (True, True),
    "movie_pause_for_overflow": (False, False),
    "movie_f_reads_gap": (False, False),
    "movie_no_subtitle_cuts": (True, True),
}


def test_the_values_are_the_specs():
    entries = player_model()["entries"]
    assert set(entries) == set(SPEC)
    for name, (value, decided) in SPEC.items():
        assert (entries[name]["value"], entries[name]["decided"]) == (value, decided), name


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda e: e.pop("source"), "no source"),
        (lambda e: e.update(source="  "), "no source"),
        (lambda e: e.update(value=None), "needs a value"),
        (lambda e: e.update(colour="red"), "unknown fields"),
        (lambda e: e.update(decided="no"), "decided must be"),
        (lambda e: e.update(choices=["interrupt"]), "choices that include it"),
    ],
    ids=[
        "no source",
        "blank source",
        "no default",
        "unknown field",
        "decided not bool",
        "bad choices",
    ],
)
def test_check_model_refuses_an_entry_without_what_the_page_needs(change, message):
    doc = copy.deepcopy(player_model())
    change(doc["entries"]["summary_mode"])
    with pytest.raises(ModelError, match=message):
        check_model(doc)


def test_choices_are_for_text_values_only():
    doc = copy.deepcopy(player_model())
    doc["entries"]["cue_tone_hz"]["choices"] = [660]
    with pytest.raises(ModelError, match="text values only"):
        check_model(doc)
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `uv run --project review pytest review/tests/test_player_model.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'fleet_review.listen'`.

- [ ] **Step 3: Write the player model**

Create `review/src/fleet_review/player-model.json`:

```json
{
  "checked": "2026-12-03, with the Metaphor session",
  "entries": {
    "voiced_name_every_box": {"value": true, "decided": true, "source": "mod ADR 0031 (line reading); by ear, 2026-12-03", "label": "A voiced line says the speaker's name when its box opens, on every box"},
    "name_once_per_scene": {"value": false, "decided": false, "source": "mod issue #1408", "label": "Say a speaker's name once per scene"},
    "unvoiced_reads_speaker_and_line": {"value": true, "decided": true, "source": "mod ADR 0031 (line reading)", "label": "An unvoiced line says the speaker and the full line"},
    "f_reads_description_in_effect": {"value": true, "decided": true, "source": "mod ADR 0031", "label": "F (R3) reads the description in effect at the open box"},
    "f_second_press_repeats": {"value": true, "decided": true, "source": "mod ADR 0031", "label": "A second F press repeats it"},
    "nothing_automatic_over_voice": {"value": true, "decided": true, "source": "mod ADR 0031; speech policy #1326", "label": "Nothing automatic is spoken over a voiced line"},
    "f_first_text": {"value": "brief", "decided": false, "choices": ["brief", "full", "brief then full"], "source": "mod ADR 0031 (Proposed)", "label": "What F reads"},
    "summary_mode": {"value": "queue", "decided": false, "choices": ["queue", "interrupt"], "source": "mod ADR 0031 (Proposed); speech policy #1326", "label": "The summary"},
    "summary_when": {"value": "after line 1's voice", "decided": false, "choices": ["after line 1's voice", "before line 1"], "source": "pass 2 summary_before_line1 (ADR 0053); spike #1424", "label": "When the summary plays"},
    "cue_order": {"value": "before the name", "decided": false, "choices": ["before the name", "after the name"], "source": "mod ADR 0031 (Proposed)", "label": "The cue plays"},
    "cue_sound": {"value": "tone", "decided": false, "choices": ["tone", "cue folder", "off"], "source": "listening-room spec Q9", "label": "The cue"},
    "cue_tone_hz": {"value": 660, "decided": false, "source": "listening-room spec Q9 (a setting)", "label": "Tone pitch (Hz)"},
    "cue_tone_ms": {"value": 120, "decided": false, "source": "listening-room spec Q9 (a setting)", "label": "Tone length (ms)"},
    "cue_only_on_new_description": {"value": true, "decided": true, "source": "mod ADR 0031", "label": "The cue plays only on a box where a new description starts"},
    "a_cuts_all_speech": {"value": true, "decided": true, "source": "mod issues #1336, #1413 (PressWait)", "label": "A stops everything the mod is saying"},
    "next_box_replaces": {"value": true, "decided": true, "source": "mod issues #1336, #1413 (PressWait)", "label": "The next box's speech replaces it"},
    "next_line_lead_s": {"value": 0.3, "decided": true, "source": "listening-room spec Q7", "label": "A jumps to the next line's start minus this many seconds"},
    "window_close_stops_reading": {"value": true, "decided": false, "source": "mod issue #676 (windowCloseStop)", "label": "A closing box stops its line reading"},
    "window_close_stops_descriptions": {"value": false, "decided": false, "source": "mod issue #676; listening-room spec", "label": "A closing box also stops descriptions and the summary"},
    "movie_gap_text_auto": {"value": true, "decided": false, "source": "pass 2 proposal (ADR 0053)", "label": "Movie gap text plays by itself at its time"},
    "movie_summary_at_start": {"value": true, "decided": true, "source": "mod ADR 0027 (holding the movie, #1356, is unverified)", "label": "A movie's summary plays at its start"},
    "movie_pause_for_overflow": {"value": false, "decided": false, "source": "mod issue #809", "label": "Pause the movie while gap text runs over"},
    "movie_f_reads_gap": {"value": false, "decided": false, "source": "listening-room spec (Metaphor session, 2026-12-03)", "label": "F during a movie reads the current gap text"},
    "movie_no_subtitle_cuts": {"value": true, "decided": true, "source": "mod ADR 0027: the mod sees no movie subtitles", "label": "Only a pad press cuts gap text"}
  }
}
```

- [ ] **Step 4: Write the loader**

Create `review/src/fleet_review/listen.py`:

```python
"""The listening room's data (ADR 0054): the player model, a scene's lines and entries, hand drafts, pass 2
corrections, the speech rate and the tuned T.

player-model.json is a second copy of the mod's rules; each value cites the mod ADR, issue or file it comes from, so
drift is visible. Undecided values are the page's switches, their value the default.
"""

import json
from functools import cache
from importlib import resources

MODEL_KEYS = {"value", "decided", "source", "label", "choices"}


class ModelError(ValueError):
    """player-model.json is missing something the page needs; the message names the entry."""


def check_model(doc: dict) -> None:
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(entries, dict) or not entries:
        raise ModelError("player-model.json has no entries")
    for name, e in entries.items():
        if not isinstance(e, dict):
            raise ModelError(f"{name}: not an object")
        extra = set(e) - MODEL_KEYS
        if extra:
            raise ModelError(f"{name}: unknown fields {sorted(extra)}")
        if not isinstance(e.get("source"), str) or not e["source"].strip():
            raise ModelError(f"{name}: no source")
        if not isinstance(e.get("label"), str) or not e["label"].strip():
            raise ModelError(f"{name}: no label")
        if not isinstance(e.get("decided"), bool):
            raise ModelError(f"{name}: decided must be true or false")
        value = e.get("value")
        if value is None or not isinstance(value, bool | int | float | str):
            raise ModelError(f"{name}: needs a value (the default)")
        if isinstance(value, str):
            choices = e.get("choices")
            if not isinstance(choices, list) or value not in choices:
                raise ModelError(f"{name}: a text value needs choices that include it")
        elif "choices" in e:
            raise ModelError(f"{name}: choices are for text values only")


@cache
def player_model() -> dict:
    raw = resources.files("fleet_review").joinpath("player-model.json").read_text(encoding="utf-8")
    doc = json.loads(raw)
    check_model(doc)
    return doc
```

- [ ] **Step 5: Run the test and a mutant**

Run: `uv run --project review pytest review/tests/test_player_model.py -q`
Expected: PASS (9 passed).

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py 'or not e["source"].strip()' '' --pkg review`
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/player-model.json review/src/fleet_review/listen.py review/tests/test_player_model.py
git commit -F - <<'EOF'
feat(review): player model for the listening room (ADR 0054)

The mod's behaviour as the room plays it, each value citing its mod ADR or
issue; undecided values become switches with their defaults.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 2: Pass 2's rules, golden cases and the JS join

**Files:**
- Create: `review/src/fleet_review/pass2-config.json`
- Create: `review/src/fleet_review/pass2rules.py`
- Create: `review/tests/golden/pass2/join-*.json` (7 files) and `review/tests/golden/pass2/validate-*.json` (15 files)
- Create: `review/src/fleet_review/static/pass2join.js`
- Create: `review/tools/js-check.mjs`
- Test: `review/tests/test_pass2rules.py`, `review/tests/test_js.py`

**Interfaces:**
- Consumes: nothing. The golden files' shapes are pass 2's (`git show docs/pass2-plan:docs/superpowers/plans/2026-12-03-pass2.md`,
  "Prerequisites"): pass 2's `worker/tests/test_pass2_golden.py` reads them with `Pass2Config(**case["config"])`.
  - Join: `{config, kind, scene: {start, end}, lines: [{event, order, t, end, score, label, occurrence}],
    shots: [{shot, start}], expect: {summary: [shot...], groups: [{key, shots, at, gap}], firstLineAt, flags:
    [kind...]}}` (`at`, `gap` and `firstLineAt` are `null` for an in-engine scene; `flags` compared as a sorted set).
  - Validation: `{config, groups: [key...], shown: {summary: [...], <key>: [...]}, guarded: [...], script: [line
    text...], doc, expect: [{path, code}]}`; `doc` is pass 2's answer shape `{summary: {brief, full}, lines: [{key,
    brief, full}]}`; `expect` compared as a sorted list.
  - `config` holds only the keys a case changes (a subset of the config file's keys; `{}` for none).
- Produces (Python, `fleet_review.pass2rules`):
  - `CONFIG_KEYS` (the 11 keys, in file order); `TUNABLE = ("snap_t",)`; `check_config(doc, where: str, partial:
    bool) -> dict` (raises `ValueError`: not an object, `unknown keys: ...`, `missing keys: ...` unless partial, a
    wrong type); `defaults() -> dict` (the package file, every key); `key_of(event: str, order: int) -> str`
    (`"event:order"`)
  - `merge_shots(rows: list[dict]) -> list[dict]`: manifest rows `{shot, piece, start}` (strings or numbers) →
    `[{"shot": int, "start": float}]` in shot order, each shot's first piece
  - `occurrences(lines: list[dict]) -> list[dict]`: the played lines in table order, each copied with `occurrence`
    (Global Constraints 4a; `None` when `label` is `None`)
  - `join(kind, scene_start, scene_end, lines, shots, cfg) -> dict`: `lines` = `[{event, order, t, end, score,
    label, occurrence}]` (`label` and `occurrence` may be `None`; `occurrence` is copied, never computed; extra keys
    ignored), `shots` = `merge_shots` output, `cfg` has `snap_t`, `low_score`, `near_boundary`. Returns
    `{"summary": {"shots": [int]}, "lines": [{event, order, label, occurrence, shots, (at, gap for movies)}],
    "flags": [..], ("firstLineAt" for a movie with lines)}`
  - `expect_of(result: dict) -> dict`: a join result in the golden `expect` shape
  - `overflows(brief: str, gap: float, cps: float, margin: float) -> bool`;
    `gap_flags(lines: list[dict], cps: float, margin: float) -> list[dict]`;
    `speech_cps(rate: dict | None, cfg: dict) -> float`
  - `guarded_names(table_speakers: list[str], names: list[dict] | None) -> list[str]`;
    `shown_names(names, scene_order: list[str], scene: str, first_order: int | None, keys: list[tuple[str, int]],
    before_line1: bool) -> dict[str, list[str]]` (`{}` when `names` is `None`; reads `shown_from`)
  - `texts_problem(texts) -> str | None` (the room's texts `{summary: {brief, full}, lines: [{event, order, brief,
    full}]}`: a sentence when they are not that shape); `as_doc(texts) -> dict` (the same texts in pass 2's answer
    shape, `lines: [{key, brief, full}]`)
  - `validate(doc, groups, shown, guarded, script, cfg, *, allow_empty=False) -> list[dict]`: `[{path, code,
    message}]`, `[]` when fine; `script` = the scene's script lines or `None` (then one room-only `no-script`
    problem at `$`); `NO_SCRIPT` (its message)
- Produces (JS, `globalThis.Pass2Join`): `join(kind, sceneStart, sceneEnd, lines, shots, cfg)` (same result),
  `expectOf(result)`, `overflows(brief, gap, cps, margin)`, `keyOf(x)`, `chars(s)`.
- Produces (tools): `review/tools/js-check.mjs` exporting `load(...files)` (runs static files in a `vm` context).

- [ ] **Step 1: Write the golden cases**

Pass 2's shapes (Interfaces above). Each file is one case, named for what it pins; times are source-video seconds;
every id, label and time is invented. The file name (without `.json`) is the test id in both packages. JSON
formatting is free; the keys and values below are exact.

Create `review/tests/golden/pass2/join-evt-snap.json` (snap forward at T = 1.0 s; a weak anchor with a shot):

```json
{
  "config": {"snap_t": 1.0},
  "kind": "evt",
  "scene": {"start": 12.0, "end": 34.0},
  "lines": [
    {"event": "demo_002", "order": 3, "t": 14.0, "end": 17.5, "score": 0.88, "label": "ilse", "occurrence": 1},
    {"event": "demo_002", "order": 4, "t": 21.0, "end": 24.0, "score": 0.47, "label": "bram", "occurrence": 1},
    {"event": "demo_002", "order": 5, "t": 28.0, "end": 31.5, "score": 0.93, "label": "ilse", "occurrence": 2}
  ],
  "shots": [{"shot": 1, "start": 12.0}, {"shot": 2, "start": 18.0}, {"shot": 3, "start": 26.5}],
  "expect": {
    "summary": [1],
    "groups": [
      {"key": "demo_002:3", "shots": [2], "at": null, "gap": null},
      {"key": "demo_002:4", "shots": [3], "at": null, "gap": null}
    ],
    "firstLineAt": null,
    "flags": ["join-low"]
  }
}
```

Create `review/tests/golden/pass2/join-evt-snap-t2.json` (T = 2.0 s moves shots to the next line; a shot on a
boundary is flagged):

```json
{
  "config": {"snap_t": 2.0},
  "kind": "evt",
  "scene": {"start": 12.0, "end": 34.0},
  "lines": [
    {"event": "demo_002", "order": 3, "t": 14.0, "end": 17.5, "score": 0.88, "label": "ilse", "occurrence": 1},
    {"event": "demo_002", "order": 4, "t": 21.0, "end": 24.0, "score": 0.47, "label": "bram", "occurrence": 1},
    {"event": "demo_002", "order": 5, "t": 28.0, "end": 31.5, "score": 0.93, "label": "ilse", "occurrence": 2}
  ],
  "shots": [{"shot": 1, "start": 12.0}, {"shot": 2, "start": 18.0}, {"shot": 3, "start": 26.5}],
  "expect": {
    "summary": [],
    "groups": [
      {"key": "demo_002:3", "shots": [1, 2], "at": null, "gap": null},
      {"key": "demo_002:5", "shots": [3], "at": null, "gap": null}
    ],
    "firstLineAt": null,
    "flags": ["join-low"]
  }
}
```

Create `review/tests/golden/pass2/join-movie.json` (a shot goes to the line before the gap; `at` and `gap` from the
scene's first frame):

```json
{
  "config": {},
  "kind": "movie",
  "scene": {"start": 100.0, "end": 112.0},
  "lines": [
    {"event": "demo_001", "order": 1, "t": 103.0, "end": 106.2, "score": 0.91, "label": "ilse", "occurrence": 1},
    {"event": "demo_001", "order": 2, "t": 107.5, "end": 110.0, "score": 0.84, "label": "bram", "occurrence": 1}
  ],
  "shots": [{"shot": 1, "start": 100.0}, {"shot": 2, "start": 104.0}, {"shot": 3, "start": 108.5}],
  "expect": {
    "summary": [1],
    "groups": [
      {"key": "demo_001:1", "shots": [2], "at": 6.2, "gap": 1.3},
      {"key": "demo_001:2", "shots": [3], "at": 10.0, "gap": 2.0}
    ],
    "firstLineAt": 3.0,
    "flags": []
  }
}
```

Create `review/tests/golden/pass2/join-movie-zero-gap.json` (voices back to back leave a zero gap, never a negative
one):

```json
{
  "config": {},
  "kind": "movie",
  "scene": {"start": 0.0, "end": 8.0},
  "lines": [
    {"event": "demo_009", "order": 1, "t": 2.0, "end": 5.0, "score": 0.9, "label": "ilse", "occurrence": 1},
    {"event": "demo_009", "order": 2, "t": 4.8, "end": 8.0, "score": 0.9, "label": "ilse", "occurrence": 2}
  ],
  "shots": [{"shot": 1, "start": 0.0}, {"shot": 2, "start": 3.0}, {"shot": 3, "start": 6.0}],
  "expect": {
    "summary": [1],
    "groups": [
      {"key": "demo_009:1", "shots": [2], "at": 5.0, "gap": 0.0},
      {"key": "demo_009:2", "shots": [3], "at": 8.0, "gap": 0.0}
    ],
    "firstLineAt": 2.0,
    "flags": []
  }
}
```

Create `review/tests/golden/pass2/join-evt-no-lines.json` (no line of the scene was placed: every shot is the
summary's):

```json
{
  "config": {},
  "kind": "evt",
  "scene": {"start": 50.0, "end": 60.0},
  "lines": [],
  "shots": [{"shot": 1, "start": 50.0}, {"shot": 2, "start": 55.0}],
  "expect": {"summary": [1, 2], "groups": [], "firstLineAt": null, "flags": []}
}
```

Create `review/tests/golden/pass2/join-evt-table-order.json` (table order is not time order; the room assigns by
time):

```json
{
  "config": {},
  "kind": "evt",
  "scene": {"start": 9.0, "end": 25.0},
  "lines": [
    {"event": "demo_010", "order": 1, "t": 20.0, "end": 21.0, "score": 0.9, "label": "wren", "occurrence": 1},
    {"event": "demo_010", "order": 2, "t": 10.0, "end": 11.0, "score": 0.9, "label": "wren", "occurrence": 2}
  ],
  "shots": [{"shot": 1, "start": 9.5}, {"shot": 2, "start": 19.5}],
  "expect": {
    "summary": [],
    "groups": [
      {"key": "demo_010:1", "shots": [2], "at": null, "gap": null},
      {"key": "demo_010:2", "shots": [1], "at": null, "gap": null}
    ],
    "firstLineAt": null,
    "flags": []
  }
}
```

Create `review/tests/golden/pass2/join-evt-no-labels.json` (without the script table there are no labels, so no
occurrence either):

```json
{
  "config": {},
  "kind": "evt",
  "scene": {"start": 10.0, "end": 20.0},
  "lines": [
    {"event": "demo_011", "order": 1, "t": 12.0, "end": 13.0, "score": 0.9, "label": null, "occurrence": null}
  ],
  "shots": [{"shot": 1, "start": 10.0}, {"shot": 2, "start": 12.9}],
  "expect": {
    "summary": [1],
    "groups": [{"key": "demo_011:1", "shots": [2], "at": null, "gap": null}],
    "firstLineAt": null,
    "flags": []
  }
}
```

Create `review/tests/golden/pass2/validate-valid.json` (the base every other validation file starts from):

```json
{
  "config": {},
  "groups": ["demo_002:3", "demo_002:4"],
  "shown": {"summary": [], "demo_002:3": ["Ilse"], "demo_002:4": ["Ilse"]},
  "guarded": ["Bram", "Ilse"],
  "script": ["Morning came late to the square.", "Someone left the clock tower open."],
  "doc": {
    "summary": {
      "brief": "A courier waits in a square of colour bars.",
      "full": "Morning light over a test-pattern square; a courier in a red scarf waits by a clock tower whose face shows colour bars."
    },
    "lines": [
      {"key": "demo_002:3", "brief": "The courier sets a satchel down.", "full": "The courier sets a satchel on the cobbles and looks up at the clock."},
      {"key": "demo_002:4", "brief": "Bars of colour fill the clock face.", "full": "The clock face fills with bars of colour, and its hands stop."}
    ]
  },
  "expect": []
}
```

Create each file below as a copy of `validate-valid.json` with exactly the one change listed (a JSON path into the
file, then the new value) and the `expect` listed. No case uses an apostrophe or a script run across two script lines:
the two copies' word splits differ there (ADR 0055 records it), and a golden file pins only what both must agree on.

| File | Change | `expect` |
|---|---|---|
| `validate-missing-and-extra.json` | `doc.lines[1].key` = `"demo_002:5"` | `[{"path": "$.lines[1]", "code": "extra"}, {"path": "$.lines[key=demo_002:4]", "code": "missing"}]` |
| `validate-duplicate.json` | `doc.lines[1].key` = `"demo_002:3"` | `[{"path": "$.lines[1]", "code": "duplicate"}, {"path": "$.lines[key=demo_002:4]", "code": "missing"}]` |
| `validate-unknown-line-field.json` | `doc.lines[0].colour` = `"red"` (added) | `[{"path": "$", "code": "schema"}]` |
| `validate-unknown-top-field.json` | `doc.notes` = `"x"` (added) | `[{"path": "$", "code": "schema"}]` |
| `validate-over-cap.json` | `config` = `{"summary_brief_cap": 10}`; `doc.summary.brief` = `"Twelve chars"` | `[{"path": "$.summary.brief", "code": "cap"}]` |
| `validate-empty.json` | `doc.lines[1].full` = `""` | `[{"path": "$.lines[1].full", "code": "empty"}]` |
| `validate-spaces-are-empty.json` | `doc.summary.full` = `"   "` | `[{"path": "$.summary.full", "code": "empty"}]` |
| `validate-unshown-name.json` | `doc.summary.brief` = `"Ilse waits by the clock."` | `[{"path": "$.summary.brief", "code": "name"}]` |
| `validate-shown-name-and-name-in-a-word.json` | `doc.lines[0].brief` = `"Ilse passes the Bramble Inn."` | `[]` |
| `validate-name-in-capitals.json` | `doc.lines[1].full` = `"BRAM turns away."` | `[{"path": "$.lines[1].full", "code": "name"}]` |
| `validate-no-names-file.json` | `shown` = `{}`; `doc.lines[0].brief` = `"Ilse passes the gate."` | `[{"path": "$.lines[0].brief", "code": "name"}]` |
| `validate-script-run.json` | `doc.lines[0].full` = `"Morning came late to the square, again."` | `[{"path": "$.lines[0].full", "code": "script-run"}]` |
| `validate-five-script-words.json` | `doc.lines[0].full` = `"It came late to the square."` | `[]` |
| `validate-punctuation-and-case.json` | `doc.lines[1].brief` = `"Someone, left the clock tower OPEN."` | `[{"path": "$.lines[1].brief", "code": "script-run"}]` |

The room-only cases (an empty text in a hand draft, no script table, the sentences) are unit tests in Step 2, not
golden files: pass 2 has no hand drafts and always has the script.

- [ ] **Step 2: Write the failing tests**

Create `review/tests/test_pass2rules.py`:

```python
"""Pass 2's code-side rules (ADR 0053, 0055), pinned to the golden files pass 2 will share.

The golden files (review/tests/golden/pass2/) are in pass 2's shapes and pin what both copies must agree on: the
join's groups and flag kinds, the validation's paths and codes. The room's own words (flag reasons, messages) and its
room-only rules (empty hand-draft texts, no script table) are pinned by the unit tests further down."""

import json
import re
from pathlib import Path

import pytest
from fleet_review import pass2rules

GOLDEN = Path(__file__).parent / "golden" / "pass2"
JOIN = sorted(GOLDEN.glob("join-*.json"))
VALIDATE = sorted(GOLDEN.glob("validate-*.json"))


def case_of(path: Path) -> tuple[dict, dict]:
    """A golden case and the config it runs with: the defaults with the case's keys laid over them."""
    case = json.loads(path.read_text(encoding="utf-8"))
    over = pass2rules.check_config(case["config"], path.name, partial=True)
    return case, {**pass2rules.defaults(), **over}


def test_the_golden_files_are_there():
    assert len(JOIN) == 7 and len(VALIDATE) == 15


@pytest.mark.parametrize("path", JOIN, ids=lambda p: p.stem)
def test_join_matches_the_golden_file(path):
    case, cfg = case_of(path)
    got = pass2rules.join(
        case["kind"],
        case["scene"]["start"],
        case["scene"]["end"],
        case["lines"],
        case["shots"],
        cfg,
    )
    want = case["expect"]
    assert pass2rules.expect_of(got) == {**want, "flags": sorted(want["flags"])}


@pytest.mark.parametrize("path", VALIDATE, ids=lambda p: p.stem)
def test_validation_matches_the_golden_file(path):
    case, cfg = case_of(path)
    got = pass2rules.validate(
        case["doc"], case["groups"], case["shown"], case["guarded"], case["script"], cfg
    )
    assert sorted((p["path"], p["code"]) for p in got) == sorted(
        (x["path"], x["code"]) for x in case["expect"]
    )


def test_config_defaults_are_the_spec_values():
    assert pass2rules.defaults() == {
        "snap_t": 1.0,
        "summary_brief_cap": 120,
        "summary_full_cap": 400,
        "line_brief_cap": 120,
        "line_full_cap": 200,
        "gap_margin": 0.5,
        "fallback_cps": 15.0,
        "low_score": 0.6,
        "near_boundary": 0.25,
        "script_run_words": 6,
        "summary_before_line1": False,
    }
    assert tuple(pass2rules.defaults()) == pass2rules.CONFIG_KEYS


def test_check_config_refuses_unknown_keys_and_wants_every_key_in_the_package_file():
    with pytest.raises(ValueError, match="unknown keys: T"):
        pass2rules.check_config({"T": 1.0}, "x.json", partial=True)
    whole = pass2rules.defaults()
    del whole["gap_margin"]
    with pytest.raises(ValueError, match="missing keys: gap_margin"):
        pass2rules.check_config(whole, "x.json", partial=False)
    assert pass2rules.check_config({"snap_t": 2}, "x.json", partial=True) == {"snap_t": 2}


@pytest.mark.parametrize(
    "doc",
    [[], {"snap_t": True}, {"snap_t": "1"}, {"low_score": -1}, {"summary_before_line1": 1}],
)
def test_check_config_refuses_a_wrong_type(doc):
    with pytest.raises(ValueError):
        pass2rules.check_config(doc, "x.json", partial=True)


def test_low_score_is_the_segmenters_good_threshold():
    align = Path(__file__).parents[2] / "segmenter" / "src" / "fleet_segment" / "align.py"
    good = re.search(r"^GOOD = ([\d.]+)", align.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    assert pass2rules.defaults()["low_score"] == float(good)


def test_merge_shots_takes_each_shots_first_piece():
    rows = [
        {"shot": "002", "piece": "2", "start": "49.000"},
        {"shot": "001", "piece": "1", "start": "10.000"},
        {"shot": "002", "piece": "1", "start": "20.000"},
    ]
    assert pass2rules.merge_shots(rows) == [{"shot": 1, "start": 10.0}, {"shot": 2, "start": 20.0}]


def test_overflows_counts_characters_against_the_gap_less_its_margin():
    assert not pass2rules.overflows("x" * 15, 1.5, 15.0, 0.5)  # 1.0 s in 1.0 s
    assert pass2rules.overflows("x" * 16, 1.5, 15.0, 0.5)
    assert not pass2rules.overflows(
        "😀" * 15, 1.5, 15.0, 0.5
    )  # characters, not bytes or UTF-16 units


def test_gap_flags_name_the_entry_and_the_numbers():
    lines = [
        {"event": "e", "order": 1, "brief": "x" * 30, "gap": 1.3},
        {"event": "e", "order": 2, "brief": "short", "gap": 2.0},
        {"event": "e", "order": 3, "brief": "", "gap": 0.0},
        {"event": "e", "order": 4, "brief": "no gap: an in-engine entry"},
    ]
    assert pass2rules.gap_flags(lines, 15.0, 0.5) == [
        {
            "flag": "gap-overflow",
            "reasons": ["line e:1: the brief needs 2.0 s; the gap is 1.3 s less a 0.5 s margin"],
        }
    ]


@pytest.mark.parametrize(
    "rate, want",
    [
        (None, 15.0),
        ({"chars_per_s": 13.5}, 13.5),
        ({"chars_per_s": 0}, 15.0),
        ({"chars_per_s": True}, 15.0),
        ({"chars_per_s": "fast"}, 15.0),
        ({"chars_per_s": float("nan")}, 15.0),
    ],
)
def test_speech_cps_falls_back_to_the_provisional_rate(rate, want):
    assert pass2rules.speech_cps(rate, pass2rules.defaults()) == want


EVT = [
    {"event": "demo_002", "order": 3, "t": 14.0, "end": 17.5, "score": 0.88, "label": "ilse", "occurrence": 1},
    {"event": "demo_002", "order": 4, "t": 21.0, "end": 24.0, "score": 0.47, "label": "bram", "occurrence": 1},
    {"event": "demo_002", "order": 5, "t": 28.0, "end": 31.5, "score": 0.93, "label": "ilse", "occurrence": 2},
]  # fmt: skip
EVT_SHOTS = [{"shot": 1, "start": 12.0}, {"shot": 2, "start": 18.0}, {"shot": 3, "start": 26.5}]


@pytest.mark.parametrize(
    "snap_t, reasons",
    [
        (1.0, ["line demo_002:4 scores 0.47, under 0.6"]),
        (2.0, ["shot 1 starts 0.00 s from line demo_002:3's boundary"]),
    ],
)
def test_join_low_reasons_name_the_line_and_the_numbers(snap_t, reasons):
    cfg = {**pass2rules.defaults(), "snap_t": snap_t}
    got = pass2rules.join("evt", 12.0, 34.0, EVT, EVT_SHOTS, cfg)
    assert got["flags"] == [{"flag": "join-low", "reasons": reasons}]


def test_join_copies_occurrence_and_never_counts_it():
    lines = [dict(x, occurrence=7) for x in EVT]
    got = pass2rules.join("evt", 12.0, 34.0, lines, EVT_SHOTS, pass2rules.defaults())
    assert [(g["order"], g["label"], g["occurrence"]) for g in got["lines"]] == [
        (3, "ilse", 7),
        (4, "bram", 7),
    ]


def test_occurrences_count_earlier_played_lines_of_the_event_with_the_label():
    lines = [
        {"event": "e1", "order": 5, "label": "tam"},
        {"event": "e1", "order": 1, "label": "tam"},
        {"event": "e1", "order": 3, "label": "wren"},
        {"event": "e2", "order": 1, "label": "tam"},
        {"event": "e1", "order": 7, "label": None},
    ]
    got = pass2rules.occurrences(lines)
    # orders 2, 4 and 6 may be tam's too: rows the recording did not play never count
    assert [(x["event"], x["order"], x["occurrence"]) for x in got] == [
        ("e1", 1, 1),
        ("e1", 3, 1),
        ("e1", 5, 2),
        ("e1", 7, None),
        ("e2", 1, 1),
    ]


TEXTS = {
    "summary": {"brief": "A grey yard.", "full": "A grey yard at dusk."},
    "lines": [{"event": "e1", "order": 3, "brief": "A cart.", "full": "A cart rolls in."}],
}


def test_the_rooms_texts_become_pass2s_answer_shape():
    assert pass2rules.texts_problem(TEXTS) is None
    assert pass2rules.as_doc(TEXTS) == {
        "summary": {"brief": "A grey yard.", "full": "A grey yard at dusk."},
        "lines": [{"key": "e1:3", "brief": "A cart.", "full": "A cart rolls in."}],
    }


@pytest.mark.parametrize(
    "texts, sentence",
    [
        ({**TEXTS, "notes": "x"}, "the texts are {summary, lines}"),
        (
            {**TEXTS, "lines": [{**TEXTS["lines"][0], "colour": "red"}]},
            "a line entry is {event, order, brief, full}; unknown: colour",
        ),
        ({**TEXTS, "summary": {"brief": "x"}}, "summary is {brief, full}, both text"),
    ],
)
def test_texts_problem_says_what_shape_the_room_sends(texts, sentence):
    assert pass2rules.texts_problem(texts) == sentence


def test_validate_messages_are_the_rooms_sentences():
    doc = {"summary": {"brief": "x" * 121, "full": "Ilse waits."}, "lines": []}
    got = pass2rules.validate(doc, ["e1:3"], {}, ["Ilse"], [], pass2rules.defaults())
    assert [(p["code"], p["message"]) for p in got] == [
        ("missing", "missing entry: e1:3"),
        ("cap", "summary brief is 121 characters; the cap is 120"),
        ("name", "summary full names Ilse, whom the game has not shown yet"),
    ]


def test_a_hand_draft_may_keep_a_text_empty():
    doc = pass2rules.as_doc({**TEXTS, "lines": [{**TEXTS["lines"][0], "full": ""}]})
    cfg = pass2rules.defaults()
    assert pass2rules.validate(doc, ["e1:3"], {}, [], [], cfg, allow_empty=True) == []
    assert [p["path"] for p in pass2rules.validate(doc, ["e1:3"], {}, [], [], cfg)] == [
        "$.lines[0].full"
    ]


def test_without_the_script_table_saving_is_refused_with_the_reason():
    doc = pass2rules.as_doc(TEXTS)
    got = pass2rules.validate(doc, ["e1:3"], {}, [], None, pass2rules.defaults())
    assert got == [{"path": "$", "code": "no-script", "message": pass2rules.NO_SCRIPT}]
    assert pass2rules.NO_SCRIPT == (
        "the script-run check needs the script table: start fleet-review with --table"
    )


NAMES = [
    {"speaker": "Ilse", "box": "???", "forms": ["the archivist"],
     "shown_from": {"scene": "d1-s001", "order": 1}},
    {"speaker": "Bram", "box": "Courier", "forms": [], "shown_from": {"scene": "d1-s002", "order": 4}},
    {"speaker": "Wren", "box": "???", "forms": [], "shown_from": None},
]  # fmt: skip
ORDER = ["d1-s001", "d1-s002", "d1-s003"]


def test_shown_names_carry_across_scenes_and_stop_at_the_anchor():
    keys = [("demo_002", 3), ("demo_002", 4)]
    shown = pass2rules.shown_names(NAMES, ORDER, "d1-s002", 3, keys, before_line1=False)
    assert shown == {
        "summary": ["Ilse", "the archivist"],
        "demo_002:3": ["Ilse", "the archivist"],
        "demo_002:4": ["Bram", "Ilse", "the archivist"],
    }


def test_summary_before_line1_leaves_out_a_name_first_shown_on_line_1():
    names = [
        {
            "speaker": "Bram",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s002", "order": 3},
        }
    ]
    after = pass2rules.shown_names(names, ORDER, "d1-s002", 3, [], before_line1=False)
    before = pass2rules.shown_names(names, ORDER, "d1-s002", 3, [], before_line1=True)
    assert after["summary"] == ["Bram"] and before["summary"] == []


def test_without_a_names_file_nobody_is_shown():
    keys = [("demo_002", 3)]
    assert pass2rules.shown_names(None, ORDER, "d1-s002", 3, keys, before_line1=False) == {}


def test_guarded_names_join_the_table_and_the_names_file():
    got = pass2rules.guarded_names(["Ilse", "Ilse", " ", "Bram"], NAMES)
    assert got == ["Bram", "Ilse", "the archivist", "Wren"]
```

Create `review/tests/test_js.py`:

```python
"""The browser-side rules run in Node against the same golden cases (review/tools/js-check.mjs)."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
CHECK = Path(__file__).parents[1] / "tools" / "js-check.mjs"


@pytest.mark.skipif(NODE is None, reason="Node 22+ runs the JS rule checks")
def test_js_rules_pass_their_golden_and_unit_checks():
    r = subprocess.run([NODE, str(CHECK)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-4000:]
```

Create `review/tools/js-check.mjs`:

```js
// The browser-side rules in Node (ADR 0055): pass2join.js against the golden files fleet_review/pass2rules.py and
// pass 2 share, and listen-plan.js's unit checks. No npm packages.
//   node review/tools/js-check.mjs        (Node 22+; review/tests/test_js.py runs it under pytest)
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const REVIEW = join(dirname(fileURLToPath(import.meta.url)), "..");
const STATIC = join(REVIEW, "src", "fleet_review", "static");
const GOLDEN = join(REVIEW, "tests", "golden", "pass2");
const DEFAULTS = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "pass2-config.json"), "utf8"));
const JOIN_FILES = readdirSync(GOLDEN).filter(f => /^join-.*\.json$/.test(f)).sort();

// Each static file is a classic script that sets a global; run them in a fresh context, as a page would.
export function load(...files) {
  const ctx = vm.createContext({});
  for (const f of files) vm.runInContext(readFileSync(join(STATIC, f), "utf8"), ctx, { filename: f });
  return ctx;
}
const plain = x => JSON.parse(JSON.stringify(x)); // objects from the vm's realm, compared as data

const { Pass2Join } = load("pass2join.js");
test("the join golden files are there", () => assert.equal(JOIN_FILES.length, 7));
for (const f of JOIN_FILES) {
  const c = JSON.parse(readFileSync(join(GOLDEN, f), "utf8"));
  test(`join: ${f}`, () => {
    const got = Pass2Join.join(c.kind, c.scene.start, c.scene.end, c.lines, c.shots, { ...DEFAULTS, ...c.config });
    assert.deepStrictEqual(plain(Pass2Join.expectOf(got)), { ...c.expect, flags: [...c.expect.flags].sort() });
  });
}

test("join copies occurrence and never counts it", () => {
  const lines = [{ event: "e1", order: 1, t: 2, end: 3, score: 0.9, label: "tam", occurrence: 7 }];
  const got = plain(Pass2Join.join("evt", 0, 10, lines, [{ shot: 1, start: 2 }], DEFAULTS));
  assert.equal(got.lines[0].occurrence, 7);
});

test("overflows: characters over the speech rate against the gap less its margin", () => {
  assert.equal(Pass2Join.overflows("x".repeat(15), 1.5, 15, 0.5), false); // 1.0 s in 1.0 s
  assert.equal(Pass2Join.overflows("x".repeat(16), 1.5, 15, 0.5), true);
  assert.equal(Pass2Join.overflows("😀".repeat(15), 1.5, 15, 0.5), false); // code points, as Python's len()
});
```

- [ ] **Step 3: Run them to make sure they fail**

Run: `uv run --project review pytest review/tests/test_pass2rules.py review/tests/test_js.py -q`
Expected: FAIL: `ImportError: cannot import name 'pass2rules'`, and `test_js` fails with Node's
`ENOENT ... pass2join.js` (or is skipped where Node is missing).

- [ ] **Step 4: Write the config and the rules**

Create `review/src/fleet_review/pass2-config.json`:

```json
{
  "snap_t": 1.0,
  "summary_brief_cap": 120,
  "summary_full_cap": 400,
  "line_brief_cap": 120,
  "line_full_cap": 200,
  "gap_margin": 0.5,
  "fallback_cps": 15.0,
  "low_score": 0.6,
  "near_boundary": 0.25,
  "script_run_words": 6,
  "summary_before_line1": false
}
```

Create `review/src/fleet_review/pass2rules.py`:

```python
"""Pass 2's code-side rules (ADR 0053), shared with the listening room (ADR 0054, 0055).

Pure functions over plain data: the join (shots to lines), the gap check, the names and the text checks. Pass 2 runs
in the worker package, which cannot import fleet-review: it keeps its own copy of these rules, and both copies are
pinned to the same golden files (review/tests/golden/pass2/join-*.json and validate-*.json, in pass 2's shapes), the
only link between them. The provisional numbers live in pass2-config.json beside this file; pass 2 reads the same file
and keys. A T tuned in the room goes to <data>/review/pass2-config.json as snap_t.
"""

import json
import math
import re
from importlib import resources

CONFIG_KEYS = (
    "snap_t", "summary_brief_cap", "summary_full_cap", "line_brief_cap", "line_full_cap", "gap_margin",
    "fallback_cps", "low_score", "near_boundary", "script_run_words", "summary_before_line1",
)  # fmt: skip
TUNABLE = ("snap_t",)  # the values the room may write to <data>/review/pass2-config.json
LINE_FIELDS = ("event", "order", "brief", "full")  # a line entry of the room's texts
NO_SCRIPT = "the script-run check needs the script table: start fleet-review with --table"
SCHEMA = "the texts are not {summary: {brief, full}, lines: [{key, brief, full}]}"


def check_config(doc, where: str, partial: bool) -> dict:
    """A pass 2 config object, as pass 2's load_config checks it: only CONFIG_KEYS (a typo must not fall back to a
    default silently), every key unless partial (the data folder's file may hold a subset), numbers of 0 or more,
    and summary_before_line1 true or false."""
    if not isinstance(doc, dict):
        raise ValueError(f"{where} is not a JSON object")
    extra = sorted(set(doc) - set(CONFIG_KEYS))
    if extra:
        raise ValueError(f"{where} has unknown keys: {', '.join(extra)}")
    missing = [k for k in CONFIG_KEYS if k not in doc]
    if missing and not partial:
        raise ValueError(f"{where} has missing keys: {', '.join(missing)}")
    for k, v in doc.items():
        if k == "summary_before_line1":
            if not isinstance(v, bool):
                raise ValueError(f"{where}: {k} must be true or false")
        elif isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{where}: {k} must be a number of 0 or more")
    return doc


def defaults() -> dict:
    raw = resources.files("fleet_review").joinpath("pass2-config.json").read_text(encoding="utf-8")
    return check_config(json.loads(raw), "pass2-config.json", partial=False)


def key_of(event: str, order: int) -> str:
    return f"{event}:{order}"


def merge_shots(rows: list[dict]) -> list[dict]:
    """A shot's pieces go together; its time is its first piece's start."""
    first: dict[int, tuple[int, float]] = {}
    for r in rows:
        shot, piece, start = int(r["shot"]), int(r["piece"]), float(r["start"])
        if shot not in first or piece < first[shot][0]:
            first[shot] = (piece, start)
    return [{"shot": s, "start": first[s][1]} for s in sorted(first)]


def occurrences(lines: list[dict]) -> list[dict]:
    """The lines the recording played (lines.json's matched lines), in table order, each copied with its occurrence:
    1 plus the earlier played lines of the same event with the same label (rule of 2026-12-03, ADR 0055). Table rows
    without a time (unvoiced lines, untaken branches) are not in `lines`, so they never count. No label: None."""
    seen: dict[tuple[str, str], int] = {}
    out = []
    for x in sorted(lines, key=lambda x: (x["event"], x["order"])):
        label, n = x.get("label"), None
        if label is not None:
            n = seen[(x["event"], label)] = seen.get((x["event"], label), 0) + 1
        out.append({**x, "occurrence": n})
    return out


def _r6(x: float) -> float:
    return round(x, 6)


def join(
    kind: str, scene_start: float, scene_end: float, lines: list[dict], shots: list[dict], cfg: dict
) -> dict:
    """In-engine scenes snap forward: a shot belongs to the last line (in time) whose time minus T (snap_t) is at or
    before the shot's start; before every such line, it goes to the summary. Movies use T = 0: the line before the
    gap. Groups are the lines with at least one shot, in table order. A line's occurrence is an input (occurrences()),
    copied as it is."""
    snap = cfg["snap_t"] if kind == "evt" else 0.0
    by_table = sorted(lines, key=lambda x: x["order"])
    by_time = sorted(lines, key=lambda x: (x["t"], x["order"]))
    bounds = [(_r6(x["t"] - snap), x) for x in by_time]
    owned: dict[str, list[int]] = {key_of(x["event"], x["order"]): [] for x in by_table}
    summary: list[int] = []
    near: list[str] = []
    for s in sorted(shots, key=lambda s: s["shot"]):
        at = _r6(s["start"])
        owner = None
        for b, x in bounds:
            if b <= at:
                owner = x
        if owner is None:
            summary.append(s["shot"])
        else:
            owned[key_of(owner["event"], owner["order"])].append(s["shot"])
        close = [
            (d, i)
            for i, (b, _) in enumerate(bounds)
            if (d := _r6(abs(at - b))) <= cfg["near_boundary"]
        ]
        if close:
            d, i = min(close)
            x = bounds[i][1]
            key = key_of(x["event"], x["order"])
            near.append(f"shot {s['shot']} starts {d:.2f} s from line {key}'s boundary")
    time_index = {key_of(x["event"], x["order"]): i for i, x in enumerate(by_time)}
    groups: list[dict] = []
    low: list[str] = []
    for x in by_table:
        key = key_of(x["event"], x["order"])
        if not owned[key]:
            continue
        g = {
            "event": x["event"],
            "order": x["order"],
            "label": x.get("label"),
            "occurrence": x.get("occurrence"),
            "shots": owned[key],
        }
        if kind == "movie":
            i = time_index[key]
            nxt = by_time[i + 1]["t"] if i + 1 < len(by_time) else scene_end
            g["at"] = round(x["end"] - scene_start, 3)
            g["gap"] = round(max(0.0, nxt - x["end"]), 3)
        groups.append(g)
        if x["score"] < cfg["low_score"]:
            low.append(f"line {key} scores {x['score']:.2f}, under {cfg['low_score']:g}")
    reasons = low + near
    out: dict = {
        "summary": {"shots": summary},
        "lines": groups,
        "flags": [{"flag": "join-low", "reasons": reasons}] if reasons else [],
    }
    if kind == "movie" and by_time:
        out["firstLineAt"] = round(by_time[0]["t"] - scene_start, 3)
    return out


def expect_of(result: dict) -> dict:
    """A join result in the golden files' `expect` shape (pass 2's): group keys and shots, at and gap (None for an
    in-engine scene), firstLineAt (None unless a movie with lines) and the flag kinds, sorted."""
    return {
        "summary": result["summary"]["shots"],
        "groups": [
            {
                "key": key_of(g["event"], g["order"]),
                "shots": g["shots"],
                "at": g.get("at"),
                "gap": g.get("gap"),
            }
            for g in result["lines"]
        ],
        "firstLineAt": result.get("firstLineAt"),
        "flags": sorted({f["flag"] for f in result["flags"]}),
    }


def overflows(brief: str, gap: float, cps: float, margin: float) -> bool:
    return len(brief) / cps > gap - margin


def gap_flags(lines: list[dict], cps: float, margin: float) -> list[dict]:
    reasons = [
        f"line {key_of(e['event'], e['order'])}: the brief needs {len(e['brief']) / cps:.1f} s; "
        f"the gap is {e['gap']:.1f} s less a {margin:g} s margin"
        for e in lines
        if "gap" in e and e.get("brief") and overflows(e["brief"], e["gap"], cps, margin)
    ]
    return [{"flag": "gap-overflow", "reasons": reasons}] if reasons else []


def speech_cps(rate: dict | None, cfg: dict) -> float:
    """The measured rate from speech-rate.json, or the provisional one."""
    v = (rate or {}).get("chars_per_s")
    if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v > 0:
        return float(v)
    return float(cfg["fallback_cps"])


def guarded_names(table_speakers: list[str], names: list[dict] | None) -> list[str]:
    out = {n.strip() for n in table_speakers if isinstance(n, str) and n.strip()}
    for sp in names or []:
        out.add(sp["speaker"])
        out.update(f for f in sp.get("forms", []) if f.strip())
    return sorted(out, key=str.lower)


def shown_names(
    names: list[dict] | None,
    scene_order: list[str],
    scene: str,
    first_order: int | None,
    keys: list[tuple[str, int]],
    before_line1: bool,
) -> dict[str, list[str]]:
    """Per group ("summary" or "event:order"): every name first shown in an earlier scene of the chapter, plus names
    first shown in this scene up to the anchor line (names.json's shown_from). No names file: {} (nobody is shown)."""
    if names is None:
        return {}
    here = scene_order.index(scene)

    def by(order: int | None, strict: bool) -> list[str]:
        out: set[str] = set()
        for sp in names:
            at = sp.get("shown_from")
            if not at or at["scene"] not in scene_order:
                continue
            pos = scene_order.index(at["scene"])
            same = pos == here and order is not None
            if pos < here or (same and (at["order"] < order if strict else at["order"] <= order)):
                out.add(sp["speaker"])
                out.update(sp.get("forms", []))
        return sorted(out, key=str.lower)

    shown = {"summary": by(first_order, before_line1)}
    for event, order in keys:
        shown[key_of(event, order)] = by(order, False)
    return shown


def words(text: str) -> list[str]:
    """Lowercase, punctuation stripped (an apostrophe joins its word)."""
    return re.sub(r"[^\w\s]", " ", text.lower().replace("'", "").replace("’", "")).split()


def _runs(script: list[str], n: int) -> set[tuple[str, ...]]:
    out: set[tuple[str, ...]] = set()
    for line in script:
        w = words(line)
        out.update(tuple(w[i : i + n]) for i in range(len(w) - n + 1))
    return out


def _names_in(text: str, names: list[str]) -> list[str]:
    return [n for n in names if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.IGNORECASE)]


def _entry_ok(e) -> bool:
    return (
        isinstance(e, dict)
        and set(e) == set(LINE_FIELDS)
        and isinstance(e["event"], str)
        and isinstance(e["order"], int)
        and not isinstance(e["order"], bool)
        and isinstance(e["brief"], str)
        and isinstance(e["full"], str)
    )


def texts_problem(texts) -> str | None:
    """The room's texts are {summary: {brief, full}, lines: [{event, order, brief, full}]}; a sentence when not."""
    if not isinstance(texts, dict) or set(texts) != {"summary", "lines"}:
        return "the texts are {summary, lines}"
    if not _strings(texts["summary"], ("brief", "full")):
        return "summary is {brief, full}, both text"
    if not isinstance(texts["lines"], list):
        return "lines is a list of entries"
    for e in texts["lines"]:
        if not _entry_ok(e):
            extra = sorted(set(e) - set(LINE_FIELDS)) if isinstance(e, dict) else []
            return "a line entry is {event, order, brief, full}" + (
                f"; unknown: {', '.join(extra)}" if extra else ""
            )
    return None


def as_doc(texts: dict) -> dict:
    """The room's texts (checked by texts_problem) in pass 2's answer shape, the shape validate takes."""
    return {
        "summary": dict(texts["summary"]),
        "lines": [
            {"key": key_of(e["event"], e["order"]), "brief": e["brief"], "full": e["full"]}
            for e in texts["lines"]
        ],
    }


def _strings(x, keys: tuple[str, ...]) -> bool:
    return isinstance(x, dict) and set(x) == set(keys) and all(isinstance(x[k], str) for k in keys)


def _shape_ok(doc) -> bool:
    return (
        isinstance(doc, dict)
        and set(doc) == {"summary", "lines"}
        and _strings(doc["summary"], ("brief", "full"))
        and isinstance(doc["lines"], list)
        and all(_strings(x, ("key", "brief", "full")) for x in doc["lines"])
    )


def _problem(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


def validate(
    doc,
    groups: list[str],
    shown: dict[str, list[str]],
    guarded: list[str],
    script: list[str] | None,
    cfg: dict,
    *,
    allow_empty: bool = False,
) -> list[dict]:
    """Everything wrong with texts in pass 2's answer shape ({summary: {brief, full}, lines: [{key, brief, full}]});
    [] when they may be written. groups: the line keys asked for; shown: the names shown per key and under "summary";
    script: the scene's script lines, None without the table. Paths and codes are pass 2's (the golden files pin
    them); messages are the room's sentences. allow_empty: a hand draft may keep a text empty (not written yet)."""
    if not _shape_ok(doc):
        return [_problem("$", "schema", SCHEMA)]
    out: list[dict] = []
    s = doc["summary"]
    items = [
        ("$.summary.brief", "summary brief", s["brief"], "summary", cfg["summary_brief_cap"]),
        ("$.summary.full", "summary full", s["full"], "summary", cfg["summary_full_cap"]),
    ]
    wanted, seen = set(groups), set()
    for i, e in enumerate(doc["lines"]):
        key = e["key"]
        if key not in wanted:
            out.append(_problem(f"$.lines[{i}]", "extra", f"unexpected entry: {key}"))
            continue
        if key in seen:
            out.append(_problem(f"$.lines[{i}]", "duplicate", f"entry given twice: {key}"))
            continue
        seen.add(key)
        items += [
            (f"$.lines[{i}].brief", f"line {key} brief", e["brief"], key, cfg["line_brief_cap"]),
            (f"$.lines[{i}].full", f"line {key} full", e["full"], key, cfg["line_full_cap"]),
        ]
    for k in groups:
        if k not in seen:
            out.append(_problem(f"$.lines[key={k}]", "missing", f"missing entry: {k}"))
    n = cfg["script_run_words"]
    runs = _runs(script, n) if script is not None else set()
    for path, where, raw, key, cap in items:
        text = raw.strip()
        if not text:
            if not allow_empty:
                out.append(_problem(path, "empty", f"{where} is empty"))
            continue
        if len(text) > cap:
            said = f"{where} is {len(text)} characters; the cap is {cap}"
            out.append(_problem(path, "cap", said))
        allowed = {x.casefold() for x in shown.get(key, [])}
        hidden = [x for x in _names_in(text, guarded) if x.casefold() not in allowed]
        if hidden:
            said = f"{where} names {', '.join(hidden)}, whom the game has not shown yet"
            out.append(_problem(path, "name", said))
        w = words(text)
        if any(tuple(w[i : i + n]) in runs for i in range(len(w) - n + 1)):
            said = f"{where} repeats {n} or more words of the script in a row"
            out.append(_problem(path, "script-run", said))
    if script is None:
        out.append(_problem("$", "no-script", NO_SCRIPT))  # room-only: pass 2 always has the script
    return out
```

The order of problems follows pass 2's `validate` (extra and duplicate entries, then missing ones, then each text in
turn); the golden files compare sorted `(path, code)` pairs, so only the room's own tests depend on it.

- [ ] **Step 5: Write the JS join**

Create `review/src/fleet_review/static/pass2join.js`:

```js
// Pass 2's join (ADR 0053) for the listening room's T slider: the rules of fleet_review/pass2rules.py, pinned to
// the same golden files (review/tests/golden/pass2/join-*.json) by review/tools/js-check.mjs and the listen check.
// A line's occurrence is an input (pass2rules.occurrences on the server), copied as it is.
"use strict";
(function (root) {
  const r3 = x => Math.round(x * 1000) / 1000;
  const r6 = x => Math.round(x * 1e6) / 1e6;
  const keyOf = x => `${x.event}:${x.order}`;
  const chars = s => [...s].length; // code points, as Python's len()

  function join(kind, sceneStart, sceneEnd, lines, shots, cfg) {
    const snap = kind === "evt" ? cfg.snap_t : 0;
    const byTable = [...lines].sort((a, b) => a.order - b.order);
    const byTime = [...lines].sort((a, b) => a.t - b.t || a.order - b.order);
    const bounds = byTime.map(x => [r6(x.t - snap), x]);
    const owned = new Map(byTable.map(x => [keyOf(x), []]));
    const summary = [], near = [];
    for (const s of [...shots].sort((a, b) => a.shot - b.shot)) {
      const at = r6(s.start);
      let owner = null;
      for (const [b, x] of bounds) if (b <= at) owner = x;
      if (owner === null) summary.push(s.shot);
      else owned.get(keyOf(owner)).push(s.shot);
      let best = null;
      bounds.forEach(([b], i) => {
        const d = r6(Math.abs(at - b));
        if (d <= cfg.near_boundary && (best === null || d < best[0])) best = [d, i];
      });
      if (best) near.push(`shot ${s.shot} starts ${best[0].toFixed(2)} s from line ${keyOf(bounds[best[1]][1])}'s boundary`);
    }
    const timeIndex = new Map(byTime.map((x, i) => [keyOf(x), i]));
    const groups = [], low = [];
    for (const x of byTable) {
      const k = keyOf(x);
      if (!owned.get(k).length) continue;
      const g = { event: x.event, order: x.order, label: x.label ?? null, occurrence: x.occurrence ?? null,
                  shots: owned.get(k) };
      if (kind === "movie") {
        const i = timeIndex.get(k);
        const next = i + 1 < byTime.length ? byTime[i + 1].t : sceneEnd;
        g.at = r3(x.end - sceneStart);
        g.gap = r3(Math.max(0, next - x.end));
      }
      groups.push(g);
      if (x.score < cfg.low_score) low.push(`line ${k} scores ${x.score.toFixed(2)}, under ${cfg.low_score}`);
    }
    const reasons = [...low, ...near];
    const out = { summary: { shots: summary }, lines: groups, flags: reasons.length ? [{ flag: "join-low", reasons }] : [] };
    if (kind === "movie" && byTime.length) out.firstLineAt = r3(byTime[0].t - sceneStart);
    return out;
  }

  // a join result in the golden files' `expect` shape (pass 2's), as pass2rules.expect_of
  const expectOf = r => ({
    summary: r.summary.shots,
    groups: r.lines.map(g => ({ key: keyOf(g), shots: g.shots, at: g.at ?? null, gap: g.gap ?? null })),
    firstLineAt: r.firstLineAt ?? null,
    flags: [...new Set(r.flags.map(f => f.flag))].sort(),
  });

  const overflows = (brief, gap, cps, margin) => chars(brief) / cps > gap - margin;
  root.Pass2Join = { join, expectOf, overflows, keyOf, chars };
})(globalThis);
```

- [ ] **Step 6: Run the tests and mutants**

Run: `uv run --project review pytest review/tests/test_pass2rules.py review/tests/test_js.py -q`
Expected: PASS (all; `test_js` passes where Node 22+ is installed).

Run each; expected `CAUGHT` every time:
- `uv run --no-project scripts/mutate.py review/src/fleet_review/pass2rules.py "if b <= at:" "if b < at:" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/pass2rules.py "max(0.0, nxt - x[\"end\"])" "nxt - x[\"end\"]" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/pass2rules.py "if x.casefold() not in allowed]" "if False]" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/pass2rules.py "seen.get((x[\"event\"], label), 0) + 1" "1" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/pass2rules.py "\"occurrence\": x.get(\"occurrence\")," "\"occurrence\": 1," --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/pass2rules.py "    if missing and not partial:" "    if False:" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/static/pass2join.js "if (b <= at) owner = x;" "if (b < at) owner = x;" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/static/pass2join.js "const chars = s => [...s].length;" "const chars = s => s.length;" --pkg review`

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/pass2-config.json review/src/fleet_review/pass2rules.py review/src/fleet_review/static/pass2join.js review/tests/golden review/tests/test_pass2rules.py review/tests/test_js.py review/tools/js-check.mjs
git commit -F - <<'EOF'
feat(review): pass 2's join and text checks, pinned by golden cases

pass2rules.py holds the rules pass 2 and the listening room share (join,
gap check, names, caps, script runs) with pass 2's config keys, paths and
codes; pass2join.js is the browser's join for the T slider. Both are
pinned to review/tests/golden/pass2 (one case per file, pass 2's shapes),
which pass 2's own copy will pin to as well.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 3: The room's data and its routes

**Files:**
- Modify: `review/src/fleet_review/listen.py` (append; merge the imports at the top)
- Modify: `review/src/fleet_review/app.py` (signature, imports, routes before `return app`)
- Modify: `review/src/fleet_review/cli.py` (`serve --cues`)
- Test: `review/tests/test_listen.py` (create), `review/tests/test_cli.py` (append)

**Interfaces:**
- Consumes: Task 1 `listen.player_model()`; Task 2 `pass2rules.defaults/check_config/occurrences/join/merge_shots/
  texts_problem/as_doc/validate/gap_flags/speech_cps/guarded_names/shown_names/key_of/TUNABLE`; existing
  `chapter.load_run(folder, sha) -> Run` (`Run.lines: list[dict] | None`, `Run.notes: list[str]`),
  `security.inside(root, path)`, `Store.add/effective`, `SceneView.start.value/end.value/borders`.
- Produces (`fleet_review.listen`):
  - constants `DRAFT = "pass2-draft.json"`, `MACHINE = "pass2.json"`, `TARGET = "pass2"`, `NO_TABLE = "(script table not loaded)"`
  - `class Context` (frozen dataclass: `view`, `scene_dir`, `run`, `rows`, `names`, `order`);
    `context(data, scenes, view, folder, table) -> Context`
  - `load_config(data) -> dict`; `save_t(data, t) -> dict` (writes `snap_t`); `read_rate(data) -> dict | None`;
    `write_rate(data, body) -> dict`; `read_shots(scene_dir) -> list[dict] | None`;
    `table_rows(table, events) -> list[dict] | None`; `read_names(folder) -> list[dict] | None` (pass 2's
    `names.json` shape, read only); `box_text(names, scene_order, scene, speaker, order) -> str | None`
  - `load_doc(path, machine: bool) -> dict | None` (raises `SourceError` naming unknown keys);
    `load_machine(scene_dir) -> tuple[dict, str] | None` (`pass2.json` and the SHA-256 of the bytes it was read from)
  - `scene_lines(run_lines, scene, event, rows, names=None, scene_order=()) -> tuple[list[dict], list[dict]]`
    (placed, unplaced)
  - `blank_draft(ctx, cfg) -> dict` (raises `NotReady`); `check(ctx, doc, texts, cfg, allow_empty) -> list[str]`
    (the problems' messages); `apply_texts(doc, texts, cfg, cps) -> dict`; `texts_of(doc) -> dict`;
    `same_texts(a, b) -> bool`; `machine_state(store, scene, machine_sha) -> tuple[dict | None, bool]`;
    `cue_files(folder) -> dict[str, Path]`; `CUE_TYPES`; `write_json_atomic(path, obj)`
  - `payload(ctx, data, store, cues: list[str]) -> dict` with keys exactly
    `scene, event, kind, chapter, start, end, table, lines, unplaced, shots, draft, draft_error, machine,
    machine_error, corrected, config, cps, rate, model, pass2_built, cues, notes`. `lines` items:
    `{scene, event, order, t, end, score, label, occurrence, speaker, voiced}`; `unplaced` items:
    `{event, order, label, speaker, voiced, text}` (no occurrence). `speaker` is what the box shows, from
    `names.json` only (Global Constraints 3).
- Produces (app): `create_app(..., cues: Path | None = None)` and the routes in Global Constraints except the HTML
  page (Task 4).

- [ ] **Step 1: Write the failing tests**

Create `review/tests/test_listen.py`:

```python
"""The listening room's data and routes (ADR 0054). Invented lines, names and text only."""

import hashlib
import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import listen
from fleet_review.app import create_app
from fleet_review.media import Media

SHA = "a" * 64
LINES = [
    {"scene": "ch1-s001", "event": "e01_006_001", "order": 1, "t": 2.0, "end": 4.0, "score": 0.9},
    {"scene": "ch1-s001", "event": "e01_006_001", "order": 2, "t": 6.0, "end": 8.5, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 1, "t": 12.0, "end": 14.0, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 3, "t": 21.0, "end": 23.0, "score": 0.5},
]
ROWS = [
    {"scene": "e01_006_001", "source": "movie", "order": 1, "text": "The tide is turning early.", "voice": None, "label": "tam", "speakerName": "Tam"},
    {"scene": "e01_006_001", "source": "movie", "order": 2, "text": "Then we row before it does.", "voice": None, "label": "wren", "speakerName": "Wren"},
    {"scene": "e01_007_001", "source": "evt", "order": 1, "text": "The lamp is lit for the night.", "voice": True, "label": "tam", "speakerName": "Tam"},
    {"scene": "e01_007_001", "source": "evt", "order": 2, "text": "A quiet line nobody says aloud.", "voice": False, "label": "tam", "speakerName": "Tam"},
    {"scene": "e01_007_001", "source": "evt", "order": 3, "text": "Bring the cart round to the gate.", "voice": True, "label": "wren", "speakerName": "Wren"},
    {"scene": "e01_008_001", "source": "evt", "order": 1, "text": "Mind the step.", "voice": True, "label": "pell", "speakerName": "Pell"},
]  # fmt: skip
# pass 2's names.json shape: Tam's box reads "Lamplighter" until line 2 of ch1-s002 shows the name; Wren is shown
# in ch1-s001, an earlier scene, so from the start of ch1-s002.
NAMES = {
    "chapter": "ch1",
    "speakers": [
        {"speaker": "Tam", "box": "Lamplighter", "forms": [], "shown_from": {"scene": "ch1-s002", "order": 2}},
        {"speaker": "Wren", "box": "???", "forms": [], "shown_from": {"scene": "ch1-s001", "order": 2}},
    ],
}  # fmt: skip
PAYLOAD_KEYS = {
    "scene", "event", "kind", "chapter", "start", "end", "table", "lines", "unplaced", "shots", "draft",
    "draft_error", "machine", "machine_error", "corrected", "config", "cps", "rate", "model", "pass2_built",
    "cues", "notes",
}  # fmt: skip


def manifest(*shots: tuple[float, float]) -> str:
    """One piece per shot: (start, length)."""
    head = "shot\tpiece\tstart\tlength\tfile\tsha256\n"
    return head + "".join(
        f"{n:03d}\t1\t{a:.3f}\t{b:.3f}\tshots/{SHA}.mp4\t{SHA}\n"
        for n, (a, b) in enumerate(shots, 1)
    )


@pytest.fixture
def room(data):
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), encoding="utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(NAMES), encoding="utf-8")
    for scene, shots in (
        ("ch1-s001", [(0.0, 3.0), (3.0, 4.0), (7.0, 3.0)]),
        ("ch1-s002", [(10.0, 5.0), (15.0, 5.0), (20.0, 10.0)]),
    ):
        (data / scene).mkdir()
        (data / scene / "manifest.tsv").write_text(manifest(*shots), encoding="utf-8")
    (data / "table").mkdir()
    (data / "table" / "script-table.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in ROWS), encoding="utf-8"
    )
    return data


@pytest.fixture
def make_client(room, store):
    def make(table: bool = True, cues=None) -> TestClient:
        app = create_app(
            room,
            TOKEN,
            PORT,
            store=store,
            media=Media(room, run=lambda argv: None),
            table=room / "table" if table else None,
            cues=cues,
        )
        c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
        assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
        return c

    return make


def texts() -> dict:
    return {
        "summary": {
            "brief": "A lamp burns over a quiet yard.",
            "full": "A single lamp burns over a quiet yard while carts wait by the wall.",
        },
        "lines": [
            {"event": "e01_007_001", "order": 1, "brief": "A cart rolls in.",
             "full": "A cart rolls in through the gate and stops by the lamp."},
            {"event": "e01_007_001", "order": 3, "brief": "The gate swings shut.",
             "full": "The gate swings shut behind the cart."},
        ],
    }  # fmt: skip


CREATE = {"action": "create"}
DRAFT_URL = "/api/scene/ch1-s002/draft"


def test_payload_for_an_in_engine_scene(make_client):
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    p = r.json()
    assert set(p) == PAYLOAD_KEYS
    assert (p["kind"], p["start"], p["end"], p["table"], p["pass2_built"]) == (
        "evt", 10.0, 30.0, True, False,
    )  # fmt: skip
    assert [
        (x["order"], x["speaker"], x["label"], x["occurrence"], x["voiced"]) for x in p["lines"]
    ] == [
        (1, "Lamplighter", "tam", 1, True),
        (3, "Wren", "wren", 1, True),
    ]
    assert p["unplaced"] == [
        {"event": "e01_007_001", "order": 2, "label": "tam", "speaker": "Tam", "voiced": False,
         "text": "A quiet line nobody says aloud."}
    ]  # fmt: skip
    assert p["shots"] == [
        {"shot": 1, "start": 10.0},
        {"shot": 2, "start": 15.0},
        {"shot": 3, "start": 20.0},
    ]
    assert p["draft"] is None and p["machine"] is None and p["corrected"] is None
    assert p["cps"] == 15.0 and p["config"]["snap_t"] == 1.0
    assert "window_close_stops_reading" in p["model"] and p["cues"] == []


def test_speaker_names_come_from_names_json_only(make_client, room):
    (room / "ch1" / "names.json").unlink()
    p = make_client().get("/api/scene/ch1-s002/listen").json()
    assert [x["speaker"] for x in p["lines"]] == [None, None]
    assert [u["speaker"] for u in p["unplaced"]] == [None]
    assert any("names.json" in n for n in p["notes"])


def test_names_json_is_read_in_pass2s_shape(make_client, room):
    old = {"chapter": "ch1", "speakers": [{"speaker": "Tam", "forms": [], "shown_at": None}]}
    (room / "ch1" / "names.json").write_text(json.dumps(old), encoding="utf-8")
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 500 and "shown_from" in r.text


def test_occurrence_counts_only_the_lines_the_recording_played():
    run = [
        {"scene": "s1", "event": "e1", "order": 1, "t": 1.0, "end": 2.0, "score": 0.9},
        {"scene": "s1", "event": "e1", "order": 4, "t": 5.0, "end": 6.0, "score": 0.9},
    ]
    rows = [
        {"scene": "e1", "source": "evt", "order": o, "text": "Invented.", "voice": v, "label": "tam",
         "speakerName": "Tam"}
        for o, v in ((1, True), (2, False), (3, True), (4, True))
    ]  # fmt: skip
    placed, unplaced = listen.scene_lines(run, "s1", "e1", rows)
    assert [(x["order"], x["occurrence"]) for x in placed] == [(1, 1), (4, 2)]
    assert [u["order"] for u in unplaced] == [2, 3]  # unvoiced, and an untaken branch
    assert all("occurrence" not in u for u in unplaced)


def test_without_the_table_unplaced_orders_are_inferred_and_nobody_is_named(make_client):
    p = make_client(table=False).get("/api/scene/ch1-s002/listen").json()
    assert p["table"] is False and [x["speaker"] for x in p["lines"]] == [None, None]
    assert [x["occurrence"] for x in p["lines"]] == [None, None]
    assert p["unplaced"] == [
        {
            "event": "e01_007_001",
            "order": 2,
            "label": None,
            "speaker": None,
            "voiced": None,
            "text": None,
        }
    ]
    assert any("--table" in n for n in p["notes"])


def test_a_scene_without_lines_json_still_plays(make_client, room):
    (room / "ch1" / "lines.json").unlink()
    c = make_client()
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["lines"] == [] and "no segmenter run yet" in p["notes"]
    r = c.post(DRAFT_URL, json=CREATE)
    assert r.status_code == 409 and "lines.json" in r.json()["detail"]


def test_a_scene_whose_lines_are_all_unplaced(make_client, room):
    (room / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES[:2]}), encoding="utf-8"
    )
    c = make_client()
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["lines"] == [] and [u["order"] for u in p["unplaced"]] == [1, 2, 3]
    doc = c.post(DRAFT_URL, json=CREATE).json()["draft"]
    assert doc["lines"] == [] and doc["flags"] == []


@pytest.mark.parametrize("method, path", [
    ("get", "/api/scene/nope/listen"),
    ("post", "/api/scene/nope/draft"),
    ("post", "/api/scene/nope/pass2"),
])  # fmt: skip
def test_routes_refuse_a_scene_that_does_not_exist(make_client, method, path):
    c = make_client()
    r = c.get(path) if method == "get" else c.post(path, json=CREATE)
    assert r.status_code == 404


def test_create_draft_joins_shots_to_lines(make_client, room):
    c = make_client()
    r = c.post(DRAFT_URL, json=CREATE)
    assert r.status_code == 200, r.text
    doc = json.loads((room / "ch1-s002" / "pass2-draft.json").read_text(encoding="utf-8"))
    assert doc == r.json()["draft"]
    assert (doc["scene"], doc["producer"], doc["kind"], doc["snap_t"]) == (
        "ch1-s002",
        "hand",
        "evt",
        1.0,
    )
    assert doc["summary"] == {"brief": "", "full": ""}
    assert [
        (e["order"], e["shots"], e["label"], e["occurrence"], e["brief"]) for e in doc["lines"]
    ] == [
        (1, [2], "tam", 1, ""),
        (3, [3], "wren", 1, ""),
    ]
    assert doc["flags"] == [{"flag": "join-low", "reasons": [
        "line e01_007_001:3 scores 0.50, under 0.6",
        "shot 3 starts 0.00 s from line e01_007_001:3's boundary",
    ]}]  # fmt: skip
    assert c.post(DRAFT_URL, json=CREATE).status_code == 409, "a draft is never overwritten"


def test_create_draft_needs_the_shots_and_takes_no_other_fields(make_client, room):
    c = make_client()
    assert c.post(DRAFT_URL, json={"action": "create", "snap_t": 2}).status_code == 400
    (room / "ch1-s002" / "manifest.tsv").unlink()
    r = c.post(DRAFT_URL, json=CREATE)
    assert r.status_code == 409 and "manifest.tsv" in r.json()["detail"]


def test_save_draft_writes_the_texts_atomically(make_client, room):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    r = c.post(DRAFT_URL, json={"action": "save", **texts()})
    assert r.status_code == 200, r.text
    doc = json.loads((room / "ch1-s002" / "pass2-draft.json").read_text(encoding="utf-8"))
    assert (
        doc["summary"] == texts()["summary"] and doc["lines"][1]["brief"] == "The gate swings shut."
    )
    assert doc["lines"][1]["shots"] == [3], "code owns the shots; an edit changes text only"
    assert [p.name for p in (room / "ch1-s002").iterdir() if p.name.endswith(".tmp")] == []


def test_a_hand_draft_may_keep_a_text_empty(make_client):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    t = texts()
    t["lines"][0]["full"] = ""
    assert c.post(DRAFT_URL, json={"action": "save", **t}).status_code == 200


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda t: t["summary"].update(brief="x" * 121), "summary brief is 121 characters; the cap is 120"),
        (lambda t: t["lines"][0].update(brief="Tam lifts the lamp."), "names Tam, whom the game has not shown yet"),
        (lambda t: t["lines"][1].update(full="Bring the cart round to the gate, now."), "repeats 6 or more words"),
        (lambda t: t["lines"].pop(), "missing entry: e01_007_001:3"),
        (lambda t: t["lines"][0].update(colour="red"), "unknown: colour"),
    ],
    ids=["over cap", "unshown name", "script run", "missing entry", "unknown line key"],
)  # fmt: skip
def test_save_draft_refuses_and_leaves_the_file(make_client, room, change, message):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    before = (room / "ch1-s002" / "pass2-draft.json").read_bytes()
    t = texts()
    change(t)
    r = c.post(DRAFT_URL, json={"action": "save", **t})
    assert r.status_code == 400 and message in r.json()["detail"]
    assert (room / "ch1-s002" / "pass2-draft.json").read_bytes() == before


def test_save_draft_refuses_unknown_body_keys(make_client):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    r = c.post(DRAFT_URL, json={"action": "save", **texts(), "colour": "red"})
    assert r.status_code == 400 and "unknown keys: colour" in r.json()["detail"]
    assert c.post(DRAFT_URL, json={"action": "publish"}).status_code == 400


def test_save_draft_without_the_table_explains(make_client):
    c = make_client(table=False)
    c.post(DRAFT_URL, json=CREATE)
    r = c.post(DRAFT_URL, json={"action": "save", **texts()})
    assert r.status_code == 400 and "start fleet-review with --table" in r.json()["detail"]


def test_a_draft_file_with_unknown_keys_is_reported_not_served(make_client, room):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    path = room / "ch1-s002" / "pass2-draft.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["colour"] = "red"
    path.write_text(json.dumps(doc), encoding="utf-8")
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["draft"] is None and "unknown keys: colour" in p["draft_error"]
    r = c.post(DRAFT_URL, json={"action": "save", **texts()})
    assert r.status_code == 409 and "unknown keys: colour" in r.json()["detail"]


def test_a_movie_draft_flags_a_brief_longer_than_its_gap(make_client):
    c = make_client()
    doc = c.post("/api/scene/ch1-s001/draft", json=CREATE).json()["draft"]
    assert [(e["order"], e["shots"], e["at"], e["gap"]) for e in doc["lines"]] == [
        (1, [2], 4.0, 2.0),
        (2, [3], 8.5, 1.5),
    ]
    assert doc["firstLineAt"] == 2.0 and doc["flags"] == []
    t = {
        "summary": {"brief": "A boat waits at a grey shore.",
                    "full": "A small boat waits at a grey shore under low cloud."},
        "lines": [
            {"event": "e01_006_001", "order": 1,
             "brief": "Oars dip and lift as the boat noses out past the moored rafts.",
             "full": "Oars dip and lift as the boat noses out past the moored rafts."},
            {"event": "e01_006_001", "order": 2, "brief": "Ashore.", "full": "The shore falls away behind."},
        ],
    }  # fmt: skip
    r = c.post("/api/scene/ch1-s001/draft", json={"action": "save", **t})
    assert r.status_code == 200, r.text
    (flag,) = r.json()["draft"]["flags"]
    assert flag["flag"] == "gap-overflow" and len(flag["reasons"]) == 1
    assert flag["reasons"][0].startswith("line e01_006_001:1: the brief needs ")
    assert flag["reasons"][0].endswith("the gap is 2.0 s less a 0.5 s margin")


def test_speech_rate_is_written_then_read_with_the_fallback(make_client, room):
    c = make_client()
    body = {"voice": "Test voice", "rate_setting": 1.0,
            "samples": [{"chars": 30, "seconds": 2.0}, {"chars": 12, "seconds": 1.0}]}  # fmt: skip
    r = c.post("/api/speech-rate", json=body)
    want = {"voice": "Test voice", "rate_setting": 1.0, "chars_per_s": 14.0, "samples": 2}
    assert r.json() == want
    path = room / "review" / "speech-rate.json"
    assert json.loads(path.read_text(encoding="utf-8")) == want
    assert c.get("/api/scene/ch1-s002/listen").json()["cps"] == 14.0
    path.unlink()
    assert c.get("/api/scene/ch1-s002/listen").json()["cps"] == 15.0


OK_SAMPLE = [{"chars": 10, "seconds": 1.0}]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"voice": "v", "rate_setting": 1.0, "samples": []},
        {"voice": "v", "rate_setting": 1.0, "samples": [{"chars": 0, "seconds": 1.0}]},
        {"voice": "v", "rate_setting": 1.0, "samples": [{"chars": 10, "seconds": -1.0}]},
        {"voice": "v", "rate_setting": 50, "samples": OK_SAMPLE},
        {"voice": "", "rate_setting": 1.0, "samples": OK_SAMPLE},
        {"voice": "v", "rate_setting": 1.0, "samples": OK_SAMPLE, "extra": 1},
    ],
)
def test_speech_rate_refuses_bad_bodies(make_client, room, body):
    assert make_client().post("/api/speech-rate", json=body).status_code == 400
    assert not (room / "review" / "speech-rate.json").exists()


def test_save_t_writes_the_local_config(make_client, room):
    c = make_client()
    assert c.post("/api/pass2-config", json={"snap_t": 1.25}).json()["snap_t"] == 1.25
    path = room / "review" / "pass2-config.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"snap_t": 1.25}
    assert c.get("/api/scene/ch1-s002/listen").json()["config"]["snap_t"] == 1.25
    bad_bodies = (
        {"snap_t": 9}, {"snap_t": "1"}, {"snap_t": True}, {"snap_t": 1.0, "low_score": 1}, {"T": 1.0}, {},
    )  # fmt: skip
    for bad in bad_bodies:
        assert c.post("/api/pass2-config", json=bad).status_code == 400, bad


def test_a_local_config_with_an_unknown_key_is_a_pipeline_problem(make_client, room):
    (room / "review" / "pass2-config.json").write_text('{"T": 1.0}', encoding="utf-8")
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 500 and "unknown keys: T" in r.text


def test_a_local_config_may_set_any_known_key_and_save_t_keeps_it(make_client, room):
    path = room / "review" / "pass2-config.json"
    path.write_text('{"low_score": 0.5}', encoding="utf-8")
    c = make_client()
    cfg = c.get("/api/scene/ch1-s002/listen").json()["config"]
    assert (cfg["low_score"], cfg["snap_t"]) == (0.5, 1.0)
    c.post("/api/pass2-config", json={"snap_t": 1.5})
    assert json.loads(path.read_text(encoding="utf-8")) == {"low_score": 0.5, "snap_t": 1.5}


def write_machine(room, brief: str = "A lamp burns over a quiet yard.") -> dict:
    """An invented pass2.json, written with indent=1 so its bytes differ from json.dumps(doc)."""
    doc = {
        "scene": "ch1-s002", "kind": "evt", "key": "k", "model": "test-model",
        "model_digest": "sha256:" + "0" * 64, "prompt_version": "pass2-v1", "flags": [],
        "producer": "fleet-pass2", "names_sha256": "1" * 64,
        "summary": {"brief": brief, "full": "A single lamp burns over a quiet yard."},
        "lines": [
            {"event": "e01_007_001", "order": 1, "label": "tam", "occurrence": 1, "shots": [2],
             "brief": "A cart rolls in.", "full": "A cart rolls in and stops."},
            {"event": "e01_007_001", "order": 3, "label": "wren", "occurrence": 1, "shots": [3],
             "brief": "The gate shuts.", "full": "The gate shuts behind the cart."},
        ],
    }  # fmt: skip
    (room / "ch1-s002" / "pass2.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def test_pass2_edits_go_to_the_corrections_log(make_client, room, store):
    doc = write_machine(room)
    file_sha = hashlib.sha256((room / "ch1-s002" / "pass2.json").read_bytes()).hexdigest()
    c = make_client()
    r = c.post("/api/scene/ch1-s002/pass2", json={"action": "save", **texts()})
    assert r.status_code == 200, r.text
    corr = store.effective("ch1-s002", "pass2")
    assert (corr.kind, corr.based_on, corr.producer) == ("set", file_sha, "test-model")
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["corrected"] == corr.value and p["machine"] == doc
    on_disk = json.loads((room / "ch1-s002" / "pass2.json").read_text(encoding="utf-8"))
    assert on_disk == doc, "pass2.json is never written"
    write_machine(room, brief="A different lamp.")
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["corrected"] is None and any("pass 2 ran again" in n for n in p["notes"])


def test_accepting_pass2_as_is_records_a_confirm(make_client, room, store):
    doc = write_machine(room)
    r = make_client().post(
        "/api/scene/ch1-s002/pass2", json={"action": "save", **listen.texts_of(doc)}
    )
    assert r.status_code == 200 and store.effective("ch1-s002", "pass2").kind == "confirm"


def test_pass2_edits_need_pass2_json_and_refuse_empty_text(make_client, room):
    c = make_client()
    assert (
        c.post("/api/scene/ch1-s002/pass2", json={"action": "save", **texts()}).status_code == 404
    )
    write_machine(room)
    t = texts()
    t["lines"][0]["full"] = ""
    r = c.post("/api/scene/ch1-s002/pass2", json={"action": "save", **t})
    assert r.status_code == 400 and "full is empty" in r.json()["detail"]


def test_cue_files_are_served_from_the_allow_list_only(make_client, tmp_path):
    cues = tmp_path / "cues"
    cues.mkdir()
    (cues / "detail.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
    (cues / "notes.txt").write_text("not a cue", encoding="utf-8")
    c = make_client(cues=cues)
    assert c.get("/api/scene/ch1-s002/listen").json()["cues"] == ["detail.wav"]
    r = c.get("/media/cue/detail.wav")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert c.get("/media/cue/notes.txt").status_code == 404
    assert c.get("/media/cue/..%2Fdetail.wav").status_code == 404
```

Append to `review/tests/test_cli.py`:

```python
def test_serve_passes_the_cue_folder_to_the_app(data, tmp_path, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module

    seen: dict = {}
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    cues = tmp_path / "cues"
    cues.mkdir()
    assert cli.main(["serve", "--data", str(data), "--no-browser", "--cues", str(cues)]) == 0
    assert seen["cues"] == cues
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen["cues"] is None


def test_serve_refuses_a_missing_cue_folder(data, tmp_path, capsys):
    code = cli.main(["serve", "--data", str(data), "--no-browser", "--cues", str(tmp_path / "no")])
    assert code == 2 and "no cue folder" in capsys.readouterr().err
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run --project review pytest review/tests/test_listen.py review/tests/test_cli.py -q`
Expected: FAIL: `create_app() got an unexpected keyword argument 'cues'` in every `test_listen` test, and the two
new CLI tests fail (`unrecognized arguments: --cues`).

- [ ] **Step 3: Write the data module**

Replace the imports at the top of `review/src/fleet_review/listen.py` with:

```python
import csv
import hashlib
import json
import math
import os
import re
import uuid
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path

from . import pass2rules
from .chapter import Run, load_run
from .security import inside
from .sources import SceneBorders, SourceError
from .state import SceneView
from .store import Store
```

Append to `review/src/fleet_review/listen.py`:

```python
DRAFT = "pass2-draft.json"
MACHINE = "pass2.json"
MANIFEST = "manifest.tsv"
NAMES = "names.json"
TARGET = "pass2"  # the corrections log's target for edits to pass2.json
NO_TABLE = "(script table not loaded)"
DOC_KEYS = {"scene", "kind", "producer", "snap_t", "flags", "summary", "lines", "firstLineAt"}
# pass 2 also writes producer ("fleet-pass2", in DOC_KEYS) and names_sha256 (pass 2 plan, Deviations 6)
MACHINE_KEYS = DOC_KEYS | {"key", "model", "model_digest", "prompt_version", "names_sha256"}
ENTRY_KEYS = {"event", "order", "label", "occurrence", "shots", "brief", "full", "at", "gap"}
T_RANGE = (0.0, 3.0)
CUE = re.compile(r"[A-Za-z0-9_-]{1,64}\.(wav|ogg|mp3)")
CUE_TYPES = {".wav": "audio/wav", ".ogg": "audio/ogg", ".mp3": "audio/mpeg"}


class NotReady(Exception):
    """A draft cannot be made yet; the message says what is missing."""


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def write_json_atomic(path: Path, obj) -> None:
    """A unique temp file, then os.replace: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SourceError(f"{path}: cannot read: {e}") from e


def _config_path(data: Path) -> Path:
    return data / "review" / "pass2-config.json"


def _rate_path(data: Path) -> Path:
    return data / "review" / "speech-rate.json"


def load_config(data: Path) -> dict:
    """pass2-config.json's defaults with <data>/review/pass2-config.json laid over them. The data file may hold any
    subset of the same keys (the room writes only snap_t; pass 2 reads the same file); an unknown key is a pipeline
    problem, never ignored."""
    cfg = pass2rules.defaults()
    path = _config_path(data)
    if path.is_file():
        try:
            local = pass2rules.check_config(_read_json(path), str(path), partial=True)
        except ValueError as e:
            raise SourceError(str(e)) from e
        cfg.update(local)
    return cfg


def save_t(data: Path, t) -> dict:
    """Writes snap_t (the T slider's value) into <data>/review/pass2-config.json, keeping the file's other keys."""
    if not _number(t) or not T_RANGE[0] <= t <= T_RANGE[1]:
        raise ValueError(f"snap_t (T) is seconds from {T_RANGE[0]:g} to {T_RANGE[1]:g}")
    path = _config_path(data)
    local = _read_json(path) if path.is_file() else {}
    local = local if isinstance(local, dict) else {}
    local["snap_t"] = round(float(t), 3)
    write_json_atomic(path, local)
    return load_config(data)


def read_rate(data: Path) -> dict | None:
    path = _rate_path(data)
    if not path.is_file():
        return None
    doc = _read_json(path)
    if not isinstance(doc, dict):
        raise SourceError(f"{path}: not a JSON object")
    return doc


def write_rate(data: Path, body) -> dict:
    if not isinstance(body, dict) or set(body) != {"voice", "rate_setting", "samples"}:
        raise ValueError("the speech rate is {voice, rate_setting, samples}")
    voice, setting, samples = body["voice"], body["rate_setting"], body["samples"]
    if not isinstance(voice, str) or not voice.strip() or len(voice) > 200:
        raise ValueError("voice is the voice's name")
    if not _number(setting) or not 0.1 <= setting <= 10:
        raise ValueError("rate_setting is the speech API's rate, 0.1 to 10")
    if not isinstance(samples, list) or not 1 <= len(samples) <= 500:
        raise ValueError("samples is a list of 1 to 500 utterances")
    chars, seconds = 0, 0.0
    for x in samples:
        ok = (
            isinstance(x, dict)
            and set(x) == {"chars", "seconds"}
            and isinstance(x["chars"], int)
            and not isinstance(x["chars"], bool)
            and x["chars"] > 0
            and _number(x["seconds"])
            and x["seconds"] > 0
        )
        if not ok:
            raise ValueError("a sample is {chars, seconds}, both above 0")
        chars += x["chars"]
        seconds += x["seconds"]
    doc = {
        "voice": voice.strip(),
        "rate_setting": float(setting),
        "chars_per_s": round(chars / seconds, 2),
        "samples": len(samples),
    }
    write_json_atomic(_rate_path(data), doc)
    return doc


def read_shots(scene_dir: Path) -> list[dict] | None:
    """The scene's shots from manifest.tsv (ADR 0052); None when the scene was not cut into shots."""
    path = scene_dir / MANIFEST
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        return pass2rules.merge_shots(rows)
    except (OSError, KeyError, TypeError, ValueError) as e:
        raise SourceError(f"{path}: not a shot manifest: {e}") from e


def table_rows(table: Path | None, events: set[str]) -> list[dict] | None:
    """The script table's rows for these events (local only); None without --table."""
    if table is None:
        return None
    path = table / "script-table.jsonl"
    if not path.is_file():
        return None
    out = []
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError as e:
                raise SourceError(f"{path} line {n} is not JSON") from e
            if (
                isinstance(row, dict)
                and row.get("scene") in events
                and isinstance(row.get("order"), int)
            ):
                out.append(row)
    return out


SPEAKER_KEYS = {"speaker", "box", "forms", "shown_from"}


def read_names(folder: Path) -> list[dict] | None:
    """<chapter>/names.json in pass 2's shape, {chapter, speakers: [{speaker, box, forms, shown_from: {scene, order}
    | null}]}. Pass 2's names page writes it; the room only reads it. None: no names confirmed, so nobody is named."""
    path = folder / NAMES
    if not path.is_file():
        return None
    doc = _read_json(path)
    shape_ok = isinstance(doc, dict) and set(doc) == {"chapter", "speakers"}
    speakers = doc["speakers"] if shape_ok else None
    if not isinstance(speakers, list):
        raise SourceError(f"{path}: names.json is {{chapter, speakers}}")
    for sp in speakers:
        at = sp.get("shown_from") if isinstance(sp, dict) else None
        ok = (
            isinstance(sp, dict)
            and set(sp) == SPEAKER_KEYS
            and isinstance(sp["speaker"], str)
            and isinstance(sp["box"], str)
            and isinstance(sp["forms"], list)
            and all(isinstance(f, str) for f in sp["forms"])
            and (at is None or (isinstance(at, dict) and set(at) == {"scene", "order"}
                                and isinstance(at["scene"], str) and isinstance(at["order"], int)))
        )  # fmt: skip
        if not ok:
            raise SourceError(
                f"{path}: a speaker is {{speaker, box, forms, shown_from: {{scene, order}} or null}}"
            )
    return speakers


def box_text(
    names: list[dict] | None, scene_order: list[str], scene: str, speaker: str | None, order: int
) -> str | None:
    """What a line's box shows, from names.json only (never the table: the game can show another name than the
    table's speakerName): the name from its shown_from line on, earlier scenes of the chapter included; the box's own
    text before that. None without names.json, a speakerName or an entry for it."""
    if names is None or speaker is None:
        return None
    sp = next((x for x in names if x["speaker"] == speaker), None)
    if sp is None:
        return None
    at = sp["shown_from"]
    if at is not None and at["scene"] in scene_order and scene in scene_order:
        a, b = scene_order.index(at["scene"]), scene_order.index(scene)
        if a < b or (a == b and at["order"] <= order):
            return sp["speaker"]
    return sp["box"]


def _doc_problem(doc, allowed: set[str]) -> str | None:
    if not isinstance(doc, dict):
        return "not a JSON object"
    extra = sorted(set(doc) - allowed)
    if extra:
        return f"unknown keys: {', '.join(extra)}"
    if doc.get("kind") not in ("evt", "movie"):
        return "kind must be evt or movie"
    s = doc.get("summary")
    if not (
        isinstance(s, dict)
        and set(s) == {"brief", "full"}
        and all(isinstance(v, str) for v in s.values())
    ):
        return "summary is {brief, full}"
    if not isinstance(doc.get("lines"), list):
        return "lines is a list"
    for e in doc["lines"]:
        if not isinstance(e, dict):
            return "a line entry is an object"
        extra = sorted(set(e) - ENTRY_KEYS)
        if extra:
            return f"a line entry has unknown keys: {', '.join(extra)}"
        if not (isinstance(e.get("event"), str) and isinstance(e.get("order"), int)
                and isinstance(e.get("brief"), str) and isinstance(e.get("full"), str)):  # fmt: skip
            return "a line entry needs event, order, brief and full"
    return None


def load_doc(path: Path, machine: bool) -> dict | None:
    """A hand draft (machine=False) or pass 2's output; None when absent; SourceError when malformed."""
    if not path.is_file():
        return None
    doc = _read_json(path)
    problem = _doc_problem(doc, MACHINE_KEYS if machine else DOC_KEYS)
    if problem:
        raise SourceError(f"{path}: {problem}")
    return doc


def load_machine(scene_dir: Path) -> tuple[dict, str] | None:
    """pass2.json and the SHA-256 of the bytes it was read from: corrections are based on the file as written (not
    canonical JSON), and one read means the hash is of the document that was checked. None when absent."""
    path = scene_dir / MACHINE
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        doc = json.loads(raw)
    except (OSError, ValueError) as e:
        raise SourceError(f"{path}: cannot read: {e}") from e
    problem = _doc_problem(doc, MACHINE_KEYS)
    if problem:
        raise SourceError(f"{path}: {problem}")
    return doc, hashlib.sha256(raw).hexdigest()


def scene_lines(
    run_lines: list[dict] | None,
    scene: str,
    event: str,
    rows: list[dict] | None,
    names: list[dict] | None = None,
    scene_order: list[str] | tuple = (),
) -> tuple[list[dict], list[dict]]:
    """(placed, unplaced). Placed: the scene's lines.json entries (heard, so voiced: the lines the recording played),
    with the table's label, the occurrence counted among them (pass2rules.occurrences) and the speaker the box shows
    (box_text, names.json only). Unplaced: the table's lines for the scene's event that lines.json lacks (unvoiced
    lines, untaken branches), with no occurrence; without the table, the orders missing between the placed ones,
    text unknown."""
    by = {(r["scene"], r["order"]): r for r in rows or []}
    order = list(scene_order)

    def who(r: dict, o: int) -> str | None:
        return box_text(names, order, scene, r.get("speakerName"), o)

    mine = sorted((x for x in run_lines or [] if x["scene"] == scene), key=lambda x: x["order"])
    placed = []
    for x in mine:
        r = by.get((x["event"], x["order"]), {})
        placed.append({**x, "label": r.get("label"), "speaker": who(r, x["order"]), "voiced": True})
    placed = pass2rules.occurrences(placed)
    have = {(x["event"], x["order"]) for x in placed}
    if rows is not None:
        mine = sorted((r for r in rows if r["scene"] == event), key=lambda r: r["order"])
        unplaced = [
            {
                "event": r["scene"],
                "order": r["order"],
                "label": r.get("label"),
                "speaker": who(r, r["order"]),
                "voiced": bool(r.get("voice")) if r.get("source") == "evt" else None,
                "text": r["text"] if isinstance(r.get("text"), str) else None,
            }
            for r in mine
            if (r["scene"], r["order"]) not in have
        ]
        return placed, unplaced
    orders = sorted(x["order"] for x in placed if x["event"] == event)
    unplaced = [
        {"event": event, "order": o, "label": None, "speaker": None, "voiced": None, "text": None}
        for o in range(orders[0] + 1, orders[-1])
        if (event, o) not in have
    ] if orders else []  # fmt: skip
    return placed, unplaced


@dataclass(frozen=True)
class Context:
    """What the room needs about one scene; built per request (files are re-read, as everywhere in the app)."""

    view: SceneView
    scene_dir: Path
    run: Run
    rows: (
        list[dict] | None
    )  # the script table's rows for the chapter's events; None without --table
    names: list[dict] | None  # <chapter>/names.json; None: nobody is named
    order: list[str]  # the chapter's scenes in time order


def context(
    data: Path, scenes: list[SceneBorders], view: SceneView, folder: Path, table: Path | None
) -> Context:
    s = view.borders
    mine = sorted((x for x in scenes if x.chapter == s.chapter), key=lambda x: x.start)
    return Context(
        view=view,
        scene_dir=inside(data, data / s.scene),  # PermissionError if a scene id escapes --data
        run=load_run(folder, s.source_sha256),
        rows=table_rows(table, {x.event for x in mine}),
        names=read_names(folder),
        order=[x.scene for x in mine],
    )


def blank_draft(ctx: Context, cfg: dict) -> dict:
    """The join of the scene's shots to its placed lines at the current T, with empty texts."""
    s = ctx.view.borders
    if ctx.run.lines is None:
        raise NotReady("a draft needs lines.json: no segmenter run yet")
    shots = read_shots(ctx.scene_dir)
    if shots is None:
        raise NotReady("a draft needs the scene's shots: run fleet-segment shots (manifest.tsv)")
    placed, _ = scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    j = pass2rules.join(s.kind, ctx.view.start.value, ctx.view.end.value, placed, shots, cfg)
    doc = {
        "scene": s.scene,
        "kind": s.kind,
        "producer": "hand",
        "snap_t": cfg["snap_t"],
        "flags": j["flags"],
        "summary": {"brief": "", "full": ""},
        "lines": [{**g, "brief": "", "full": ""} for g in j["lines"]],
    }
    if "firstLineAt" in j:
        doc["firstLineAt"] = j["firstLineAt"]
    return doc


def check(ctx: Context, doc: dict, texts: dict, cfg: dict, allow_empty: bool) -> list[str]:
    """Pass 2's checks on texts meant for doc: exactly its groups, the caps, the names, the script runs. The room's
    texts are checked for shape, put in pass 2's answer shape and validated; the problems' messages are returned."""
    problem = pass2rules.texts_problem(texts)
    if problem:
        return [problem]
    s = ctx.view.borders
    rows = ctx.rows
    keys = [(e["event"], e["order"]) for e in doc["lines"]]
    scene_rows = [r for r in rows or [] if r["scene"] == s.event]
    orders = [r["order"] for r in scene_rows] or [
        x["order"] for x in ctx.run.lines or [] if x["scene"] == s.scene
    ]
    speakers = [r["speakerName"] for r in rows or [] if isinstance(r.get("speakerName"), str)]
    found = pass2rules.validate(
        pass2rules.as_doc(texts),
        [pass2rules.key_of(e, o) for e, o in keys],
        pass2rules.shown_names(
            ctx.names, ctx.order, s.scene, min(orders) if orders else None, keys,
            cfg["summary_before_line1"],
        ),
        pass2rules.guarded_names(speakers, ctx.names),
        [r["text"] for r in scene_rows if isinstance(r.get("text"), str)] if rows is not None else None,
        cfg,
        allow_empty=allow_empty,
    )  # fmt: skip
    return [p["message"] for p in found]


def texts_of(doc: dict) -> dict:
    return {
        "summary": dict(doc["summary"]),
        "lines": [{k: e[k] for k in pass2rules.LINE_FIELDS} for e in doc["lines"]],
    }


def same_texts(a: dict, b: dict) -> bool:
    def norm(t: dict):
        return t["summary"], sorted(
            (e["event"], e["order"], e["brief"], e["full"]) for e in t["lines"]
        )

    return norm(a) == norm(b)


def apply_texts(doc: dict, texts: dict, cfg: dict, cps: float) -> dict:
    """New texts on the draft's own groups (code owns keys and shots); movie gap flags recomputed."""
    by = {pass2rules.key_of(e["event"], e["order"]): e for e in texts["lines"]}
    lines = []
    for e in doc["lines"]:
        t = by[pass2rules.key_of(e["event"], e["order"])]
        lines.append({**e, "brief": t["brief"], "full": t["full"]})
    flags = [f for f in doc.get("flags", []) if f.get("flag") != "gap-overflow"]
    if doc["kind"] == "movie":
        flags += pass2rules.gap_flags(lines, cps, cfg["gap_margin"])
    return {**doc, "summary": dict(texts["summary"]), "lines": lines, "flags": flags}


def machine_state(store: Store, scene: str, machine_sha: str | None) -> tuple[dict | None, bool]:
    """(the corrected texts in effect, stale): a correction counts only against the pass2.json file it was made on
    (machine_sha: the SHA-256 of that file's bytes, from load_machine)."""
    c = store.effective(scene, TARGET)
    if c is None or machine_sha is None:
        return None, False
    if c.based_on != machine_sha:
        return None, True
    return c.value, False


def cue_files(folder: Path | None) -> dict[str, Path]:
    """The cue folder's sound files by name: an allow-list, so a request's name is only ever looked up."""
    if folder is None or not folder.is_dir():
        return {}
    return {p.name: p for p in sorted(folder.iterdir()) if p.is_file() and CUE.fullmatch(p.name)}


def payload(ctx: Context, data: Path, store: Store, cues: list[str]) -> dict:
    """GET /api/scene/{scene}/listen. Carries speaker names and unvoiced lines from the table: served to the local
    page only, never cached (Cache-Control: no-store)."""
    v, s = ctx.view, ctx.view.borders
    cfg = load_config(data)
    rate = read_rate(data)
    placed, unplaced = scene_lines(ctx.run.lines, s.scene, s.event, ctx.rows, ctx.names, ctx.order)
    shots = read_shots(ctx.scene_dir)
    draft = machine = machine_sha = draft_error = machine_error = None
    try:
        draft = load_doc(ctx.scene_dir / DRAFT, machine=False)
    except SourceError as e:
        draft_error = str(e)
    try:
        got = load_machine(ctx.scene_dir)
        if got is not None:
            machine, machine_sha = got
    except SourceError as e:
        machine_error = str(e)
    corrected, stale = machine_state(store, s.scene, machine_sha)
    notes = list(ctx.run.notes)
    if ctx.rows is None:
        notes.append("start fleet-review with --table to hear speaker names and unvoiced lines")
    if ctx.names is None:
        notes.append(
            "no names.json for this chapter yet: no speaker names are said, and a text may name nobody"
        )
    if shots is None:
        notes.append("no manifest.tsv for this scene: a draft and the T preview need its shots")
    if stale:
        notes.append(
            "pass 2 ran again since your last edit; the edit is kept in the log but not shown"
        )
    return {
        "scene": s.scene,
        "event": s.event,
        "kind": s.kind,
        "chapter": s.chapter,
        "start": v.start.value,
        "end": v.end.value,
        "table": ctx.rows is not None,
        "lines": placed,
        "unplaced": unplaced,
        "shots": shots,
        "draft": draft,
        "draft_error": draft_error,
        "machine": machine,
        "machine_error": machine_error,
        "corrected": corrected,
        "config": cfg,
        "cps": pass2rules.speech_cps(rate, cfg),
        "rate": rate,
        "model": player_model()["entries"],
        "pass2_built": False,
        "cues": cues,
        "notes": notes,
    }
```

- [ ] **Step 4: Add the routes**

In `review/src/fleet_review/app.py`:
1. Imports: add `from . import listen, pages` (replacing `from . import pages`).
2. Signature: add `cues: Path | None = None,` after `table: Path | None = None,`, and below the `table = ...` line:
   `cues = cues.resolve() if cues is not None else None  # the mod's cue sounds, local only`.
3. Before `return app`, add:

```python
def room(scene: str) -> listen.Context:
    scenes, view, _ = view_of(scene)
    folder = chapter_dirs(data, scenes)[view.borders.chapter]
    try:
        return listen.context(data, scenes, view, folder, table)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e


def refuse_extra(body: dict, allowed: set[str]) -> None:
    extra = sorted(set(body) - allowed)
    if extra:
        raise HTTPException(400, f"unknown keys: {', '.join(extra)}")


def texts_from(body: dict) -> dict:
    return {"summary": body.get("summary"), "lines": body.get("lines")}


@app.get("/api/scene/{scene}/listen")
def api_listen(scene: str):
    ctx = room(scene)
    body = listen.payload(ctx, data, store, list(listen.cue_files(cues)))
    return JSONResponse(body, headers={"Cache-Control": "no-store"})


@app.post("/api/scene/{scene}/draft")
def save_draft(scene: str, body: dict):
    ctx = room(scene)
    path = ctx.scene_dir / listen.DRAFT
    cfg = listen.load_config(data)
    action = body.get("action")
    if action == "create":
        refuse_extra(body, {"action"})
        if path.exists():
            raise HTTPException(409, "this scene already has a draft")
        try:
            doc = listen.blank_draft(ctx, cfg)
        except listen.NotReady as e:
            raise HTTPException(409, str(e)) from e
        listen.write_json_atomic(path, doc)
        return {"draft": doc}
    if action != "save":
        raise HTTPException(400, "action must be create or save")
    refuse_extra(body, {"action", "summary", "lines"})
    try:
        doc = listen.load_doc(path, machine=False)
    except SourceError as e:
        raise HTTPException(409, f"{e}; fix or delete the draft file") from e
    if doc is None:
        raise HTTPException(404, "no draft for this scene")
    texts = texts_from(body)
    errors = listen.check(ctx, doc, texts, cfg, allow_empty=True)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    cps = pass2rules.speech_cps(listen.read_rate(data), cfg)
    new = listen.apply_texts(doc, texts, cfg, cps)
    listen.write_json_atomic(path, new)
    return {"draft": new}


@app.post("/api/scene/{scene}/pass2")
def save_pass2(scene: str, body: dict):
    ctx = room(scene)
    refuse_extra(body, {"action", "summary", "lines", "reason"})
    if body.get("action") != "save":
        raise HTTPException(400, "action must be save")
    reason = body.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise HTTPException(400, "reason is text")
    try:
        got = listen.load_machine(ctx.scene_dir)
    except SourceError as e:
        raise HTTPException(409, str(e)) from e
    if got is None:
        raise HTTPException(404, "no pass2.json for this scene: pass 2 has not run")
    machine, machine_sha = got
    texts = texts_from(body)
    errors = listen.check(ctx, machine, texts, listen.load_config(data), allow_empty=False)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    kind = "confirm" if listen.same_texts(texts, listen.texts_of(machine)) else "set"
    c = store.add(
        scene,
        listen.TARGET,
        kind,
        texts,
        based_on=machine_sha,  # the SHA-256 of pass2.json's bytes, as pass 2's plan expects
        producer=machine.get("model"),
        reason=reason,
    )
    return {"recorded": [c.id]}


@app.post("/api/speech-rate")
def speech_rate(body: dict):
    try:
        return listen.write_rate(data, body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/pass2-config")
def pass2_config(body: dict):
    if set(body) != set(pass2rules.TUNABLE):
        raise HTTPException(400, "send {snap_t}: T, the only value the room may set")
    try:
        return listen.save_t(data, body["snap_t"])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/media/cue/{name}")
def cue(name: str):
    path = listen.cue_files(cues).get(name)  # looked up in the allow-list, never joined onto a path
    if path is None:
        raise HTTPException(404)
    return FileResponse(path, media_type=listen.CUE_TYPES[path.suffix])
```

Also add to the imports of `app.py`: `from . import pass2rules`. (`based_on` is the file hash from
`listen.load_machine`; `canonical_sha` is not used by the room.)

- [ ] **Step 5: Add `serve --cues`**

In `review/src/fleet_review/cli.py`, after the `--table` argument of `serve`:

```python
    serve.add_argument(
        "--cues",
        type=Path,
        help="a local folder of the mod's cue sounds for the listening room (optional; never committed)",
    )
```

After the table check (`if table is not None and not table.is_dir(): ...`):

```python
    cues = getattr(a, "cues", None)
    if cues is not None and not cues.is_dir():
        print(f"no cue folder: {cues}", file=sys.stderr)
        return 2
```

and pass it on: `create_app(a.data, token, port, store=store, table=table, cues=cues),`.

- [ ] **Step 6: Run the tests and mutants**

Run: `uv run --project review pytest review/tests/test_listen.py review/tests/test_cli.py -q`
Expected: PASS.

Run (each must print `CAUGHT`):
- `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py '        "flags": j["flags"],' '        "flags": [],' --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py "if c.based_on != machine_sha:" "if False:" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py "return doc, hashlib.sha256(raw).hexdigest()" "return doc, hashlib.sha256(json.dumps(doc).encode()).hexdigest()" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py "if a < b or (a == b and at[\"order\"] <= order):" "if True:" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py "    placed = pass2rules.occurrences(placed)" "    placed = [{**x, \"occurrence\": x[\"order\"]} for x in placed]" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/listen.py "for o in range(orders[0] + 1, orders[-1])" "for o in range(orders[0], orders[0])" --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/app.py '            refuse_extra(body, {"action"})' "            pass" --pkg review`

The atomic write (temp file + `os.replace`) is checked by review and by the no-leftover assertion, not by a mutant:
a non-atomic write leaves no trace a test can see.

- [ ] **Step 7: Run the whole review suite, then commit**

Run: `uv run --project review pytest review/tests -q`
Expected: PASS.

```bash
git add review/src/fleet_review/listen.py review/src/fleet_review/app.py review/src/fleet_review/cli.py review/tests/test_listen.py review/tests/test_cli.py
git commit -F - <<'EOF'
feat(review): the listening room's data, drafts and speech rate (ADR 0054)

One payload per scene: placed and unplaced lines, shots, the hand draft,
pass 2's output with corrections, the player model, config and speech
rate. Drafts are created by pass 2's join and saved atomically after
pass 2's checks; pass2.json edits go to the corrections log; the measured
speech rate and a tuned T are written under review/. serve gains --cues.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 4: The listen page shell, its styles and the links to it

**Files:**
- Modify: `review/src/fleet_review/pages.py` (constants, `listen_page`, `assets()`, scene page link, chapter panel link)
- Modify: `review/src/fleet_review/app.py` (the HTML route)
- Modify: `review/src/fleet_review/static/chapter.js` (`openPanel` sets the listen link)
- Modify: `review/src/fleet_review/static/review.css` (append the room's styles)
- Test: `review/tests/test_pages.py` (append), `review/tests/test_listen.py` (append)

**Interfaces:**
- Consumes: Task 2 `static/pass2join.js`; existing `pages._page(title, body, crumb, scripts)`, `asset_url`, `esc`.
- Produces: `pages.listen_page(view: SceneView) -> str`; constants `pages.CLOSE_NOTE`, `pages.NO_VOICES`,
  `pages.RUN_PASS2_WHY`, `pages.T_NOTE`; element ids later tasks fill (exact): `listen` (section, `data-scene`,
  `data-kind`, `data-start`, `data-end`; `data-ready="1"` is set by listen.js), `notes`, `video`, `clock`, `box`,
  `strip-title`, `strip-mode`, `strip`, `close-note`, `unplaced-title`, `unplaced`, `speech-log`, `pace-recorded`,
  `pace-wait`, `pacing-note`, `no-voices`, `voice`, `rate`, `rate-value`, `rate-out`, `save-rate`, `switches`,
  `t-slider`, `t-out`, `t-note`, `t-new`, `save-t`, `copy-settings`, `run-pass2`, `run-pass2-why`,
  `settings-text`, `entries-body`, `said`. CSS classes later tasks use: `.overlap-svg rect.voice|speech|warn|gap|overrun`,
  `line.head`, `.entry-grid`, `.entry-row` (`.open`, `.moving`, `.head`), `.entry-label`, `.entry-cell`, `.field`,
  `.field-tools`, `.counter` (`.over`), `.gapinfo` (`.over`), `.moves`, `.col-head`, `.speech-log`, `.unplaced`,
  `.switches .source`, `.settings-text`.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_pages.py`:

```python
def _view(data, store, scene="ch1-s002"):
    from fleet_review.sources import load_scenes
    from fleet_review.state import scene_views

    return scene_views(load_scenes(data), store)[scene]


LISTEN_IDS = (
    "listen", "notes", "video", "clock", "box", "strip-title", "strip-mode", "strip", "close-note",
    "unplaced-title", "unplaced", "speech-log", "pace-recorded", "pace-wait", "pacing-note", "no-voices", "voice",
    "rate", "rate-value", "rate-out", "save-rate", "switches", "t-slider", "t-out", "t-note", "t-new", "save-t",
    "copy-settings", "run-pass2", "run-pass2-why", "settings-text", "entries-body", "said",
)  # fmt: skip


def test_listen_page_carries_the_room(data, store):
    from fleet_review import pages

    html = pages.listen_page(_view(data, store))
    assert "src='/media/ch1-s002/preview?from=10.000&to=30.000'" in html, (
        "the clip is the scene, start to end"
    )
    for name in LISTEN_IDS:
        assert f"id={name} " in html or f"id={name}>" in html, name
    assert "data-scene='ch1-s002' data-kind='evt' data-start='10.000' data-end='30.000'" in html
    assert "<div id=said class=sr-only aria-live=polite></div>" in html
    assert "<button id=run-pass2 disabled aria-describedby=run-pass2-why>" in html
    for text in (pages.RUN_PASS2_WHY, pages.CLOSE_NOTE, pages.NO_VOICES, pages.T_NOTE):
        assert text in html
    assert "in-engine scene" in html and "pass2join.js" in html


def test_listen_page_escapes_the_scene(data, store):
    from dataclasses import replace

    from fleet_review import pages

    view = _view(data, store)
    view = replace(view, borders=replace(view.borders, scene="a'b<c", event="e<1>"))
    html = pages.listen_page(view)
    assert "a'b<c" not in html and "a&#x27;b&lt;c" in html and "e&lt;1&gt;" in html


def test_the_scene_page_and_the_chapter_panel_link_the_room(data, store):
    from fleet_review import pages
    from fleet_review.pages import asset

    assert "href='/scene/ch1-s002/listen'" in pages.scene_page(_view(data, store), None, False)
    assert "id=p-listen" in pages.chapter_page("ch1", False)
    js = asset("chapter.js").decode("utf-8")
    assert 'getElementById("p-listen").href = `/scene/${encodeURIComponent(l.scene)}/listen`' in js
```

Append to `review/tests/test_listen.py`:

```python
def test_the_listen_page_is_served_and_404_for_an_unknown_scene(make_client):
    c = make_client()
    r = c.get("/scene/ch1-s002/listen")
    assert r.status_code == 200 and "id=entries-body" in r.text
    assert c.get("/scene/nope/listen").status_code == 404
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run --project review pytest review/tests/test_pages.py review/tests/test_listen.py -q`
Expected: FAIL: `AttributeError: module 'fleet_review.pages' has no attribute 'listen_page'`, the link test, and the
route test (404 for `/scene/ch1-s002/listen`).

- [ ] **Step 3: Write the page**

In `review/src/fleet_review/pages.py`, change `assets()`'s list to
`names = ["review.js", "chapter.js", "review.css", "pass2join.js"] + [...]` (keep the fonts part), and append:

```python
CLOSE_NOTE = (
    "Box close times are estimates: the recording does not mark them, so a box is taken to close when the next "
    "line starts, the latest it can."
)
NO_VOICES = (
    "No speech voices are installed, so nothing is spoken; the log and the strip still show what the mod would "
    "say. Add a voice in Windows Settings, Time and language, Speech."
)
RUN_PASS2_WHY = "Pass 2 is not built yet (ADR 0053); this runs it again once it is."
T_NOTE = "Previews which entries would move to another line. Texts stay with their shots until pass 2 runs again."
LISTEN_SCRIPTS: tuple[str, ...] = ("pass2join.js",)


def listen_page(view: SceneView) -> str:
    """The listening room's shell (ADR 0054); its scripts fill it from /api/scene/{scene}/listen. The clip runs from
    the scene's start to its end, so the video's time is seconds from the scene's start."""
    s = view.borders
    lo, hi = view.start.value, view.end.value
    scene = esc(s.scene)
    stage = (
        "<div class=stage>"
        f"<video id=video controls preload=auto src='/media/{scene}/preview?from={lo:.3f}&to={hi:.3f}'></video>"
        "<div class=readout><span id=clock class=num>0.00 s</span><span id=box class=dim></span></div>"
        "<h2 class=row-title id=strip-title>Overlap <span id=strip-mode class=dim></span></h2>"
        "<div id=strip class=overlap role=img aria-labelledby=strip-title></div>"
        "<div class=legend><span class=k-voice>voice</span><span class=k-speech>the mod's speech</span>"
        "<span class=k-warn>cut off, or over a voice</span><span class=k-gap>movie gap</span></div>"
        f"<p id=close-note class=keys>{esc(CLOSE_NOTE)}</p>"
        "<h2 class=row-title id=unplaced-title>Unplaced lines</h2>"
        "<ul id=unplaced class=unplaced aria-labelledby=unplaced-title></ul>"
        "<h2 class=row-title id=log-title>Spoken</h2>"
        "<ol id=speech-log class=speech-log aria-labelledby=log-title></ol>"
        "</div>"
    )
    side = (
        "<aside class=side>"
        "<fieldset class=pacing><legend>Pacing</legend>"
        "<label class=check><input type=radio name=pacing id=pace-recorded value=recorded checked> "
        "As recorded</label>"
        "<label class=check><input type=radio name=pacing id=pace-wait value=wait> Wait at boxes</label>"
        "<p id=pacing-note class=dim hidden></p></fieldset>"
        "<p class=keys><kbd>F</kbd> detail &middot; <kbd>A</kbd> or <kbd>Enter</kbd> next box &middot; "
        "<kbd>Space</kbd> play or pause &middot; on a pad, R3 and A</p>"
        f"<p id=no-voices class='note stale' hidden>{esc(NO_VOICES)}</p>"
        "<fieldset class=voice><legend>Speech</legend>"
        "<label>Voice <select id=voice></select></label>"
        "<label>Rate <input type=range id=rate min=0.5 max=2 step=0.1 value=1>"
        "<output id=rate-value for=rate>1.0</output></label>"
        "<p id=rate-out class=dim></p><button id=save-rate disabled>Save speech rate</button></fieldset>"
        "<fieldset id=switches class=switches><legend>The mod's open choices</legend></fieldset>"
        "<fieldset class=t-slider><legend>T (snap forward)</legend>"
        "<input type=range id=t-slider min=0 max=3 step=0.05 aria-describedby=t-note>"
        "<output id=t-out for=t-slider></output>"
        f"<p id=t-note class=dim>{esc(T_NOTE)}</p><p id=t-new class=moves></p>"
        "<button id=save-t>Save T</button></fieldset>"
        "<div class=actions><button id=copy-settings>Copy settings</button>"
        "<button id=run-pass2 disabled aria-describedby=run-pass2-why>Run pass 2 again</button></div>"
        f"<p id=run-pass2-why class=dim>{esc(RUN_PASS2_WHY)}</p>"
        "<output id=settings-text class=settings-text></output>"
        f"<p class=links><a href='/scene/{scene}'>Borders</a><a href='/history/{scene}'>History</a></p>"
        "</aside>"
    )
    kind = "in-engine scene" if s.kind == "evt" else "movie"
    body = (
        f"<section id=listen data-scene='{scene}' data-kind='{esc(s.kind)}' "
        f"data-start='{lo:.3f}' data-end='{hi:.3f}'>"
        f"<h1>Listen <span class=dim>{scene}</span></h1>"
        f"<p class=sub>{esc(s.event)} &middot; {kind}</p>"
        "<div id=notes></div>"
        f"<div class=workbench>{stage}{side}</div>"
        "<section id=entries class=entries aria-labelledby=entries-title>"
        "<h2 id=entries-title>Entries</h2><div id=entries-body></div></section>"
        "<div id=said class=sr-only aria-live=polite></div></section>"
    )
    return _page(f"Listen {s.scene}", body, crumb=scene, scripts=LISTEN_SCRIPTS)
```

In `scene_page`, change the `.links` paragraph to add the room first:
`f"<p class=links><a href='/scene/{esc(s.scene)}/listen'>Listen</a><a href='/scene/{esc(s.scene)}?widen=1'>Widen to &plusmn;{WIDE:.0f} s</a>"`
(the rest of the line unchanged).

In `chapter_page`'s panel, change the links paragraph to:
`"<p class=links><a id=p-open href='#'>Open scene at this moment</a><a id=p-listen href='#'>Listen to this scene</a></p></aside>"`.

In `review/src/fleet_review/static/chapter.js`, in `openPanel`, after the line that sets `p-open`'s `href`, add:

```js
    document.getElementById("p-listen").href = `/scene/${encodeURIComponent(l.scene)}/listen`;
```

In `review/src/fleet_review/app.py`, after the `scene_page` route, add:

```python
    @app.get("/scene/{scene}/listen", response_class=HTMLResponse)
    def listen_page(scene: str):
        _, view, _ = view_of(scene)
        return pages.listen_page(view)
```

- [ ] **Step 4: Write the styles**

Append to `review/src/fleet_review/static/review.css`:

```css
/* The listening room (ADR 0054) */
.overlap {
  margin: var(--space-2) 0;
  background: var(--fleet-track);
  border-radius: 4px;
}
.overlap-svg {
  display: block;
  width: 100%;
  height: 4rem;
}
.overlap-svg rect.voice {
  fill: var(--fleet-cut);
}
.overlap-svg rect.speech {
  fill: var(--fleet-scene);
}
.overlap-svg rect.speech.warn,
.overlap-svg rect.overrun {
  fill: var(--conflict);
}
.overlap-svg rect.gap {
  fill: none;
  stroke: var(--fleet-event);
  stroke-width: 1.5;
  vector-effect: non-scaling-stroke;
}
.overlap-svg line.head {
  stroke: var(--fleet-head);
  stroke-width: 2;
  vector-effect: non-scaling-stroke;
}
.legend .k-voice::before {
  background: var(--fleet-cut);
}
.legend .k-speech::before {
  background: var(--fleet-scene);
}
.legend .k-warn::before {
  background: var(--conflict);
}
.legend .k-gap::before {
  border: 1px solid var(--fleet-event);
}
.speech-log,
.unplaced {
  max-height: 12rem;
  overflow: auto;
  margin: 0 0 var(--space-3);
  padding-left: var(--space-5);
  font-size: var(--step--1);
}
.speech-log li[data-state="cut"],
.speech-log li[data-state="unspoken"] {
  color: var(--fleet-dim);
}
.side fieldset {
  border: 0;
  border-top: 1px solid var(--rule-soft);
  margin: 0 0 var(--space-3);
  padding: var(--space-3) 0 0;
}
.side fieldset label {
  display: block;
  margin-bottom: var(--space-2);
}
.switches .source {
  display: block;
  color: var(--muted);
}
.settings-text {
  display: block;
  white-space: pre-wrap;
  margin-top: var(--space-2);
}
.entries {
  margin-top: var(--space-6);
}
.entry-grid {
  display: grid;
  gap: var(--space-3);
}
.entry-row {
  display: grid;
  grid-template-columns: 11rem repeat(var(--cols, 1), minmax(0, 1fr));
  gap: var(--space-4);
  padding: var(--space-3);
  border: 1px solid var(--rule-soft);
  border-left: 4px solid transparent;
  border-radius: var(--radius);
}
.entry-grid.cols-2 .entry-row {
  --cols: 2;
}
.entry-row.head {
  border: 0;
  padding-block: 0;
  font-weight: 600;
}
.entry-row.open {
  border-left-color: var(--accent);
  background: var(--raised);
}
.entry-row.moving {
  border-left-color: var(--neighbour);
}
.entry-cell textarea {
  width: 100%;
}
.field {
  display: block;
}
.field-tools {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--space-2);
  font-size: var(--step--1);
}
.counter.over,
.gapinfo.over {
  color: var(--conflict);
  font-weight: 600;
}
.moves {
  color: var(--neighbour);
  font-size: var(--step--1);
}
```

- [ ] **Step 5: Run the tests**

Run: `uv run --project review pytest review/tests/test_pages.py review/tests/test_listen.py review/tests/test_chapter.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/pages.py review/src/fleet_review/app.py review/src/fleet_review/static/chapter.js review/src/fleet_review/static/review.css review/tests/test_pages.py review/tests/test_listen.py
git commit -F - <<'EOF'
feat(review): the listen page shell and its links (ADR 0054)

/scene/{id}/listen: the scene's clip, the overlap strip, the spoken log,
pacing, speech and switch controls, the T slider and the entries panel,
with the close-time estimate labelled. The scene page and the chapter
view's panel link to it.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 5: Demo media and drafts, and the listen check's harness

**Files:**
- Modify: `review/src/fleet_review/demo.py`
- Create: `review/tools/listen-check.mjs`
- Test: `review/tests/test_demo.py` (append)

**Interfaces:**
- Consumes: Task 2 `pass2rules.defaults/occurrences/join/merge_shots/gap_flags/as_doc/validate`; Task 3
  `listen.load_doc/texts_of` and the payload; Task 4 the page and `pass2join.js` on it.
- Produces (`fleet_review.demo`): `VIDEO = "demo-tones.mp4"`, `SPEAKERS = ("Ilse", "Bram")`,
  `speaker(order: int) -> str` (odd orders `Ilse`, even `Bram`), `UNPLACED = ("d1-s002", 6, "Leave the lantern by the
  door.")`, `NAMES` (the demo's `names.json`), `DRAFTS`, `MACHINE`, `MACHINE_META`; demo files `d1/names.json`,
  `d1-s001/manifest.tsv`, `d1-s001/pass2-draft.json`, `d1-s002/manifest.tsv`, `d1-s002/pass2-draft.json`,
  `d1-s002/pass2.json`; script-table rows gain `label` (`speaker(order).lower()`) and `speakerName`.
- Produces (`review/tools/listen-check.mjs`): the speech stub (`window.__said` records
  `{text, at, end?, cut}`; `window.__stubCps` = 15; `sessionStorage.noVoices = "1"` empties `getVoices()`;
  `window.__pad` fakes a standard gamepad) and helpers `open(scene)`, `said()`, `log()`, `setSwitch(name, value)`,
  `playFrom(t)`, `pauseAt(t)`, `clipIs(t)`, used by Tasks 6 and 7. Its demo folder is `<temp>/fleet-review-listen-check`.

- [ ] **Step 1: Write the failing tests**

Append to `review/tests/test_demo.py`:

```python
def test_demo_video_has_a_tone_at_every_voice_time(tmp_path, fake_ffmpeg, calls):
    from fleet_review.demo import LINES, VIDEO

    build(tmp_path / "demo", run=fake_ffmpeg)
    (argv,) = calls
    assert VIDEO == "demo-tones.mp4" and argv[-1].endswith(VIDEO)
    assert any(a.startswith("sine=frequency=330") for a in argv)
    tones = argv[argv.index("-af") + 1]
    for _, _, t, end, *_ in LINES:
        assert f"between(t,{t:.3f},{end:.3f})" in tones


def test_demo_rooms_follow_pass2s_rules(tmp_path, fake_ffmpeg):
    from fleet_review import listen, pass2rules
    from fleet_review.demo import LINES, UNPLACED

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    cfg = pass2rules.defaults()
    script = [x[5] for x in LINES] + [UNPLACED[2]]
    for scene, name in (
        ("d1-s001", "pass2-draft.json"),
        ("d1-s002", "pass2-draft.json"),
        ("d1-s002", "pass2.json"),
    ):
        doc = listen.load_doc(data / scene / name, machine=name == "pass2.json")
        problems = pass2rules.validate(
            pass2rules.as_doc(listen.texts_of(doc)),
            [pass2rules.key_of(e["event"], e["order"]) for e in doc["lines"]],
            {},
            ["Bram", "Ilse"],
            script,
            cfg,
        )
        assert problems == [], (scene, name, problems)
    movie = listen.load_doc(data / "d1-s001" / "pass2-draft.json", machine=False)
    assert [(e["order"], e["at"], e["gap"]) for e in movie["lines"]] == [
        (1, 6.2, 1.3),
        (2, 10.0, 2.0),
    ]
    over = [f for f in movie["flags"] if f["flag"] == "gap-overflow"]
    assert len(over) == 1 and len(over[0]["reasons"]) == 1
    assert over[0]["reasons"][0].startswith("line demo_001:1: ")
    evt = listen.load_doc(data / "d1-s002" / "pass2-draft.json", machine=False)
    assert [(e["order"], e["shots"], e["occurrence"]) for e in evt["lines"]] == [
        (3, [2], 1),
        (4, [3], 1),
    ]  # orders 3 and 5 are Ilse's: 3 is her first played line in this event


def test_demo_room_has_one_unplaced_unvoiced_line(tmp_path, fake_ffmpeg):
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review.app import create_app

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    p = c.get("/api/scene/d1-s002/listen").json()
    assert [(u["order"], u["voiced"], u["speaker"]) for u in p["unplaced"]] == [(6, False, "Bram")]
    assert [x["speaker"] for x in p["lines"]] == ["Ilse", "Bram", "Ilse"]  # from d1/names.json
    assert [x["occurrence"] for x in p["lines"]] == [1, 1, 2]
    assert p["draft"]["producer"] == "hand" and p["machine"]["model"] == "demo-model"
    assert len(p["shots"]) == 3


def test_demo_resets_the_tuned_numbers(tmp_path, fake_ffmpeg):
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    (data / "review" / "pass2-config.json").write_text('{"snap_t": 2.0}', encoding="utf-8")
    (data / "review" / "speech-rate.json").write_text("{}", encoding="utf-8")
    build(data, run=fake_ffmpeg)
    assert not (data / "review" / "pass2-config.json").exists()
    assert not (data / "review" / "speech-rate.json").exists()
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run --project review pytest review/tests/test_demo.py -q`
Expected: FAIL: `ImportError: cannot import name 'VIDEO'`, `'UNPLACED'`, and the payload test (`p["draft"]` is None).

- [ ] **Step 3: Change the demo**

In `review/src/fleet_review/demo.py`:

1. Imports: add `from itertools import pairwise` and `from . import pass2rules`.
2. Give the movie shots: `_scene("d1-s001", "movie", 0.0, 12.0, cuts=(4.0, 8.5)),`.
3. After `FPS = 60 ...`, add:

```python
VIDEO = "demo-tones.mp4"  # renamed with the tone track, so a demo folder's older silent video is not reused
SPEAKERS = ("Ilse", "Bram")  # invented names


def speaker(order: int) -> str:
    """Odd table orders speak as Ilse, even as Bram."""
    return SPEAKERS[(order + 1) % 2]


# An unvoiced line of d1-s002: lines.json lists heard lines only, so it has no time and the room lists it as unplaced.
UNPLACED = ("d1-s002", 6, "Leave the lantern by the door.")

# The demo's <chapter>/names.json, in pass 2's shape: the room says only names from here, never the table's.
NAMES = {
    "chapter": "d1",
    "speakers": [
        {
            "speaker": "Ilse",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s001", "order": 1},
        },
        {
            "speaker": "Bram",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s001", "order": 2},
        },
    ],
}

# Invented hand drafts for the listening room (ADR 0054): the movie's line 1 brief overruns its 1.3 s gap on purpose.
DRAFTS = {
    "d1-s001": {
        "summary": {
            "brief": "A test-pattern street at dusk; lamps dim one by one.",
            "full": "Dusk over a street of colour bars. Lamps along it dim one by one while a wheel turns slowly "
            "above the rooftops.",
        },
        "lines": {
            1: {
                "brief": "Colour bars slide left as the wheel slows and a lantern swings past the gate.",
                "full": "The colour bars slide left, the wheel above the street slows, and a lantern swings past "
                "the open gate.",
            },
            2: {"brief": "The wheel stops.", "full": "The wheel stops, and the street goes still under the last lamp."},
        },
    },
    "d1-s002": {
        "summary": {
            "brief": "Morning in a square of colour bars; a courier waits by the clock.",
            "full": "A square of soft colour bars in early light. A courier with a red scarf waits by the clock "
            "tower, a satchel at their feet.",
        },
        "lines": {
            3: {"brief": "The courier sets a satchel down.",
                "full": "The courier sets a satchel on the cobbles and looks up at the clock."},
            4: {"brief": "Bars of colour fill the clock face.",
                "full": "The clock face fills with bars of colour, and its hands stop at noon."},
        },
    },
}  # fmt: skip
# An invented pass 2 output for d1-s002, so the panel shows the draft and pass 2 side by side.
MACHINE = {
    "d1-s002": {
        "summary": {
            "brief": "A courier waits in a square of colour bars.",
            "full": "A courier in a red scarf waits in a square of colour bars while the tower's face flickers.",
        },
        "lines": {
            3: {"brief": "A satchel is set down.", "full": "A satchel is set down on the cobbles beside the courier."},
            4: {"brief": "The clock face shows colour bars.",
                "full": "The clock face shows colour bars and its hands stand still."},
        },
    },
}  # fmt: skip
MACHINE_META = {
    "key": "0" * 64,
    "model": "demo-model",
    "model_digest": "sha256:" + "0" * 64,
    "prompt_version": "pass2-v1",
}
```

4. Replace `_video_argv` with:

```python
def _tones() -> str:
    """A 330 Hz tone over every invented line's voice span: the demo's stand-in for voices."""
    spans = "+".join(f"between(t,{t:.3f},{end:.3f})" for _, _, t, end, *_ in LINES)
    return f"volume='if({spans},0.25,0)':eval=frame"


def _video_argv(out: Path) -> list[str]:
    return [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=960x540:rate=60:duration={SECONDS}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=330:sample_rate=48000:duration={SECONDS}",
        "-vf",
        "eq=saturation=0.45:brightness=-0.04",  # calmer than raw colour bars, beside the warm palette
        "-af",
        _tones(),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(out),
    ]
```

5. In `_write_run`, the `script-table.jsonl` rows: add `"label": speaker(o).lower(), "speakerName": speaker(o),` to
   each row of the comprehension, and append the unplaced row after it:

```python
            for sc, o, t, _, _, script, _ in LINES
        ]
        + [
            {
                "scene": events[UNPLACED[0]],
                "source": "evt",
                "order": UNPLACED[1],
                "text": UNPLACED[2],
                "voice": False,
                "startFrame": None,
                "label": speaker(UNPLACED[1]).lower(),
                "speakerName": speaker(UNPLACED[1]),
            }
        ],
```

6. Add, after `_write_run`:

```python
def _shot_rows(s: dict) -> list[dict]:
    bounds = [s["start"], *s["cuts"], s["end"]]
    return [
        {"shot": n, "piece": 1, "start": a, "length": round(b - a, 3)}
        for n, (a, b) in enumerate(pairwise(bounds), 1)
    ]


def _manifest(rows: list[dict]) -> str:
    sha = "0" * 64  # the demo cuts no clips: its shots exist in the manifest only
    head = "shot\tpiece\tstart\tlength\tfile\tsha256\n"
    return head + "".join(
        f"{r['shot']:03d}\t{r['piece']}\t{r['start']:.3f}\t{r['length']:.3f}\tshots/{sha}.mp4\t{sha}\n"
        for r in rows
    )


def _write_pass2(data: Path) -> None:
    """names.json, shots, a hand draft per room scene and an invented pass2.json for d1-s002, joined by pass 2's own
    rules."""
    cfg = pass2rules.defaults()
    (data / "d1" / "names.json").write_text(json.dumps(NAMES, indent=1) + "\n", encoding="utf-8")
    for s in SCENES:
        if s["scene"] not in DRAFTS:
            continue
        folder = data / s["scene"]
        folder.mkdir(exist_ok=True)
        rows = _shot_rows(s)
        (folder / "manifest.tsv").write_text(_manifest(rows), encoding="utf-8")
        lines = pass2rules.occurrences([
            {"event": s["event"], "order": o, "t": t, "end": e, "score": score,
             "label": speaker(o).lower()}
            for sc, o, t, e, score, _, _ in LINES
            if sc == s["scene"]
        ])  # fmt: skip
        j = pass2rules.join(
            s["kind"], s["start"], s["end"], lines, pass2rules.merge_shots(rows), cfg
        )
        hand = {"producer": "hand", "snap_t": cfg["snap_t"]}
        made = [("pass2-draft.json", DRAFTS[s["scene"]], hand)]
        if s["scene"] in MACHINE:
            made.append(("pass2.json", MACHINE[s["scene"]], MACHINE_META))
        for name, texts, meta in made:
            doc_lines = [{**g, **texts["lines"][g["order"]]} for g in j["lines"]]
            flags = list(j["flags"])
            if s["kind"] == "movie":
                flags += pass2rules.gap_flags(doc_lines, cfg["fallback_cps"], cfg["gap_margin"])
            doc = {"scene": s["scene"], "kind": s["kind"], **meta, "flags": flags,
                   "summary": texts["summary"], "lines": doc_lines}  # fmt: skip
            if "firstLineAt" in j:
                doc["firstLineAt"] = j["firstLineAt"]
            (folder / name).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
```

7. In `build`: the `written` list becomes

```python
    written = [MARKER, VIDEO, "d1", "d1/borders.json", "d1/lines.json", "d1/heard.json", "d1/report.json",
               "d1/names.json", "d1-s001", "d1-s001/manifest.tsv", "d1-s001/pass2-draft.json",
               "d1-s002", "d1-s002/card-draft.json", "d1-s002/manifest.tsv", "d1-s002/pass2-draft.json",
               "d1-s002/pass2.json", "review", "review/corrections.db", "review/pass2-config.json",
               "review/speech-rate.json", "table", "table/script-table.jsonl", "table/evt-timeline.jsonl"]  # fmt: skip
```

   `src = data / VIDEO`; call `_write_pass2(data)` right after `_write_run(data, doc["source_sha256"])`; and after the
   corrections log is deleted (inside the same `try`, after `db.unlink(missing_ok=True)`):

```python
for tuned in (
    "pass2-config.json",
    "speech-rate.json",
):  # a demo starts from the provisional numbers
    (data / "review" / tuned).unlink(missing_ok=True)
```

- [ ] **Step 4: Run the demo tests**

Run: `uv run --project review pytest review/tests/test_demo.py -q`
Expected: PASS (the earlier demo tests too: 8 scenes, 17 lines, the same queue reasons).

- [ ] **Step 5: Write the listen check's harness**

Create `review/tools/listen-check.mjs`:

```js
// The listening room in a real browser, on `fleet-review demo` data (ADR 0054).
//   node review/tools/listen-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// The speech API is stubbed: it records what is said and when (video time), and "speaks" at __stubCps characters per
// second, so the checks can assert the mod's rules without a voice. Nothing leaves the machine.
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const REVIEW = join(dirname(fileURLToPath(import.meta.url)), "..");
const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const V = "document.getElementById('video')";

const STUB = `(() => {
  const said = window.__said = [];
  window.__stubCps = 15;
  const noVoices = sessionStorage.getItem("noVoices") === "1";
  const clip = () => document.getElementById("video")?.currentTime ?? 0;
  let queue = [], cur = null;
  function next() {
    if (cur || !queue.length) return;
    const u = cur = queue.shift();
    const rec = u._rec = { text: u.text, at: clip(), cut: false };
    said.push(rec);
    setTimeout(() => u.onstart?.({}), 0);
    u._timer = setTimeout(() => {
      if (cur !== u) return;
      rec.end = clip(); cur = null; u.onend?.({}); next();
    }, 1000 * [...u.text].length / window.__stubCps / (u.rate || 1));
  }
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; this.rate = 1; this.voice = null; } };
  const synth = {
    getVoices: () => noVoices ? [] : [{ name: "Stub voice", lang: "en-US", voiceURI: "stub", default: true, localService: true }],
    speak(u) { queue.push(u); next(); },
    cancel() {
      queue = [];
      const u = cur; cur = null;
      if (u) { clearTimeout(u._timer); u._rec.cut = true; u._rec.end = clip(); u.onerror?.({ error: "interrupted" }); }
    },
    get speaking() { return !!cur; },
    pause() {}, resume() {}, addEventListener() {}, removeEventListener() {},
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  window.__pad = null; // a fake standard-mapping gamepad: {index, buttons: [{pressed}]}
  Object.defineProperty(navigator, "getGamepads", { value: () => (window.__pad ? [window.__pad] : []), configurable: true });
})();`;

let demo, b;
try {
  demo = await startDemo("fleet-review-listen-check");
  b = await startEdge();
  const offsite = [];
  b.on(e => {
    if (e.method === "Network.requestWillBeSent" && !e.params.request.url.startsWith(demo.base)
        && !e.params.request.url.startsWith("data:")) offsite.push(e.params.request.url);
  });
  await b.send("Network.enable");
  await b.send("Page.addScriptToEvaluateOnNewDocument", { source: STUB });
  await b.go(demo.login);

  const READY = `${V}.readyState >= 1 && !!window.Pass2Join`; // Task 6 waits for listen.js's data-ready instead
  const open = async scene => {
    await b.go(`${demo.base}/scene/${scene}/listen`);
    return b.until(READY, 90000);
  };
  const said = () => b.js("window.__said.map(s => ({ ...s }))");
  const log = () => b.js("[...document.querySelectorAll('#speech-log li')].map(li => ({ ...li.dataset, text: li.textContent }))");
  const setSwitch = (name, value) => b.js(`(() => { const el = document.getElementById('sw-${name}');
    if (el.type === 'checkbox') el.checked = ${JSON.stringify(value)}; else el.value = ${JSON.stringify(value)};
    el.dispatchEvent(new Event('change')); return 0; })()`);
  const pauseAt = async t => {
    await b.js(`(() => { window.ListenRoom?.cut(ListenPlan.ALL); ${V}.pause(); ${V}.currentTime = ${t};
      window.__said.length = 0; return 0; })()`);
    await b.until(`!${V}.seeking`);
    await sleep(100);
  };
  const playFrom = async t => { await pauseAt(t); await b.js(`${V}.play().then(() => 0)`); };
  const clipIs = t => `${V}.currentTime >= ${t}`;

  // the page and the demo media
  check("the room's page loads with the scene's clip", await open("d1-s002"), await b.js(`${V}.src`));
  await b.js(`${V}.currentTime = 2.0; ${V}.play().then(() => 0)`);
  await sleep(800);
  await b.js(`${V}.pause()`);
  check("the demo clip carries the tone track", await b.js(`${V}.webkitAudioDecodedByteCount > 0`),
        await b.js(`${V}.webkitAudioDecodedByteCount`));

  // the browser's join is pass 2's join: the page's Pass2Join against the shared golden files
  const GOLDEN = join(REVIEW, "tests", "golden", "pass2");
  const DEFAULTS = readFileSync(join(REVIEW, "src", "fleet_review", "pass2-config.json"), "utf8");
  const golden = readdirSync(GOLDEN).filter(f => /^join-.*\.json$/.test(f)).sort()
    .map(f => ({ name: f, ...JSON.parse(readFileSync(join(GOLDEN, f), "utf8")) }));
  const got = await b.js(`(${JSON.stringify(golden)}).map(c => JSON.stringify(Pass2Join.expectOf(Pass2Join.join(
    c.kind, c.scene.start, c.scene.end, c.lines, c.shots, { ...${DEFAULTS}, ...c.config }))))`);
  golden.forEach((c, i) => check(`[page join] ${c.name}`,
    isDeepStrictEqual(JSON.parse(got[i]), { ...c.expect, flags: [...c.expect.flags].sort() }), got[i]));

  // -- Task 6: the room's behaviour --
  // -- Task 7: strip, entries, T slider --

  check("nothing was fetched from outside the app", offsite.length === 0, offsite.join(" ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
```

- [ ] **Step 6: Run the browser check**

Run: `node review/tools/listen-check.mjs`
Expected: `ALL PASS (10)` (page, tone track, 7 golden join files, no off-site requests). The first run encodes the demo video
with its tones (about a minute).

- [ ] **Step 7: Run the existing browser check (the demo changed)**

Run: `node review/tools/browser-check.mjs`
Expected: `ALL PASS (n)` with the same count as before this task.

- [ ] **Step 8: Commit**

```bash
git add review/src/fleet_review/demo.py review/tests/test_demo.py review/tools/listen-check.mjs
git commit -F - <<'EOF'
feat(review): demo voices as tones, room drafts and the listen check (ADR 0054)

The demo video gains a 330 Hz tone over every invented line's voice span;
the movie and one in-engine scene get shots, invented hand drafts (one
brief overruns its gap; one unvoiced line is unplaced) and an invented
pass2.json, and the chapter gets an invented names.json in pass 2's
shape. listen-check.mjs stubs the speech API and pins the page's join to
the shared golden files.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 6: What is said when: the plan, the speech queue, pacing, keys and switches

**Files:**
- Create: `review/src/fleet_review/static/listen-plan.js`
- Create: `review/src/fleet_review/static/listen.js`
- Modify: `review/src/fleet_review/pages.py` (`assets()`, `LISTEN_SCRIPTS`)
- Modify: `review/tools/js-check.mjs` (append the plan's tests), `review/tools/cdp.mjs` (keys F, A, Space),
  `review/tools/listen-check.mjs` (READY; the behaviour checks)
- Test: `review/tests/test_pages.py` (append)

**Interfaces:**
- Consumes: Task 1 entry names and choice strings; Task 3 payload keys; Task 4 element ids; Task 5 stub and helpers;
  `review.js` globals `post(url, body)` and `toast(message, error)`.
- Produces (`globalThis.ListenPlan`): `ALL` (`["reading", "description", "summary", "gap", "cue"]`), `keyOf(x)`,
  `chars(s)`, `byTime(lines)`, `emptyEntries()`, `entriesOf(doc, corrected | null) -> {summary: {brief, full},
  lines: [{event, order, brief, full, shots, at?, gap?}]}`, `entryOf(entries, key)`, `readingText(line)`,
  `unplacedText(u, table)`, `schedule(room, entries, sw) -> [{at, kind, key, entry?}]` (kinds `open`, `voice-end`,
  `close`, `summary`, `gap`, `gap-end`; `at` in clip seconds), `openLine(room, clip)`, `inEffect(room, entries, clip)
  -> {key, brief, full} | null`, `gapAt(entries, clip)`, `fTexts(d, sw) -> [string]`, `voiceSpans(room) ->
  [{from, to, key}]`, `simulate(room, entries, sw, cps) -> [{source, key, text, from, to, cut, overVoice, warn}]`,
  `warn(spans, voices)`, `rateOf(samples) -> number | null`, `settingsText(model, sw, {pacing, voice, rate,
  measured}) -> string`.
- Produces (`window.ListenRoom`, set before the `listen-ready` event on `document` and `data-ready="1"` on
  `#listen`): `data`, `sw`, `pacing()`, `clip()`, `say(text, source, key)`, `cut(sources)`, `nextBox()`, `detail()`,
  `entries()`, `speaking()`, `sources`, `setSource(which, entries)`, `speakFrom(which)`, `openLine()`, `spans()`,
  `passDone()`, `samples()`, `cps()`, `voiceName()`, `rate()`, `hasVoices()`, `on(name, fn)` with names `tick`
  (`fn(clipSeconds)`), `change`, `pass`. Switch inputs have ids `sw-<entry name>`.

- [ ] **Step 1: Write the failing tests**

Append to `review/tools/js-check.mjs`:

```js
// listen-plan.js: what the mod says, and when (ADR 0054)
const LP = load("pass2join.js", "listen-plan.js").ListenPlan;
const MODEL = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "player-model.json"), "utf8")).entries;
const SW = Object.fromEntries(Object.entries(MODEL).map(([k, e]) => [k, e.value]));
const EVT = { kind: "evt", start: 12, end: 34, lines: [
  { event: "demo_002", order: 3, t: 14, end: 17.5, speaker: "Ilse" },
  { event: "demo_002", order: 4, t: 21, end: 24, speaker: "Bram" },
  { event: "demo_002", order: 5, t: 28, end: 31.5, speaker: "Ilse" },
] };
const ENTRIES = { summary: { brief: "Summary.", full: "Summary, in full." }, lines: [
  { event: "demo_002", order: 3, brief: "Three.", full: "Three, in full.", shots: [2] },
  { event: "demo_002", order: 4, brief: "Four.", full: "Four, in full.", shots: [3] },
] };
const MOVIE = { kind: "movie", start: 0, end: 12, lines: [
  { event: "demo_001", order: 1, t: 3, end: 6.2, speaker: "Ilse" },
  { event: "demo_001", order: 2, t: 7.5, end: 10, speaker: "Bram" },
] };
const GAPS = { summary: { brief: "Dusk.", full: "" }, lines: [
  { event: "demo_001", order: 1, brief: "x".repeat(78), full: "", at: 6.2, gap: 1.3, shots: [2] },
  { event: "demo_001", order: 2, brief: "The wheel stops.", full: "", at: 10, gap: 2, shots: [3] },
] };
const B = ev => plain(ev.map(e => `${e.at}:${e.kind}:${e.key}`));
const reading = (spans, key) => spans.find(s => s.source === "reading" && s.key === key);

test("schedule: boxes open at line times, close at the next line's start, the summary after line 1's voice", () => {
  const ev = LP.schedule(EVT, ENTRIES, SW);
  assert.deepStrictEqual(B(ev), [
    "2:open:demo_002:3", "5.5:voice-end:demo_002:3", "5.5:summary:summary", "9:close:demo_002:3",
    "9:open:demo_002:4", "12:voice-end:demo_002:4", "16:close:demo_002:4", "16:open:demo_002:5",
    "19.5:voice-end:demo_002:5", "22:close:demo_002:5",
  ]);
  assert.deepStrictEqual(plain(ev.filter(e => e.kind === "open").map(e => e.entry)), [true, true, false]);
});

test("schedule: 'before line 1' moves the summary to the start", () => {
  const ev = LP.schedule(EVT, ENTRIES, { ...SW, summary_when: "before line 1" });
  assert.equal(`${ev[0].at}:${ev[0].kind}`, "0:summary");
});

test("no lines: only the summary, at 0", () => {
  const room = { ...EVT, lines: [] };
  assert.deepStrictEqual(B(LP.schedule(room, ENTRIES, SW)), ["0:summary:summary"]);
  assert.equal(LP.openLine(room, 5), null);
  assert.equal(LP.inEffect(room, ENTRIES, 5), null);
});

test("inEffect: the latest entry at or before the open box; nothing before the first box", () => {
  assert.equal(LP.inEffect(EVT, ENTRIES, 1), null);
  assert.equal(LP.inEffect(EVT, ENTRIES, 3).brief, "Three.");
  assert.equal(LP.inEffect(EVT, ENTRIES, 17).key, "demo_002:4"); // line 5's box has no entry of its own
});

test("fTexts: brief, full, or brief then full", () => {
  const d = { brief: "B.", full: "F." };
  assert.deepStrictEqual(plain(LP.fTexts(d, SW)), ["B."]);
  assert.deepStrictEqual(plain(LP.fTexts(d, { ...SW, f_first_text: "full" })), ["F."]);
  assert.deepStrictEqual(plain(LP.fTexts(d, { ...SW, f_first_text: "brief then full" })), ["B.", "F."]);
});

test("simulate: a closing box cuts its line reading; with the switch off it runs on", () => {
  const on = reading(LP.simulate(EVT, ENTRIES, SW, 0.5), "demo_002:3"); // "Ilse" takes 8 s at 0.5 cps
  assert.equal(on.cut, true);
  assert.equal(on.to, 9);
  assert.equal(on.warn, true);
  const off = reading(LP.simulate(EVT, ENTRIES, { ...SW, window_close_stops_reading: false }, 0.5), "demo_002:3");
  assert.equal(off.cut, false);
  assert.ok(off.to > 9);
});

test("simulate: the summary is not cut on close, and a summary over a voice is marked", () => {
  const long = { ...ENTRIES, summary: { brief: "x".repeat(60), full: "" } };
  const s = LP.simulate(EVT, long, SW, 15).find(x => x.source === "summary"); // 5.5 s + 4 s runs into 9 s
  assert.equal(s.cut, false);
  assert.equal(s.overVoice, true);
  assert.equal(LP.simulate(EVT, ENTRIES, SW, 15).find(x => x.source === "summary").overVoice, false);
});

test("movie: the summary at the start, gap text at at; none with the switch off", () => {
  const ev = LP.schedule(MOVIE, GAPS, SW);
  assert.deepStrictEqual(plain(ev.map(e => e.kind)), ["summary", "gap", "gap-end", "gap", "gap-end"]);
  assert.equal(ev[1].at, 6.2);
  assert.ok(Math.abs(ev[2].at - 7.5) < 1e-9);
  const off = LP.schedule(MOVIE, GAPS, { ...SW, movie_gap_text_auto: false });
  assert.deepStrictEqual(plain(off.map(e => e.kind)), ["summary"]);
});

test("zero gap: gap text runs over the next voice", () => {
  const room = { kind: "movie", start: 0, end: 8, lines: [
    { event: "demo_009", order: 1, t: 2, end: 5, speaker: "Ilse" },
    { event: "demo_009", order: 2, t: 4.8, end: 8, speaker: "Ilse" },
  ] };
  const e = { summary: { brief: "", full: "" }, lines: [
    { event: "demo_009", order: 1, brief: "Short text.", full: "", at: 5, gap: 0, shots: [2] },
  ] };
  const s = LP.simulate(room, e, SW, 15).find(x => x.source === "gap");
  assert.equal(s.from, 5);
  assert.equal(s.overVoice, true);
  assert.equal(s.warn, true);
});

test("gapAt: the latest gap text started", () => {
  assert.equal(LP.gapAt(GAPS, 2), null);
  assert.equal(LP.gapAt(GAPS, 7).order, 1);
  assert.equal(LP.gapAt(GAPS, 11).order, 2);
});

test("entriesOf: corrections replace texts; at, gap and shots stay", () => {
  const doc = { summary: { brief: "a", full: "b" },
                lines: [{ event: "e", order: 1, brief: "c", full: "d", at: 1, gap: 2, shots: [4] }] };
  const fixed = { summary: { brief: "A", full: "B" }, lines: [{ event: "e", order: 1, brief: "C", full: "D" }] };
  assert.deepStrictEqual(plain(LP.entriesOf(doc, fixed)), { summary: { brief: "A", full: "B" },
    lines: [{ event: "e", order: 1, brief: "C", full: "D", shots: [4], at: 1, gap: 2 }] });
});

test("unplaced lines: the speaker and the line; without the table, say so", () => {
  assert.equal(LP.unplacedText({ text: "Leave it.", speaker: "Bram" }, true), "Bram: Leave it.");
  assert.equal(LP.unplacedText({ text: null, speaker: null }, false), "(script table not loaded)");
});

test("settingsText lists every open choice and marks the changed ones", () => {
  const t = LP.settingsText(MODEL, { ...SW, summary_mode: "interrupt" },
    { pacing: "wait", voice: "Stub voice", rate: 1, measured: "not measured" });
  assert.ok(t.includes("f_first_text = brief;"), t);
  assert.ok(t.includes("summary_mode = interrupt (default queue)"), t);
  assert.ok(t.includes("Pacing: wait at boxes."), t);
  assert.ok(!t.includes("voiced_name_every_box"), "decided values are not switches");
});

test("rateOf: characters over seconds; null with no samples", () => {
  assert.equal(LP.rateOf([{ chars: 30, seconds: 2 }, { chars: 12, seconds: 1 }]), 14);
  assert.equal(LP.rateOf([]), null);
});
```

Append to `review/tests/test_pages.py`:

```python
def test_listen_scripts_set_text_safely_and_are_served():
    from fleet_review import pages

    assert pages.LISTEN_SCRIPTS == ("pass2join.js", "listen-plan.js", "listen.js")
    for name in pages.LISTEN_SCRIPTS:
        assert name in pages.assets(), name
        js = pages.asset(name).decode("utf-8")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert sink not in js, (name, sink)
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run --project review pytest review/tests/test_js.py review/tests/test_pages.py -q`
Expected: FAIL: `test_js` (Node: `ENOENT ... listen-plan.js`) and `test_listen_scripts_set_text_safely_and_are_served`.

- [ ] **Step 3: Write the plan**

Create `review/src/fleet_review/static/listen-plan.js`:

```js
// What the mod would say in one scene, and when (ADR 0054). Pure functions over the room's payload: listen.js runs
// the schedule against the video; listen-strip.js draws the estimate; review/tools/js-check.mjs tests them in Node.
// Times in a schedule are clip seconds (the clip starts at the scene's start).
"use strict";
(function (root) {
  const ALL = ["reading", "description", "summary", "gap", "cue"];
  const keyOf = x => `${x.event}:${x.order}`;
  const chars = s => [...s].length;
  const byTime = lines => [...lines].sort((a, b) => a.t - b.t || a.order - b.order);
  const emptyEntries = () => ({ summary: { brief: "", full: "" }, lines: [] });

  // the spoken texts: the doc's groups (with at, gap and shots), texts from the corrections when given
  function entriesOf(doc, corrected) {
    const texts = corrected || doc;
    const by = new Map(texts.lines.map(e => [keyOf(e), e]));
    return {
      summary: { brief: texts.summary.brief, full: texts.summary.full },
      lines: doc.lines.map(e => {
        const t = by.get(keyOf(e)) || e;
        const out = { event: e.event, order: e.order, brief: t.brief, full: t.full, shots: e.shots || [] };
        if (e.at !== undefined) { out.at = e.at; out.gap = e.gap; }
        return out;
      }),
    };
  }
  const entryOf = (entries, key) => entries.lines.find(e => keyOf(e) === key) || null;
  const readingText = line => line.speaker || `line ${line.order}`;
  function unplacedText(u, table) {
    if (u.text == null) return table ? "(no text in the script table)" : "(script table not loaded)";
    return u.speaker ? `${u.speaker}: ${u.text}` : u.text;
  }

  const RANK = { close: 0, "gap-end": 1, "voice-end": 2, summary: 3, open: 4, gap: 5 };
  function schedule(room, entries, sw) {
    const c = abs => abs - room.start;
    const has = new Set(entries.lines.map(keyOf));
    const ev = [];
    if (room.kind === "evt") {
      const lines = byTime(room.lines);
      lines.forEach((l, i) => {
        const k = keyOf(l);
        ev.push({ at: c(l.t), kind: "open", key: k, entry: has.has(k) });
        ev.push({ at: c(l.end), kind: "voice-end", key: k });
        // the recording does not mark box closes: the next line's start, the latest a box can close
        ev.push({ at: c(i + 1 < lines.length ? lines[i + 1].t : room.end), kind: "close", key: k });
      });
      if (entries.summary.brief) {
        const at = sw.summary_when === "before line 1" || !lines.length ? 0 : c(lines[0].end);
        ev.push({ at, kind: "summary", key: "summary" });
      }
    } else {
      if (entries.summary.brief) ev.push({ at: 0, kind: "summary", key: "summary" });
      if (sw.movie_gap_text_auto)
        for (const e of entries.lines)
          if (e.at !== undefined && e.brief) {
            ev.push({ at: e.at, kind: "gap", key: keyOf(e) });
            ev.push({ at: e.at + e.gap, kind: "gap-end", key: keyOf(e) });
          }
    }
    return ev.sort((a, b) => a.at - b.at || RANK[a.kind] - RANK[b.kind]);
  }

  function openLine(room, clip) {
    let open = null;
    for (const l of byTime(room.lines)) if (l.t - room.start <= clip) open = l;
    return clip <= room.end - room.start ? open : null;
  }
  function inEffect(room, entries, clip) {
    const open = openLine(room, clip);
    if (!open) return null;
    for (const l of byTime(room.lines).filter(x => x.t <= open.t).reverse()) {
      const e = entryOf(entries, keyOf(l));
      if (e) return { key: keyOf(l), brief: e.brief, full: e.full };
    }
    return null;
  }
  function gapAt(entries, clip) {
    let g = null;
    for (const e of entries.lines) if (e.at !== undefined && e.at <= clip && (!g || e.at >= g.at)) g = e;
    return g;
  }
  function fTexts(d, sw) {
    const pick = sw.f_first_text === "full" ? [d.full] : sw.f_first_text === "brief then full" ? [d.brief, d.full] : [d.brief];
    return pick.filter(Boolean);
  }
  const voiceSpans = room =>
    byTime(room.lines).map(l => ({ from: l.t - room.start, to: l.end - room.start, key: keyOf(l) }));

  // a span is in the warning colour when it was cut or runs over a voice; the name said as a box opens and the
  // cue sit on the voice by design
  function warn(spans, voices) {
    for (const s of spans) {
      s.overVoice = s.source !== "reading" && s.source !== "cue" && voices.some(v => s.from < v.to && s.to > v.from);
      s.warn = !!s.cut || s.overVoice;
    }
    return spans;
  }

  // the estimate before a first play: the schedule run through one queue, as recorded, at cps characters a second
  function simulate(room, entries, sw, cps) {
    const out = [];
    let queue = [], cur = null;
    const seconds = it => (it.source === "cue" ? (Number(sw.cue_tone_ms) || 120) / 1000 : chars(it.text) / cps);
    const begin = (it, at) => { cur = { ...it, from: at, to: at + seconds(it), cut: false }; out.push(cur); };
    const run = t => {
      for (;;) {
        if (cur && cur.to <= t) {
          const end = cur.to;
          cur = null;
          if (queue.length) begin(queue.shift(), end);
          continue;
        }
        if (!cur && queue.length) { begin(queue.shift(), t); continue; }
        return;
      }
    };
    const say = (text, source, key, t) => {
      if (source !== "cue" && !text) return;
      queue.push({ text, source, key });
      run(t);
    };
    const cut = (list, t) => {
      queue = queue.filter(i => !list.includes(i.source));
      if (cur && list.includes(cur.source)) { cur.to = t; cur.cut = true; cur = null; run(t); }
    };
    const named = new Set();
    const byKey = new Map(room.lines.map(l => [keyOf(l), l]));
    for (const e of schedule(room, entries, sw)) {
      run(e.at);
      if (e.kind === "open") {
        const line = byKey.get(e.key), who = line.speaker || e.key;
        const cue = e.entry && sw.cue_sound !== "off";
        const name = !(sw.name_once_per_scene && named.has(who));
        named.add(who);
        if (cue && sw.cue_order === "before the name") say("", "cue", e.key, e.at);
        if (name) say(readingText(line), "reading", e.key, e.at);
        if (cue && sw.cue_order === "after the name") say("", "cue", e.key, e.at);
      } else if (e.kind === "close") {
        const list = [];
        if (sw.window_close_stops_reading) list.push("reading");
        if (sw.window_close_stops_descriptions) list.push("description", "summary");
        if (list.length) cut(list, e.at);
      } else if (e.kind === "summary") {
        if (sw.summary_mode === "interrupt") cut(ALL, e.at);
        say(entries.summary.brief, "summary", "summary", e.at);
      } else if (e.kind === "gap") {
        say(entryOf(entries, e.key).brief, "gap", e.key, e.at);
      }
    }
    run(Infinity);
    return warn(out, voiceSpans(room));
  }

  function rateOf(samples) {
    const c = samples.reduce((a, s) => a + s.chars, 0), t = samples.reduce((a, s) => a + s.seconds, 0);
    return t > 0 ? c / t : null;
  }

  function settingsText(model, sw, extra) {
    const parts = Object.entries(model)
      .filter(([, e]) => !e.decided)
      .map(([k, e]) => `${k} = ${sw[k]}${sw[k] === e.value ? "" : ` (default ${e.value})`}`);
    return `Listening room settings (player model, ADR 0054). Switches: ${parts.join("; ")}. ` +
      `Pacing: ${extra.pacing === "wait" ? "wait at boxes" : "as recorded"}. ` +
      `Speech: ${extra.voice || "no voice"} at rate ${Number(extra.rate).toFixed(1)}; ${extra.measured}.`;
  }

  root.ListenPlan = {
    ALL, keyOf, chars, byTime, emptyEntries, entriesOf, entryOf, readingText, unplacedText, schedule, openLine,
    inEffect, gapAt, fTexts, voiceSpans, warn, simulate, rateOf, settingsText,
  };
})(globalThis);
```

- [ ] **Step 4: Write the runtime**

Create `review/src/fleet_review/static/listen.js`:

```js
// The listening room (ADR 0054): the scene's clip plays and the mod's speech is spoken through the browser's speech
// API when the mod would speak. Rules: the payload's `model` (player-model.json); what is said when: listen-plan.js.
// One queue, one utterance at a time, so the mod's cut rules can stop one source and keep another.
// Every string goes in with textContent.
"use strict";

const LISTEN_SWITCHES = "fleet-listen-switches"; // localStorage: the maintainer's last switch values

async function listenRoom() {
  const sec = document.getElementById("listen");
  if (!sec) return;
  const P = window.ListenPlan;
  const $ = id => document.getElementById(id);
  const video = $("video");
  let data;
  try {
    const r = await fetch(`/api/scene/${encodeURIComponent(sec.dataset.scene)}/listen`);
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
    data = await r.json();
  } catch (e) {
    toast(`could not load the room: ${e.message}`, true);
    return;
  }
  const model = data.model;
  const clip = () => video.currentTime;
  const byKey = new Map(data.lines.map(l => [P.keyOf(l), l]));
  const listeners = { tick: [], change: [], pass: [] };
  const emit = (name, ...args) => listeners[name].forEach(f => f(...args));
  const synth = window.speechSynthesis || null;
  const firstOpen = data.lines.length ? Math.min(...data.lines.map(l => l.t)) - data.start : Infinity;
  let events = [], last = 0, resync = true, waiting = null, heldForGap = null, passDone = false;
  let queue = [], cur = null, audio = null, voices = [], voice = null, rate = 1;
  const named = new Set(), measured = [], samples = [], padDown = new Map();

  // switches: the model's defaults, then the maintainer's last values for undecided entries
  const sw = Object.fromEntries(Object.entries(model).map(([k, e]) => [k, e.value]));
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(LISTEN_SWITCHES) || "{}"); } catch { saved = {}; }
  for (const [k, v] of Object.entries(saved)) {
    const e = model[k];
    if (e && !e.decided && typeof v === typeof e.value && (!e.choices || e.choices.includes(v))) sw[k] = v;
  }
  const cueFile = data.cues[0] || null;

  // the texts spoken: the hand draft by default, else pass 2's (with the maintainer's corrections)
  const sources = {};
  if (data.draft) sources.draft = P.entriesOf(data.draft, null);
  if (data.machine) sources.machine = P.entriesOf(data.machine, data.corrected);
  let speaking = sources.draft ? "draft" : sources.machine ? "machine" : null;
  let entries = speaking ? sources[speaking] : P.emptyEntries();
  const rebuild = () => { events = P.schedule(data, entries, sw); emit("change"); };

  for (const n of [...data.notes, data.draft_error, data.machine_error].filter(Boolean)) {
    const p = document.createElement("p");
    p.className = "note stale";
    p.textContent = n;
    $("notes").appendChild(p);
  }

  // the log of what was said; the live region repeats it for a screen reader
  const logEl = $("speech-log");
  function logItem(it, state) {
    if (!it.li) {
      it.li = document.createElement("li");
      logEl.appendChild(it.li);
      while (logEl.children.length > 200) logEl.firstChild.remove();
      logEl.scrollTop = logEl.scrollHeight;
    }
    Object.assign(it.li.dataset, { source: it.source, key: it.key || "", at: it.from.toFixed(2), state });
    const tail = state === "cut" ? " (cut)" : state === "unspoken" ? " (not spoken: no voice)" : "";
    it.li.textContent = `${it.from.toFixed(2)} s · ${it.source} · ${it.source === "cue" ? "(cue)" : it.text}${tail}`;
  }
  function note(text) {
    logItem({ source: "note", key: "", from: clip(), text }, "note");
    $("said").textContent = text;
  }

  function playCue() {
    const ms = Math.max(20, Number(sw.cue_tone_ms) || 120);
    if (sw.cue_sound === "cue folder" && cueFile) {
      const a = new Audio(`/media/cue/${encodeURIComponent(cueFile)}`);
      return new Promise(r => { a.onended = r; a.onerror = r; setTimeout(r, 3000); a.play().catch(r); });
    }
    try {
      audio ||= new AudioContext();
      const o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = Number(sw.cue_tone_hz) || 660;
      g.gain.value = 0.15;
      o.connect(g).connect(audio.destination);
      o.start();
      o.stop(audio.currentTime + ms / 1000);
    } catch { /* no audio output: the cue still takes its time */ }
    return new Promise(r => setTimeout(r, ms));
  }
  function startNext() {
    if (cur || !queue.length) return;
    const it = (cur = queue.shift());
    it.from = clip();
    measured.push(it);
    if (it.source === "cue") { logItem(it, "said"); playCue().then(() => finish(it)); return; }
    $("said").textContent = it.text;
    if (!synth || !voices.length) { logItem(it, "unspoken"); setTimeout(() => finish(it), 0); return; }
    logItem(it, "said");
    const u = new SpeechSynthesisUtterance(it.text);
    if (voice) u.voice = voice;
    u.rate = rate;
    const t0 = performance.now();
    u.onend = () => {
      if (cur !== it) return;
      samples.push({ chars: P.chars(it.text), seconds: (performance.now() - t0) / 1000 });
      finish(it);
    };
    u.onerror = () => finish(it);
    synth.speak(u);
  }
  function finish(it) {
    if (cur !== it) return;
    it.to = clip();
    cur = null;
    if (heldForGap && it.source === "gap" && it.key === heldForGap) { heldForGap = null; video.play(); }
    startNext();
  }
  function say(text, source, key = "") {
    if (source !== "cue" && !text) return;
    queue.push({ text, source, key });
    startNext();
  }
  function cut(list) {
    queue = queue.filter(i => !list.includes(i.source));
    if (!cur || !list.includes(cur.source)) return;
    const it = cur;
    it.to = clip();
    it.cut = true;
    cur = null;
    logItem(it, "cut");
    if (heldForGap && it.source === "gap") { heldForGap = null; video.play(); }
    if (synth && it.source !== "cue") synth.cancel();
    setTimeout(startNext, 0);
  }

  // voices: the system's, an English one first; none installed is said on the page, and nothing is spoken
  function loadVoices() {
    voices = synth ? synth.getVoices() : [];
    const sel = $("voice");
    sel.replaceChildren(...voices.map(v => {
      const o = document.createElement("option");
      o.value = v.voiceURI;
      o.textContent = `${v.name} (${v.lang})`;
      return o;
    }));
    voice = voices.find(v => v.voiceURI === voice?.voiceURI) || voices.find(v => v.default && v.lang.startsWith("en"))
      || voices.find(v => v.lang.startsWith("en")) || voices[0] || null;
    if (voice) sel.value = voice.voiceURI;
    sel.disabled = !voices.length;
    $("no-voices").hidden = voices.length > 0;
  }
  synth?.addEventListener?.("voiceschanged", loadVoices);
  loadVoices();
  if (!voices.length) setTimeout(loadVoices, 1500); // some engines list their voices only after a moment
  $("voice").addEventListener("change", e => { voice = voices.find(v => v.voiceURI === e.target.value) || voice; });
  $("rate").addEventListener("input", () => { rate = Number($("rate").value); $("rate-value").textContent = rate.toFixed(1); });

  const pacing = () => ($("pace-wait").checked && data.kind === "evt" ? "wait" : "recorded");
  if (data.kind !== "evt") {
    $("pace-wait").disabled = true;
    $("pacing-note").hidden = false;
    $("pacing-note").textContent = "Movies have no text boxes: they play as recorded.";
  }

  function fire(e) {
    if (e.kind === "open") {
      const line = byKey.get(e.key), who = line.speaker || e.key;
      const cue = e.entry && sw.cue_sound !== "off";
      const name = !(sw.name_once_per_scene && named.has(who));
      named.add(who);
      if (cue && sw.cue_order === "before the name") say("", "cue", e.key);
      if (name) say(P.readingText(line), "reading", e.key);
      if (cue && sw.cue_order === "after the name") say("", "cue", e.key);
    } else if (e.kind === "close") {
      const list = [];
      if (sw.window_close_stops_reading) list.push("reading");
      if (sw.window_close_stops_descriptions) list.push("description", "summary");
      if (list.length) cut(list);
    } else if (e.kind === "voice-end") {
      if (pacing() === "wait") {
        video.pause();
        waiting = e.key;
        $("box").textContent = "waiting at the box: A or Enter for the next";
      }
    } else if (e.kind === "summary") {
      if (sw.summary_mode === "interrupt") cut(P.ALL);
      say(entries.summary.brief, "summary", "summary");
    } else if (e.kind === "gap") {
      say(P.entryOf(entries, e.key)?.brief, "gap", e.key);
    } else if (e.kind === "gap-end") {
      if (sw.movie_pause_for_overflow && cur && cur.source === "gap" && cur.key === e.key) {
        heldForGap = e.key;
        video.pause();
      }
    }
  }

  // A (Enter): stop everything the mod is saying; in an in-engine scene, on to the next box
  function nextBox() {
    cut(P.ALL);
    if (data.kind !== "evt") return;
    const from = waiting ? byKey.get(waiting) : P.openLine(data, clip());
    const after = from ? from.t : data.start + clip();
    const next = P.byTime(data.lines).find(l => l.t > after);
    waiting = null;
    if (next) video.currentTime = Math.max(0, next.t - data.start - model.next_line_lead_s.value);
    video.play();
  }

  // F (R3): the description in effect at the open box; a second press repeats it
  function detail() {
    if (data.kind === "movie") {
      if (!sw.movie_f_reads_gap) { note("F: nothing during a movie (switch off)"); return; }
      const g = P.gapAt(entries, clip());
      if (!g) { note("F: no gap text yet"); return; }
      cut(["description"]);
      say(g.brief, "description", P.keyOf(g));
      return;
    }
    const d = P.inEffect(data, entries, clip());
    if (!d) { note("F: no description in effect at this box"); return; }
    cut(["description"]);
    for (const text of P.fTexts(d, sw)) say(text, "description", d.key);
  }

  const typing = t => t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement
    || (t instanceof HTMLInputElement && !["range", "checkbox", "radio"].includes(t.type));
  const pressable = t => t instanceof HTMLButtonElement || t instanceof HTMLAnchorElement
    || (t instanceof HTMLInputElement && (t.type === "checkbox" || t.type === "radio"));
  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.repeat || typing(e.target)) return;
    const k = e.key.toLowerCase();
    if (k === "f") { e.preventDefault(); detail(); }
    else if (k === "a" || (k === "enter" && !pressable(e.target))) { e.preventDefault(); nextBox(); }
    else if (k === " " && !pressable(e.target)) {
      e.preventDefault();
      if (video.paused) { waiting = null; video.play(); } else video.pause();
    }
  }, true);

  function pollPad() {
    const pads = navigator.getGamepads ? [...navigator.getGamepads()] : [];
    for (const p of pads) {
      if (!p) continue;
      for (const [i, act] of [[0, nextBox], [11, detail]]) { // the standard mapping: 0 is A, 11 is R3
        const id = `${p.index}:${i}`, down = !!p.buttons[i]?.pressed;
        if (down && !padDown.get(id)) act();
        padDown.set(id, down);
      }
    }
  }

  video.addEventListener("seeking", () => { resync = true; });
  video.addEventListener("ended", () => { passDone = true; emit("pass"); });
  function tick() {
    const now = clip();
    if (resync) {
      resync = false;
      last = now - 0.001; // an event exactly at the new time still fires
      if (now < firstOpen) named.clear();
      if (now < 0.2) { measured.length = 0; passDone = false; }
    } else if (!video.paused && now > last) {
      for (const e of events) if (e.at > last && e.at <= now) fire(e);
      last = now;
    }
    $("clock").textContent = `${now.toFixed(2)} s`;
    if (!waiting) {
      const open = P.openLine(data, now);
      $("box").textContent = open ? `box open: line ${open.order}${open.speaker ? `, ${open.speaker}` : ""}` : "no box open";
    }
    pollPad();
    emit("tick", now);
    requestAnimationFrame(tick);
  }

  // the switches: every undecided value of the player model, with its source
  for (const [k, e] of Object.entries(model)) {
    if (e.decided) continue;
    const label = document.createElement("label");
    let input;
    if (typeof e.value === "boolean") {
      input = document.createElement("input");
      input.type = "checkbox";
      input.checked = sw[k];
      label.className = "check";
      label.append(input, ` ${e.label}`);
    } else if (e.choices) {
      input = document.createElement("select");
      for (const c of e.choices) {
        const o = document.createElement("option");
        o.value = c;
        o.textContent = c;
        if (k === "cue_sound" && c === "cue folder" && !data.cues.length) {
          o.disabled = true;
          o.textContent = "cue folder (start fleet-review with --cues)";
        }
        input.appendChild(o);
      }
      input.value = sw[k];
      label.append(`${e.label} `, input);
    } else {
      input = document.createElement("input");
      input.type = "number";
      input.step = "any";
      input.value = sw[k];
      label.append(`${e.label} `, input);
    }
    input.id = `sw-${k}`;
    const src = document.createElement("small");
    src.className = "source";
    src.textContent = e.source;
    label.appendChild(src);
    input.addEventListener("change", () => {
      const v = input.type === "checkbox" ? input.checked : input.type === "number" ? Number(input.value) : input.value;
      if (input.type === "number" && !Number.isFinite(v)) return;
      sw[k] = v;
      const keep = {};
      for (const [n, x] of Object.entries(sw)) if (!model[n].decided && x !== model[n].value) keep[n] = x;
      localStorage.setItem(LISTEN_SWITCHES, JSON.stringify(keep));
      rebuild();
    });
    $("switches").appendChild(label);
  }

  // unplaced lines: no time, so not on the timeline; a click speaks them as the mod would read them
  $("unplaced-title").textContent = `${data.unplaced.length} ${data.unplaced.length === 1 ? "line" : "lines"} unplaced`;
  for (const u of data.unplaced) {
    const li = document.createElement("li"), b = document.createElement("button"), span = document.createElement("span");
    const text = P.unplacedText(u, data.table);
    b.textContent = "Speak";
    b.addEventListener("click", () => say(text, "reading", P.keyOf(u)));
    span.textContent = ` line ${u.order}: ${text}`;
    li.append(b, span);
    $("unplaced").appendChild(li);
  }

  window.ListenRoom = {
    data, sw, pacing, clip, say, cut, nextBox, detail, sources,
    entries: () => entries,
    speaking: () => speaking,
    setSource(which, e) { sources[which] = e; if (speaking === which) { entries = e; rebuild(); } },
    speakFrom(which) { if (sources[which]) { speaking = which; entries = sources[which]; rebuild(); } },
    openLine: () => P.openLine(data, clip()),
    spans: () => measured.filter(i => i.to !== undefined).map(({ li, ...s }) => s),
    passDone: () => passDone,
    samples: () => samples.slice(),
    cps: () => P.rateOf(samples) ?? data.cps,
    voiceName: () => (voice ? voice.name : ""),
    rate: () => rate,
    hasVoices: () => voices.length > 0,
    on(name, f) { listeners[name].push(f); },
  };
  rebuild();
  sec.dataset.ready = "1";
  document.dispatchEvent(new Event("listen-ready"));
  requestAnimationFrame(tick);
}

listenRoom();
```

In `review/src/fleet_review/pages.py`: `assets()`'s list adds `"listen-plan.js", "listen.js"`, and
`LISTEN_SCRIPTS = ("pass2join.js", "listen-plan.js", "listen.js")`.

- [ ] **Step 5: Run the unit tests**

Run: `node review/tools/js-check.mjs` then `uv run --project review pytest review/tests/test_js.py review/tests/test_pages.py -q`
Expected: node prints `# fail 0`; pytest PASS.

- [ ] **Step 6: Add the keys and the behaviour checks**

In `review/tools/cdp.mjs`, extend `KEYS`:

```js
const KEYS = { ",": [188, "Comma", ","], ".": [190, "Period", "."], ArrowLeft: [37, "ArrowLeft"],
               ArrowRight: [39, "ArrowRight"], Enter: [13, "Enter", "\r"],
               f: [70, "KeyF", "f"], a: [65, "KeyA", "a"], " ": [32, "Space", " "] };
```

In `review/tools/listen-check.mjs`, change `READY` to
`` const READY = `${V}.readyState >= 1 && document.getElementById('listen').dataset.ready === '1'`; ``
and replace the line `// -- Task 6: the room's behaviour --` with:

```js
  // -- Task 6: the room's behaviour --
  await open("d1-s002");
  const room = await b.js("ListenRoom.data");
  const draft = room.draft, brief3 = draft.lines.find(e => e.order === 3).brief;
  check("unplaced lines are counted and listed", await b.js("document.getElementById('unplaced-title').textContent")
        === "1 line unplaced", await b.js("document.getElementById('unplaced').textContent"));

  // as recorded: the name as each box opens, the cue before it, the summary after line 1's voice
  await b.js("document.getElementById('pace-recorded').click()");
  await playFrom(0);
  await b.until(clipIs(6.3), 15000);
  let s = await said();
  const ilse = s.find(x => x.text === "Ilse");
  check("[as recorded] the name is said as line 3's box opens (2.0 s)", ilse && Math.abs(ilse.at - 2.0) < 0.3,
        JSON.stringify(ilse));
  const summ = s.find(x => x.text === draft.summary.brief);
  check("[as recorded] the summary follows line 1's voice (5.5 s)", summ && Math.abs(summ.at - 5.5) < 0.3,
        JSON.stringify(summ));
  const cue = (await log()).find(l => l.source === "cue");
  check("[as recorded] a cue plays before the name on a box with a new description",
        cue && +cue.at <= ilse.at + 0.05, JSON.stringify(cue));

  // wait at boxes: the video waits at the voice's end; A cuts the summary and the next box replaces it
  await b.js("document.getElementById('pace-wait').click()");
  await playFrom(0);
  const waited = await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
  const tWait = await b.js(`${V}.currentTime`);
  check("[wait at boxes] the video waits at line 1's voice end", waited && Math.abs(tWait - 5.5) < 0.2, tWait);
  check("[wait at boxes] the summary is being said while it waits",
        (await said()).some(x => x.text === draft.summary.brief && x.end === undefined), JSON.stringify(await said()));
  await press(b, "a");
  const tJump = await b.js(`${V}.currentTime`);
  check("[A] A jumps to the next line's start minus 0.3 s", tJump >= 8.65 && tJump < 9.0, tJump);
  await b.until(clipIs(9.4), 5000);
  s = await said();
  check("[A] A cuts the summary", s.find(x => x.text === draft.summary.brief)?.cut === true, JSON.stringify(s));
  const bram = s.find(x => x.text === "Bram");
  check("[A] the next box's speech replaces it: Bram at line 4's start (9.0 s)",
        bram && Math.abs(bram.at - 9.0) < 0.3, JSON.stringify(bram));
  await b.js("document.getElementById('pace-recorded').click()");

  // F: the description in effect; a second press repeats it; nothing in effect before the first box
  await pauseAt(3.0);
  await press(b, "f");
  await b.until("window.__said.length === 1 && window.__said[0].end !== undefined", 5000);
  await press(b, "f");
  await b.until("window.__said.length === 2", 3000);
  s = await said();
  check("[F] the first press reads the brief in effect; the second repeats it",
        s.map(x => x.text).join("|") === `${brief3}|${brief3}`, s.map(x => x.text).join("|"));
  await pauseAt(0.5);
  await press(b, "f");
  await sleep(300);
  const lastNote = (await log()).at(-1);
  check("[F] with no description in effect nothing is said and the log says why",
        (await said()).length === 0 && lastNote.source === "note"
        && lastNote.text.includes("F: no description in effect at this box"), JSON.stringify(lastNote));

  // A replaces a description in progress
  await pauseAt(3.0);
  await press(b, "f");
  await press(b, "a");
  await b.until(clipIs(9.4), 5000);
  s = await said();
  check("[A] A cuts a description and the next box speaks", s[0]?.text === brief3 && s[0].cut
        && s.some(x => x.text === "Bram" && Math.abs(x.at - 9.0) < 0.3), JSON.stringify(s));

  // the window-close rule: a slow reading of "Ilse" (8 s) is cut when line 4 starts; with the switch off it runs on
  await b.js("window.__stubCps = 0.5");
  await playFrom(1.5);
  await b.until(clipIs(9.4), 15000);
  let rec = (await said()).find(x => x.text === "Ilse");
  check("[window close] the closing box cuts its line reading at the next line's start (estimate)",
        rec?.cut && Math.abs(rec.end - 9.0) < 0.3, JSON.stringify(rec));
  await setSwitch("window_close_stops_reading", false);
  await playFrom(1.5);
  await b.until(clipIs(9.4), 15000);
  rec = (await said()).find(x => x.text === "Ilse");
  check("[window close off] the reading runs on past the close", rec && !rec.cut, JSON.stringify(rec));
  await setSwitch("window_close_stops_reading", true);
  await pauseAt(8.5);
  await press(b, "f");
  await b.js(`${V}.play().then(() => 0)`);
  await b.until(clipIs(9.4), 5000);
  rec = (await said())[0];
  check("[window close] a description is not cut when its box closes", rec?.text === brief3 && !rec.cut,
        JSON.stringify(rec));
  await b.js("window.__stubCps = 15");

  // a gamepad: R3 reads, A moves on
  await pauseAt(3.0);
  await b.js("window.__pad = { index: 0, buttons: Array.from({ length: 17 }, (_, i) => ({ pressed: i === 11 })) }; 0");
  await sleep(200);
  await b.js("window.__pad.buttons[11].pressed = false; 0");
  check("[pad] R3 reads the description", await b.until(`window.__said.some(x => x.text === ${JSON.stringify(brief3)})`, 3000), "");
  await b.js("window.__pad.buttons[0].pressed = true; 0");
  await sleep(200);
  await b.js("window.__pad.buttons[0].pressed = false; 0");
  check("[pad] A moves to the next box", await b.until(`${V}.currentTime > 8.6`, 3000), await b.js(`${V}.currentTime`));
  await b.js(`window.__pad = null; ${V}.pause(); 0`);

  // the movie's switches
  await open("d1-s001");
  const movie = await b.js("ListenRoom.data.draft");
  const gap1 = movie.lines.find(e => e.order === 1);
  check("[movie] wait at boxes is off for a movie", await b.js("document.getElementById('pace-wait').disabled"), "");
  await playFrom(0);
  await b.until(clipIs(6.6), 15000);
  s = await said();
  check("[movie] the summary plays at the movie's start", s[0]?.text === movie.summary.brief && s[0].at < 0.3,
        JSON.stringify(s[0]));
  check("[movie] gap text plays at its at (6.2 s)", s.some(x => x.text === gap1.brief && Math.abs(x.at - gap1.at) < 0.3),
        JSON.stringify(s));
  await setSwitch("movie_pause_for_overflow", true);
  await playFrom(5.8);
  check("[movie, pause for overflow] the movie holds at the gap's end while the brief runs over",
        await b.until(`${V}.paused && ${V}.currentTime > 7.3`, 8000), await b.js(`${V}.currentTime`));
  check("[movie, pause for overflow] it plays on when the brief ends", await b.until(`!${V}.paused`, 10000), "");
  await setSwitch("movie_pause_for_overflow", false);
  await setSwitch("movie_gap_text_auto", false);
  await playFrom(5.8);
  await b.until(clipIs(7.0), 5000);
  check("[movie, gap text off] nothing is said at at", !(await said()).some(x => x.text === gap1.brief),
        JSON.stringify(await said()));
  await setSwitch("movie_gap_text_auto", true);
  await pauseAt(7.0);
  await press(b, "f");
  await sleep(300);
  check("[movie] F does nothing with its switch off", (await said()).length === 0
        && (await log()).at(-1).text.includes("nothing during a movie"), JSON.stringify((await log()).at(-1)));
  await setSwitch("movie_f_reads_gap", true);
  await press(b, "f");
  check("[movie, F reads the gap] F reads the current gap text",
        await b.until(`window.__said[0]?.text === ${JSON.stringify(gap1.brief)}`, 3000), "");
  await setSwitch("movie_f_reads_gap", false);

  // no voices installed: the page says so; the schedule still runs and is logged as not spoken
  await b.js("sessionStorage.setItem('noVoices', '1')");
  await open("d1-s002");
  await sleep(1700);
  check("[no voices] the page says no voice is installed", await b.js("!document.getElementById('no-voices').hidden"), "");
  await playFrom(1.5);
  await b.until(clipIs(2.6), 8000);
  check("[no voices] what the mod would say is logged as not spoken",
        (await log()).some(l => l.source === "reading" && l.state === "unspoken") && (await said()).length === 0,
        JSON.stringify(await log()));
  await b.js(`${V}.pause(); sessionStorage.removeItem('noVoices'); 0`);
```

- [ ] **Step 7: Run the browser check**

Run: `node review/tools/listen-check.mjs`
Expected: `ALL PASS (n)` with n = 10 + 27 = 37. If a timing check fails by a hair on a slow machine, widen nothing
first: rerun once; a second failure is real (timings are ±0.3 s on 60 fps video).

- [ ] **Step 8: Commit, then prove two checks can fail**

```bash
git add review/src/fleet_review/static/listen-plan.js review/src/fleet_review/static/listen.js review/src/fleet_review/pages.py review/tools/js-check.mjs review/tools/cdp.mjs review/tools/listen-check.mjs review/tests/test_pages.py
git commit -F - <<'EOF'
feat(review): the listening room speaks: schedule, cut rules, pacing, keys (ADR 0054)

listen-plan.js says what the mod would say and when (pure, Node-tested);
listen.js runs it against the clip through one speech queue with the
mod's cut rules, both pacing modes, F/A/Space and a gamepad, the
undecided values as switches, a spoken log and the unplaced lines.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

Mutants (each must print `CAUGHT`):
- `uv run --no-project scripts/mutate.py review/src/fleet_review/static/listen-plan.js "const RANK = { close: 0," "const RANK = { close: 9," --pkg review`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/static/listen-plan.js 's.overVoice = s.source !== "reading" && s.source !== "cue" &&' 's.overVoice = false &&' --pkg review`

`listen.js` is judged by the browser check, which `mutate.py` cannot run. By hand: in `listen.js` change
`if (sw.window_close_stops_reading) list.push("reading");` (the copy inside `fire`) to `if (false) list.push("reading");`,
run `node review/tools/listen-check.mjs`, confirm `FAIL [window close] the closing box cuts its line reading ...`,
then `git checkout -- review/src/fleet_review/static/listen.js`. Repeat with `if (pacing() === "wait")` → `if (false)`
(expect the `[wait at boxes]` checks to fail), and restore.

---

### Task 7: The overlap strip, the entries panel, the T slider, the speech rate and the captures

**Files:**
- Create: `review/src/fleet_review/static/listen-strip.js`
- Create: `review/src/fleet_review/static/listen-panel.js`
- Modify: `review/src/fleet_review/pages.py` (`assets()`, `LISTEN_SCRIPTS`)
- Modify: `review/tools/listen-check.mjs` (the Task 7 checks), `review/tools/capture.mjs` (listen captures)
- Test: `review/tests/test_pages.py` (the scripts test from Task 6 now lists five files)

**Interfaces:**
- Consumes: `window.ListenRoom` and `listen-ready` (Task 6); `ListenPlan` (Task 6); `Pass2Join.join/overflows/keyOf/chars`
  (Task 2); the routes and messages of Task 3 (cap error `line <key> brief is N characters; the cap is C`); `post`
  and `toast` from `review.js`; Task 4's ids and classes.
- Produces: the strip's SVG (`svg.overlap-svg` with `rect.voice`, `rect.speech` (`.warn`), `rect.gap`
  (`data-key`, `data-overrun="1"` when the brief overruns), `rect.overrun` (`data-key`), `line.head`), `#strip-mode`
  text (`estimated at N characters a second` or `measured on the last play`); the panel's elements: `.entry-grid`
  (`.cols-2` with both sources), rows `.entry-row[data-key]` (`summary` or `event:order`), textareas
  `[data-col=draft|machine][data-key][data-field=brief|full]`, radios `#speak-draft`, `#speak-machine`, buttons
  `#draft-create`, `#draft-save`, `#pass2-save`, `.use-draft[data-key]`, `.play[data-key]`, `.speak[data-col][data-key]`,
  a row's `.moves` text `shot N moves to line K at T = 1.50 s` (or `to the summary`), `#t-new` text
  `At T = 1.50 s, would get an entry: line 5` / `would lose its entry: line 4`.
  Toasts, verbatim: `Draft saved`, `Draft started`, `Pass 2 edit recorded in the corrections log`,
  `T saved: 1.50 s; pass 2 reads it on its next run`, `Speech rate saved: N characters a second`, `Settings copied`.

- [ ] **Step 1: Write the failing test**

In `review/tests/test_pages.py`, change the first assertion of `test_listen_scripts_set_text_safely_and_are_served` to:

```python
assert pages.LISTEN_SCRIPTS == (
    "pass2join.js",
    "listen-plan.js",
    "listen.js",
    "listen-strip.js",
    "listen-panel.js",
)
```

Run: `uv run --project review pytest review/tests/test_pages.py -q`
Expected: FAIL on that assertion.

- [ ] **Step 2: Write the strip**

Create `review/src/fleet_review/static/listen-strip.js`:

```js
// The overlap strip (ADR 0054): voice spans from lines.json, the mod's speech spans (estimated from the speech rate
// before a first play, measured after it), cut or over-a-voice speech in the warning colour, and for movies the gaps,
// with a brief that overruns its gap marked. Drawn as SVG in clip seconds; every string goes in with textContent.
"use strict";

function listenStrip(room) {
  const P = window.ListenPlan, J = window.Pass2Join, data = room.data;
  const NS = "http://www.w3.org/2000/svg";
  const host = document.getElementById("strip"), mode = document.getElementById("strip-mode");
  const dur = Math.max(0.001, data.end - data.start), X = 100; // 100 view units a second
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "overlap-svg");
  svg.setAttribute("viewBox", `0 0 ${dur * X} 40`);
  svg.setAttribute("preserveAspectRatio", "none");
  const layer = document.createElementNS(NS, "g"), head = document.createElementNS(NS, "line");
  head.setAttribute("class", "head");
  head.setAttribute("y1", "0");
  head.setAttribute("y2", "40");
  svg.append(layer, head);
  host.replaceChildren(svg);

  function rect(cls, from, to, y, h, title, attrs = {}) {
    const r = document.createElementNS(NS, "rect");
    r.setAttribute("class", cls);
    r.setAttribute("x", (Math.max(0, from) * X).toFixed(1));
    r.setAttribute("width", (Math.max(0.02, Math.min(dur, to) - Math.max(0, from)) * X).toFixed(1));
    r.setAttribute("y", y);
    r.setAttribute("height", h);
    for (const [k, v] of Object.entries(attrs)) r.setAttribute(k, v);
    const t = document.createElementNS(NS, "title");
    t.textContent = title;
    r.appendChild(t);
    layer.appendChild(r);
  }

  function draw() {
    layer.replaceChildren();
    const entries = room.entries(), cps = room.cps();
    for (const v of P.voiceSpans(data)) rect("voice", v.from, v.to, 2, 10, `voice, line ${v.key}`);
    const measured = room.passDone() && room.spans().length > 0;
    const spans = measured ? P.warn(room.spans(), P.voiceSpans(data)) : P.simulate(data, entries, room.sw, cps);
    for (const s of spans) {
      const why = s.cut ? ", cut off" : s.overVoice ? ", over a voice" : "";
      rect(s.warn ? "speech warn" : "speech", s.from, s.to, 15, 10, `${s.source}${why}: ${s.text || "cue"}`);
    }
    if (data.kind === "movie") {
      const margin = data.config.gap_margin;
      for (const e of entries.lines) {
        if (e.at === undefined) continue;
        const key = P.keyOf(e), over = !!e.brief && J.overflows(e.brief, e.gap, cps, margin);
        rect("gap", e.at, e.at + e.gap, 28, 10, `gap after line ${key}: ${e.gap.toFixed(2)} s`,
             over ? { "data-key": key, "data-overrun": "1" } : { "data-key": key });
        if (over) rect("overrun", e.at + Math.max(0, e.gap - margin), e.at + J.chars(e.brief) / cps, 28, 10,
                       `the brief needs ${(J.chars(e.brief) / cps).toFixed(1)} s`, { "data-key": key });
      }
    }
    mode.textContent = measured ? "measured on the last play" : `estimated at ${cps.toFixed(1)} characters a second`;
  }
  room.on("change", draw);
  room.on("pass", draw);
  room.on("tick", t => {
    const x = (Math.min(dur, Math.max(0, t)) * X).toFixed(1);
    head.setAttribute("x1", x);
    head.setAttribute("x2", x);
  });
  draw();
}

if (window.ListenRoom) listenStrip(window.ListenRoom);
else document.addEventListener("listen-ready", () => listenStrip(window.ListenRoom), { once: true });
```

- [ ] **Step 3: Write the panel**

Create `review/src/fleet_review/static/listen-panel.js`:

```js
// The entries panel (ADR 0054): the summary and each line entry, brief and full, editable, with the caps counted as
// you type; the hand draft and pass 2's output side by side; the T slider's preview of pass 2's join; the speech rate;
// copy settings. Saves: the draft file (POST .../draft) or the corrections log (POST .../pass2). Every string goes in
// with textContent.
"use strict";

function listenPanel(room) {
  const P = window.ListenPlan, J = window.Pass2Join, data = room.data;
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  };
  const capOf = (kind, which) => data.config[`${kind}_${which}_cap`]; // e.g. line_brief_cap
  const byKey = new Map(data.lines.map(l => [P.keyOf(l), l]));
  const LABEL = { draft: "Draft", machine: "Pass 2" };
  const docOf = col => (col === "draft" ? data.draft : data.machine);
  const cols = () => ["draft", "machine"].filter(c => docOf(c));

  // the texts in a column's fields, in the shape the routes and the plan take
  function textsOf(col) {
    const f = (key, field) => document.querySelector(
      `textarea[data-col="${col}"][data-key="${CSS.escape(key)}"][data-field="${field}"]`).value;
    return {
      summary: { brief: f("summary", "brief"), full: f("summary", "full") },
      lines: docOf(col).lines.map(e => ({ event: e.event, order: e.order,
        brief: f(P.keyOf(e), "brief"), full: f(P.keyOf(e), "full") })),
    };
  }
  const entriesFromForm = col => P.entriesOf(docOf(col), textsOf(col));

  function gapInfo(col, e) {
    const span = el("span", "gapinfo");
    const update = brief => {
      const need = J.chars(brief) / room.cps();
      span.textContent = `at ${e.at.toFixed(2)} s · gap ${e.gap.toFixed(2)} s · the brief needs ${need.toFixed(1)} s`;
      span.classList.toggle("over", !!brief && J.overflows(brief, e.gap, room.cps(), data.config.gap_margin));
    };
    return [span, update];
  }

  function field(col, key, which, value, cap, entry) {
    const wrap = el("label", "field");
    const tools = el("span", "field-tools");
    const name = el("span", "", which === "brief" ? "Brief" : "Full");
    const counter = el("span", "counter");
    const ta = document.createElement("textarea");
    ta.rows = which === "brief" ? 2 : 3;
    ta.value = value;
    Object.assign(ta.dataset, { col, key, field: which });
    const extra = entry && entry.at !== undefined && which === "brief" ? gapInfo(col, entry) : null;
    const count = () => {
      const n = J.chars(ta.value);
      counter.textContent = `${n} / ${cap}`;
      counter.classList.toggle("over", n > cap);
      extra?.[1](ta.value);
    };
    ta.addEventListener("input", () => { count(); room.setSource(col, entriesFromForm(col)); });
    count();
    tools.append(name, counter);
    wrap.append(tools, ta);
    if (extra) wrap.appendChild(extra[0]);
    return wrap;
  }

  function cell(col, key, texts, kind, entry) {
    const c = el("div", "entry-cell");
    c.append(field(col, key, "brief", texts.brief, capOf(kind, "brief"), entry),
             field(col, key, "full", texts.full, capOf(kind, "full"), entry));
    const speak = el("button", "speak", "Speak");
    Object.assign(speak.dataset, { col, key });
    speak.addEventListener("click", () => {
      const e = key === "summary" ? entriesFromForm(col).summary : P.entryOf(entriesFromForm(col), key);
      room.cut(P.ALL);
      for (const t of [e.brief, e.full]) room.say(t, "description", key);
    });
    c.appendChild(speak);
    if (col === "machine" && data.draft && (key === "summary" || P.entryOf(room.sources.draft, key))) {
      const use = el("button", "use-draft", "Use the draft's text");
      use.dataset.key = key;
      use.addEventListener("click", () => {
        for (const which of ["brief", "full"]) {
          const from = document.querySelector(
            `textarea[data-col="draft"][data-key="${CSS.escape(key)}"][data-field="${which}"]`);
          const to = c.querySelector(`textarea[data-field="${which}"]`);
          to.value = from.value;
          to.dispatchEvent(new Event("input"));
        }
      });
      c.appendChild(use);
    }
    return c;
  }

  function rowLabel(key) {
    const box = el("div", "entry-label");
    if (key === "summary") {
      box.appendChild(el("strong", "", "Summary"));
    } else {
      const l = byKey.get(key);
      const order = key.split(":").pop();
      box.appendChild(el("strong", "", `line ${order}`));
      if (l) {
        box.appendChild(el("div", "dim", `${(l.t - data.start).toFixed(2)} s${l.speaker ? ` · ${l.speaker}` : ""}`));
        const play = el("button", "play", "Play from here");
        play.dataset.key = key;
        play.addEventListener("click", () => {
          room.cut(P.ALL);
          const v = $("video");
          v.currentTime = Math.max(0, l.t - data.start - data.model.next_line_lead_s.value);
          v.play();
        });
        box.appendChild(play);
      }
    }
    box.appendChild(el("p", "moves"));
    return box;
  }

  function render() {
    const body = $("entries-body");
    const have = cols();
    if (!have.length) {
      const why = el("p", "dim", "No draft and no pass 2 output for this scene yet.");
      const make = el("button", "", "Start a draft");
      make.id = "draft-create";
      make.addEventListener("click", () =>
        post(`/api/scene/${encodeURIComponent(data.scene)}/draft`, { action: "create" })
          .then(r => {
            data.draft = r.draft;
            room.setSource("draft", P.entriesOf(r.draft, null));
            room.speakFrom("draft");
            toast("Draft started");
            render();
          })
          .catch(e => toast(e.message, true)));
      body.replaceChildren(why, make);
      return;
    }
    const grid = el("div", `entry-grid${have.length === 2 ? " cols-2" : ""}`);
    const head = el("div", "entry-row head");
    head.appendChild(el("span", "", "Entry"));
    for (const col of have) {
      const h = el("label", "col-head check");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "speak";
      radio.id = `speak-${col}`;
      radio.checked = room.speaking() === col;
      radio.addEventListener("change", () => room.speakFrom(col));
      h.append(radio, ` Speak the ${LABEL[col].toLowerCase()} · ${LABEL[col]}`);
      head.appendChild(h);
    }
    grid.appendChild(head);
    const keys = ["summary"];
    for (const col of have) for (const e of docOf(col).lines) if (!keys.includes(P.keyOf(e))) keys.push(P.keyOf(e));
    keys.sort((a, b) => (a === "summary" ? -1 : b === "summary" ? 1 : byKeyTime(a) - byKeyTime(b)));
    for (const key of keys) {
      const row = el("div", "entry-row");
      row.dataset.key = key;
      row.appendChild(rowLabel(key));
      for (const col of have) {
        const texts = room.sources[col];
        const e = key === "summary" ? texts.summary : P.entryOf(texts, key);
        row.appendChild(e ? cell(col, key, e, key === "summary" ? "summary" : "line", e) : el("div", "entry-cell dim", "no entry"));
      }
      grid.appendChild(row);
    }
    const actions = el("div", "actions");
    if (data.draft) actions.appendChild(saveButton("draft-save", "Save the draft", () =>
      post(`/api/scene/${encodeURIComponent(data.scene)}/draft`, { action: "save", ...textsOf("draft") })
        .then(r => { data.draft = r.draft; room.setSource("draft", P.entriesOf(r.draft, null)); toast("Draft saved"); })));
    if (data.machine) actions.appendChild(saveButton("pass2-save", "Save pass 2 edits", () => {
      const texts = textsOf("machine");
      return post(`/api/scene/${encodeURIComponent(data.scene)}/pass2`, { action: "save", ...texts })
        .then(() => { data.corrected = texts; toast("Pass 2 edit recorded in the corrections log"); });
    }));
    body.replaceChildren(grid, actions);
    preview();
  }
  const byKeyTime = key => byKey.get(key)?.t ?? Infinity;
  function saveButton(id, text, run) {
    const b = el("button", "", text);
    b.id = id;
    b.addEventListener("click", () => run().catch(e => toast(e.message, true)));
    return b;
  }

  // the open box's entry is highlighted
  let lastOpen = null;
  room.on("tick", () => {
    const open = room.openLine();
    const key = open ? P.keyOf(open) : null;
    if (key === lastOpen) return;
    lastOpen = key;
    document.querySelectorAll(".entry-row[data-key]").forEach(r => r.classList.toggle("open", r.dataset.key === key));
  });

  // T: pass 2's join again at the slider's value; entries keep their shots until pass 2 runs again
  const slider = $("t-slider");
  slider.value = data.config.snap_t;
  function preview() {
    const T = Number(slider.value);
    $("t-out").textContent = `${T.toFixed(2)} s`;
    document.querySelectorAll(".entry-row").forEach(r => r.classList.remove("moving"));
    document.querySelectorAll(".entry-row .moves").forEach(p => { p.textContent = ""; });
    const doc = data.draft || data.machine;
    if (data.kind !== "evt" || !data.shots || !data.lines.length || !doc) {
      slider.disabled = true;
      $("save-t").disabled = true;
      $("t-new").textContent = "The T preview needs an in-engine scene with shots, lines and a draft or pass 2 output.";
      return;
    }
    const now = new Map(), later = new Map();
    for (const e of doc.lines) for (const s of e.shots || []) now.set(s, P.keyOf(e));
    const j = J.join(data.kind, data.start, data.end, data.lines, data.shots, { ...data.config, snap_t: T });
    for (const g of j.lines) for (const s of g.shots) later.set(s, P.keyOf(g));
    const moves = new Map(); // row key -> texts
    for (const s of data.shots.map(x => x.shot)) {
      const a = now.get(s) || "summary", b = later.get(s) || "summary";
      if (a === b) continue;
      const to = b === "summary" ? "to the summary" : `to line ${b.split(":").pop()}`;
      if (!moves.has(a)) moves.set(a, []);
      moves.get(a).push(`shot ${s} moves ${to} at T = ${T.toFixed(2)} s`);
    }
    for (const [key, texts] of moves) {
      const row = document.querySelector(`.entry-row[data-key="${CSS.escape(key)}"]`);
      if (!row) continue;
      row.classList.add("moving");
      row.querySelector(".moves").textContent = texts.join("; ");
    }
    const had = new Set(doc.lines.map(P.keyOf)), will = new Set(j.lines.map(P.keyOf));
    const order = k => `line ${k.split(":").pop()}`;
    const gain = [...will].filter(k => !had.has(k)).map(order), lose = [...had].filter(k => !will.has(k)).map(order);
    const parts = [];
    if (gain.length) parts.push(`would get an entry: ${gain.join(", ")}`);
    if (lose.length) parts.push(`would lose its entry: ${lose.join(", ")}`);
    $("t-new").textContent = parts.length ? `At T = ${T.toFixed(2)} s, ${parts.join("; ")}` : "";
  }
  slider.addEventListener("input", preview);
  $("save-t").addEventListener("click", () =>
    post("/api/pass2-config", { snap_t: Number(slider.value) })
      .then(cfg => { data.config = cfg; toast(`T saved: ${cfg.snap_t.toFixed(2)} s; pass 2 reads it on its next run`); })
      .catch(e => toast(e.message, true)));

  // the speech rate: measured from what was spoken, saved for pass 2's gap check
  function rateText() {
    const n = room.samples().length, cps = P.rateOf(room.samples());
    const saved = data.rate ? `Saved: ${data.rate.chars_per_s} characters a second (${data.rate.voice}).` :
      `Not saved: pass 2 uses ${data.config.fallback_cps} characters a second.`;
    const now = cps ? `Measured: ${cps.toFixed(1)} characters a second over ${n} utterances.` :
      "Not measured yet: play the scene with a voice.";
    $("rate-out").textContent = `${now} ${saved}`;
    $("save-rate").disabled = !cps || !room.hasVoices();
  }
  room.on("pass", rateText);
  setInterval(rateText, 1000);
  rateText();
  $("save-rate").addEventListener("click", () => {
    const samples = room.samples().slice(-500).map(s => ({ chars: s.chars, seconds: Math.max(0.001, s.seconds) }));
    post("/api/speech-rate", { voice: room.voiceName(), rate_setting: room.rate(), samples })
      .then(r => { data.rate = r; rateText(); toast(`Speech rate saved: ${r.chars_per_s} characters a second`); })
      .catch(e => toast(e.message, true));
  });

  // copy settings: one paragraph for the Metaphor session
  $("copy-settings").addEventListener("click", () => {
    const cps = P.rateOf(room.samples());
    const text = P.settingsText(data.model, room.sw, {
      pacing: room.pacing(), voice: room.voiceName(), rate: room.rate(),
      measured: cps ? `measured ${cps.toFixed(1)} characters a second` : "not measured",
    });
    $("settings-text").textContent = text;
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error("no clipboard")))
      .then(() => toast("Settings copied"), () => toast("Copy failed: select the text below and copy it", true));
  });

  render();
}

if (window.ListenRoom) listenPanel(window.ListenRoom);
else document.addEventListener("listen-ready", () => listenPanel(window.ListenRoom), { once: true });
```

In `review/src/fleet_review/pages.py`: `assets()`'s list adds `"listen-strip.js", "listen-panel.js"`, and
`LISTEN_SCRIPTS = ("pass2join.js", "listen-plan.js", "listen.js", "listen-strip.js", "listen-panel.js")`.

- [ ] **Step 4: Run the unit tests**

Run: `uv run --project review pytest review/tests/test_pages.py review/tests/test_js.py -q`
Expected: PASS.

- [ ] **Step 5: Add the browser checks**

In `review/tools/listen-check.mjs`, add a helper next to the others:

```js
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const ta = (col, key, field) => `document.querySelector('textarea[data-col="${col}"][data-key="${key}"][data-field="${field}"]')`;
  const type = (col, key, field, text) => b.js(`(() => { const t = ${ta(col, key, field)}; t.value = ${JSON.stringify(text)};
    t.dispatchEvent(new Event('input')); return 0; })()`);
  const setT = t => b.js(`(() => { const s = document.getElementById('t-slider'); s.value = ${t};
    s.dispatchEvent(new Event('input')); return 0; })()`);
```

and replace the line `// -- Task 7: strip, entries, T slider --` with:

```js
  // -- Task 7: strip, entries, T slider --
  await open("d1-s002");
  check("[strip] a voice span per placed line", await b.js("document.querySelectorAll('#strip rect.voice').length") === 3,
        await b.js("document.querySelectorAll('#strip rect.voice').length"));
  check("[strip] speech is estimated before a first play",
        (await b.js("document.getElementById('strip-mode').textContent")).startsWith("estimated at"), "");
  check("[strip] the close times are labelled as estimates",
        (await b.js("document.getElementById('close-note').textContent")).startsWith("Box close times are estimates"), "");
  await pauseAt(0);
  await b.js(`${V}.playbackRate = 4; ${V}.play().then(() => 0)`);
  await b.until(`${V}.ended`, 30000);
  check("[strip] after a full play the spans are measured",
        await b.js("document.getElementById('strip-mode').textContent") === "measured on the last play", "");
  await b.js(`${V}.playbackRate = 1; 0`);

  // the speech rate and copy settings
  check("[rate] a play with a voice measures the rate", await b.until("!document.getElementById('save-rate').disabled", 3000),
        await b.js("document.getElementById('rate-out').textContent"));
  await click(b, "#save-rate");
  await b.until("document.getElementById('toast').textContent.startsWith('Speech rate saved')", 5000);
  check("[rate] the rate is saved", (await toastText()).endsWith("characters a second"), await toastText());
  await click(b, "#copy-settings");
  await sleep(200);
  const settings = await b.js("document.getElementById('settings-text').textContent");
  check("[copy settings] the summary lists the switches and the pacing",
        settings.includes("summary_mode = queue") && settings.includes("Pacing: as recorded."), settings);

  // the panel: side by side, the open row, cap refusal, a saved edit that is spoken, a pass 2 correction
  check("[panel] the draft and pass 2 side by side", await b.js(
    "document.querySelector('.entry-grid.cols-2') !== null && document.querySelectorAll('.entry-row[data-key]').length === 3"), "");
  check("[panel] the draft is spoken by default", await b.js("document.getElementById('speak-draft').checked"), "");
  await pauseAt(3.0);
  await sleep(200);
  check("[panel] the open box's entry is highlighted",
        await b.js("document.querySelector('.entry-row.open')?.dataset.key") === "demo_002:3",
        await b.js("document.querySelector('.entry-row.open')?.dataset.key"));
  await type("draft", "demo_002:3", "brief", "x".repeat(121));
  check("[panel] the counter marks a brief over its cap", await b.js(
    `${ta("draft", "demo_002:3", "brief")}.closest('.field').querySelector('.counter.over') !== null`), "");
  await click(b, "#draft-save");
  await b.until("document.getElementById('toast').classList.contains('error')", 5000);
  check("[panel] an edit over its cap is refused", (await toastText()).includes(
    "line demo_002:3 brief is 121 characters; the cap is 120"), await toastText());
  const edited = "The courier lifts a satchel from the cobbles.";
  await type("draft", "demo_002:3", "brief", edited);
  await press(b, "f");
  check("[panel] an edit is spoken before it is saved",
        await b.until(`window.__said.some(x => x.text === ${JSON.stringify(edited)})`, 3000), JSON.stringify(await said()));
  await click(b, "#draft-save");
  await b.until("document.getElementById('toast').textContent === 'Draft saved'", 5000);
  await open("d1-s002");
  check("[panel] the saved draft is read back", await b.js(`${ta("draft", "demo_002:3", "brief")}.value`) === edited,
        await b.js(`${ta("draft", "demo_002:3", "brief")}.value`));
  await click(b, '.use-draft[data-key="demo_002:3"]');
  check("[panel] 'Use the draft's text' copies it into pass 2's column",
        await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");
  await click(b, "#pass2-save");
  await b.until("document.getElementById('toast').textContent === 'Pass 2 edit recorded in the corrections log'", 5000);
  await open("d1-s002");
  check("[panel] a pass 2 edit is shown from the corrections log",
        await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");

  // T: line 4's shot (26.5 s) moves to line 5 when T reaches 1.5 s (line 5 at 28.0 s)
  await setT(1.5);
  check("[T] the slider moves an entry to another line", await b.js(
    "document.querySelector('.entry-row[data-key=\"demo_002:4\"]').classList.contains('moving')")
    && (await b.js("document.querySelector('.entry-row[data-key=\"demo_002:4\"] .moves').textContent"))
      === "shot 3 moves to line 5 at T = 1.50 s",
    await b.js("document.querySelector('.entry-row[data-key=\"demo_002:4\"] .moves').textContent"));
  check("[T] new and lost entries are named", await b.js("document.getElementById('t-new').textContent")
        === "At T = 1.50 s, would get an entry: line 5; would lose its entry: line 4",
        await b.js("document.getElementById('t-new').textContent"));
  await click(b, "#save-t");
  await b.until("document.getElementById('toast').textContent.startsWith('T saved')", 5000);
  check("[T] Save T", await toastText() === "T saved: 1.50 s; pass 2 reads it on its next run", await toastText());
  await setT(1.0);
  await click(b, "#save-t");

  // the movie: the overrunning brief is marked
  await open("d1-s001");
  check("[strip] a gap per movie entry", await b.js("document.querySelectorAll('#strip rect.gap').length") === 2, "");
  check("[strip] the overrunning brief is marked", await b.js(
    "[...document.querySelectorAll('#strip rect.overrun')].map(r => r.dataset.key).join()") === "demo_001:1"
    && await b.js("document.querySelector('#strip rect.gap[data-overrun]')?.dataset.key") === "demo_001:1", "");
  check("[panel] the movie entry says how long its brief needs", await b.js(
    `${ta("draft", "demo_001:1", "brief")}.closest('.field').querySelector('.gapinfo.over') !== null`), "");
  check("[T] the T preview is off for a movie", await b.js("document.getElementById('t-slider').disabled"), "");
```

- [ ] **Step 6: Run the browser check**

Run: `node review/tools/listen-check.mjs`
Expected: `ALL PASS (60)` (37 from Task 6 plus 23 here).

- [ ] **Step 7: Add the listen captures**

In `review/tools/capture.mjs`, inside the `for (const dark of [false, true])` loop, after the chapter view's `shot`,
add:

```js
    await b.go(`${demo.base}/scene/d1-s002/listen`);
    await b.until(`document.getElementById('listen').dataset.ready === '1' && ${V}.readyState >= 2`, 90000);
    await seekTo(b, 3.0);
    await shot(b, `listen-${t}`);
```

Run: `node review/tools/capture.mjs`
Expected: `listen-light.png` and `listen-dark.png` among the files listed. Open both and check by eye: the strip shows
three voice spans and the estimated speech, the panel shows Draft and Pass 2 side by side, line 3's row is highlighted.
Every text visible is invented (the demo's).

- [ ] **Step 8: Commit, then prove two checks can fail**

```bash
git add review/src/fleet_review/static/listen-strip.js review/src/fleet_review/static/listen-panel.js review/src/fleet_review/pages.py review/tools/listen-check.mjs review/tools/capture.mjs review/tests/test_pages.py
git commit -F - <<'EOF'
feat(review): overlap strip, entries panel and T preview in the listening room (ADR 0054)

The strip draws voice spans, the mod's speech (estimated, then measured)
and movie gaps with overruns. The panel edits the hand draft and pass 2's
text side by side, with the caps counted as you type; saves go to the
draft file or the corrections log. The T slider previews pass 2's join;
the speech rate is measured and saved; copy settings for the mod.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

By hand, as in Task 6 (the browser check is not run by `mutate.py`): in `listen-strip.js` change
`const over = !!e.brief && J.overflows(` to `const over = false && J.overflows(`, run the check, confirm
`FAIL [strip] the overrunning brief is marked`, and `git checkout -- review/src/fleet_review/static/listen-strip.js`.
Then in `listen-panel.js` change `if (a === b) continue;` to `continue;`, confirm both `[T]` preview checks fail, and
restore.

---

### Task 8: ADR 0055, the runbook, the learning log and the full check

**Files:**
- Create: `docs/adr/0055-pass2-rules-shared-with-the-listening-room.md`
- Modify: `docs/adr/README.md` (index row), `docs/runbook.md` (the room), `docs/learning-log.md` (an entry)

**Interfaces:**
- Consumes: every earlier task; the Global Constraints' resolutions.
- Produces: ADR 0055 (Proposed), which pass 2's plan adopts or supersedes.

- [ ] **Step 1: Write ADR 0055**

Create `docs/adr/0055-pass2-rules-shared-with-the-listening-room.md`:

```markdown
# 0055. Pass 2's rules live in fleet-review first, pinned by shared golden cases; the room's open readings of the spec

**Status:** Proposed
**Date:** 2026-12-03
**Builds on:** [0053](0053-pass2-scene-summary-and-line-descriptions.md), [0054](0054-listening-room.md).
Plan: `docs/superpowers/plans/2026-12-03-listening-room.md`.

## Context
The listening room (ADR 0054) is built before pass 2 (ADR 0053), but it needs pass 2's join, caps, name check and
script-run check now: a hand draft must pass the checks pass 2's output will pass, and the T slider must move shots
the way pass 2 will. Pass 2 runs in the worker package, which cannot import fleet-review. Building the room also met
gaps between the two specs and the code.

## Decision
- **One rules module, two languages, one set of cases.** `review/src/fleet_review/pass2rules.py` holds the join, the
  gap check, the names and the text validation; `static/pass2join.js` holds the join for the T slider. Both are pinned
  to the golden files in `review/tests/golden/pass2/`. Pass 2 copies the rules and pins its copy to the same files.
  The room provides no shared Python module to pass 2: the golden files are the only link.
- **The shared contract** (pass 2's plan, "Prerequisites", finds exactly this):
  1. **Config keys.** `review/src/fleet_review/pass2-config.json` is a flat object with exactly `snap_t` 1.0,
     `summary_brief_cap` 120, `summary_full_cap` 400, `line_brief_cap` 120, `line_full_cap` 200, `gap_margin` 0.5,
     `fallback_cps` 15.0, `low_score` 0.6, `near_boundary` 0.25, `script_run_words` 6, `summary_before_line1` false.
     `<data>/review/pass2-config.json` holds a subset of the same keys; the room writes only `snap_t` ("Save T",
     `POST /api/pass2-config` with `{snap_t}`). Both copies refuse an unknown key in either file; the package file is
     never written at run time.
  2. **Golden files:** `review/tests/golden/pass2/`, one case per file, `join-<name>.json` and
     `validate-<name>.json`.
  3. **Join files:** `{config, kind, scene: {start, end}, lines: [{event, order, t, end, score, label, occurrence}],
     shots: [{shot, start}], expect: {summary: [shot...], groups: [{key, shots, at, gap}], firstLineAt, flags:
     [kind...]}}`. Flag reasons are the room's words, tested by the room only.
  4. **`occurrence` is an input to the join, never computed in it:** 1 plus the number of earlier lines in the same
     event with the same label among the lines the recording played (`lines.json`'s matched lines). Unplaced rows
     (untaken branches, unvoiced lines, any row without a time) get no occurrence. Every line entry carries `order`
     (table order) as well, so the mod can fall back to it. Decided 2026-12-03 with the Metaphor session's facts.
  5. **Validation files:** `{config, groups, shown, guarded, script, doc, expect: [{path, code}]}`, `doc` in pass 2's
     answer shape. The room's validator returns pass 2's paths and codes with its own sentences alongside.
  6. **Names:** `<chapter>/names.json` is `{chapter, speakers: [{speaker, box, forms, shown_from: {scene, order} |
     null}]}`, written by pass 2's names page; the room only reads it. Names come only from `names.json`, never the
     table (the game showed "Travelling Boy" where the table says "Protagonist"): the room says what the box shows,
     the name from `shown_from` on, `box` before it. When the file is absent nobody is shown, so every guarded name
     is refused. Guarded names are the chapter's table `speakerName`s plus every speaker and form in `names.json`
     (the scene card holds appearances, not names).
  7. **Edits of `pass2.json`** go to the corrections log (target `pass2`) with `based_on` = the SHA-256 of the
     `pass2.json` file's bytes (not canonical JSON). An edit made on another `pass2.json` stays in the log but is not
     shown.
  8. **The room's `pass2.json` reader** also allows `names_sha256` and `producer`.
- **Edits:** a hand draft is written atomically and may hold empty texts; pass 2's output is never written.
- **Readings of the specs:**
  - F's second press repeats the same text; "which text F reads first" is brief, full or brief then full.
  - `lines.json` lists heard lines only, so an unvoiced line has no time: it is unplaced, and its click reads the
    speaker and the full line.
  - The line reading and the cue sit on the voice by design and are exempt from the overlap warning.
  - "Wait at boxes" applies to in-engine scenes; movies have no boxes and play as recorded.
  - Without `--table`, unplaced lines are the missing orders, their text unknown, and Save explains that the
    script-run check needs the table.
  - The room's join assigns a shot by time order and its script-run check stays within one script line; its word
    split drops apostrophes. The golden files pin only cases both copies must agree on, except
    `join-evt-table-order.json`, which records the room's time-order reading for pass 2 to confirm or overturn.

## Consequences
- Pass 2's first plan starts from tested rules and cases; the risk is drift between the copies, which the golden
  files make visible in both packages' tests.
- The room can be used on hand text before any model runs.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Rules in fleet-review, copied by pass 2, pinned by golden files | A shared package both import | One copy to keep in step | A third user of the rules appears |
| The join in JS too, for the T slider | A server round trip per slider move | A second implementation | The join grows beyond a page |
| A local T override file | Writing the package's config at run time | One more file | Pass 2 has its own settings store |
| Nobody named until `names.json` exists | Trusting the table's names | Drafts can't name anyone before the names page exists, and the room says no speaker names | Pass 2's names page ships |
| Pass 2's config keys, paths and codes in the room | The room's first names (`T`, nested caps, sentences only) | Shorter names in the room's code | Never: renaming a shared key means both copies and every data file |
| One case per golden file | One file of many cases | More files to list | Never: a failing file names its case in both packages |
| `occurrence` counted among the played lines, passed into the join | Counting every table row of the label (pass 2 plan's Deviation 2), or counting inside the join | An unvoiced box the game showed does not count | The mod's own count is verified against a recording |
| `based_on` = the hash of `pass2.json`'s bytes | Canonical JSON | A rewrite with the same content but other formatting counts as a new run | Never for pass 2: it writes the file once per run |

## Alternatives considered
- **Waiting for pass 2 to own the rules:** the room would ship without validation, and hand drafts could fail pass 2's
  checks later. Rejected.
```

Add after the 0054 row in `docs/adr/README.md`:

```markdown
| [0055](0055-pass2-rules-shared-with-the-listening-room.md) | Pass 2's rules in fleet-review first (Python and the JS join), pinned by shared golden files; the contract pass 2 finds (config keys, golden shapes, `occurrence`, `names.json`, `based_on`); the room's readings of the specs | Proposed |
```

- [ ] **Step 2: Update the runbook**

In `docs/runbook.md`, in the section `## Reviewing scenes (fleet-review, ADR 0046)`, after step 6, add:

```markdown
7. **Listen to a scene (ADR 0054):** the scene page's **Listen** link, or the chapter view's panel, opens
   `/scene/<id>/listen`. It plays the scene and speaks what the mod would say through the browser's speech voices
   (Windows Settings, Time and language, Speech adds one). Keys: F detail, A or Enter next box, Space play or pause;
   R3 and A on a pad.
   - Start with `--table <dir>` to hear speaker names and unvoiced lines, and to save text (the script-run check
     needs the table). `--cues <dir>` serves a local folder of the mod's own cue sounds; never commit it.
   - **Start a draft** writes `<scene>/pass2-draft.json` from the scene's shots (`manifest.tsv`) and `lines.json`.
     Edits to `pass2.json` go to the corrections log; the file itself is never written.
   - **Save speech rate** writes `<data>/review/speech-rate.json`; **Save T** writes `snap_t` to
     `<data>/review/pass2-config.json`.
   - Speaker names come from the chapter's `names.json` (pass 2's names page) only; without it no names are said.
     Pass 2 reads both on its next run. Delete either file to go back to the provisional numbers.
   - **Copy settings** copies the switch values and the measured rate, for the Metaphor session.
   - Box close times are estimates (the next line's start), so window-close cuts are the worst case.
```

In `### Demo, browser check and portfolio images (ADR 0047)`, after the `browser-check.mjs` bullet, add:

```markdown
- `node review/tools/listen-check.mjs` checks the listening room with the speech API stubbed (both pacing modes, F,
  A, the window-close rule, the movie switches, a gamepad, no voices, the strip, a cap refusal, saves, the T
  preview). Run it after any change to a `listen*.js` file, `pass2join.js` or the room's routes. The demo video
  carries a tone at every invented voice, so the room can be heard.
```

- [ ] **Step 3: Write the learning log entry**

Append to `docs/learning-log.md` (fill the numbers from this build's runs; leave none as a placeholder):

```markdown
## Review app: the listening room (2026-12-03)

ADRs 0054 and 0055. A page per scene that plays the recording and speaks what the mod would say, when it would say
it, from a cited player model; an overlap strip; an entries panel for hand drafts and pass 2's text; a T slider that
re-runs pass 2's join in the browser; a measured speech rate.

**Learned:**
- Two implementations of one rule stay in step only when both are tested against the same data: the golden files
  are the contract, not either implementation.
- A simulated speech queue (one utterance at a time, cut by source) is enough to reason about overlaps before a
  voice is involved; the stubbed speech API made the timing rules testable in a browser.
- The recording has no box close times, so the room states its estimate on the page rather than hiding it.

**Numbers:**
- Tests in `review/`: <count from `scripts/check.sh`>; Node rule tests: <count>; the listen check: <count> checks in
  <seconds> s; mutants caught: <n of n>.
- Measured speech rate with the maintainer's voice: <chars/s>, or "not measured yet".
- Cost: $0.
```

When writing it, replace each `<...>` with the number from the runs of Step 4 and the earlier tasks; if the
maintainer has not measured a rate yet, write `not measured yet`.

- [ ] **Step 4: Run everything**

Run: `bash scripts/check.sh`
Expected: `pre-commit: ok` and every test stage ok (review's suite includes `test_js.py`).
Run: `node review/tools/browser-check.mjs` and `node review/tools/listen-check.mjs`
Expected: `ALL PASS` from both.
Run: `git grep -nI -e "C:\\\\Users" -e "/Users/" -- review docs/adr/0055-*.md`
Expected: no output (no absolute user paths in anything this plan added).

- [ ] **Step 5: Commit**

```bash
git add docs/adr/0055-pass2-rules-shared-with-the-listening-room.md docs/adr/README.md docs/runbook.md docs/learning-log.md
git commit -F - <<'EOF'
docs: ADR 0055 (Proposed), the listening room in the runbook and the log

Pass 2's rules live in fleet-review first, pinned by golden files the
worker's copy will share; the contract pass 2 finds (config keys, golden
shapes, occurrence, names.json, based_on); the room's readings of the two
specs.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

Ship with `scripts/ship-pr.sh --hold`: ADR 0055 waits for the maintainer's approval.

---

## Self-review

- **Spec coverage:** page and links (Task 4); player model with sources and switches (1, 6); speech queue, cut rules,
  both pacing modes, keys and gamepad (6); overlap strip with estimates, measurements, warnings and gaps (7); entries
  panel, side by side, per-entry pick, play an entry (7); draft file and corrections log with pass 2's checks (2, 3, 7);
  unplaced lines with a count (3, 6); T slider and Save T (2, 7); speech rate measured and saved, pass 2's fallback
  (2, 3, 7); copy settings (6, 7); cue tone or cue folder (3, 6); demo with tones, drafts, an overrun and an unplaced
  line (5); browser check over everything the spec lists (5, 6, 7); captures (7); ADR, runbook, log (8).
  "Run pass 2 again" is rendered disabled with its reason (4); the side-by-side view after a re-run reuses the same
  panel when pass 2 exists.
- **Placeholders:** none in code; the learning log's numbers are filled from the runs (Task 8 Step 3 says so).
- **Names:** `ListenPlan`, `ListenRoom`, `Pass2Join` members and the element ids are the same in Tasks 4, 6 and 7;
  speech sources `reading`, `description`, `summary`, `gap`, `cue` everywhere; routes as in the Contracts.
- **Review Focus:** each of the nine items names its test above.
