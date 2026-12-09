# Scene editor: hand-made pass 2 for movie scenes

**Date:** 2026-12-09 · **Status:** design and spec approved by the maintainer (2026-12-09)
**ADRs:** [0100](../../adr/0100-scene-editor-and-hand-made-pass2.md) (Proposed),
[0101](../../adr/0101-compact-pinned-player-on-narrow-screens.md) (Proposed, amends 0091)
**Mockup:** approved 2026-12-09 (private artifact; invented data)

## Why

The local 8B model fails movie scenes far more than evt scenes. A failure analysis on ch1 (2026-12-09) found the
causes: movie prompts are 81-83% pass 1 shot text, the card runs into the schema's length limit and the recap goes
missing, the names data and bible stand-ins are incomplete, and the model copies dialogue it sees. After three rounds
of repair fixes, ch1 has 7 of 8 scenes written and s006 still fails. A failed scene has no `pass2.json`, so today
there is nothing to review: the scene is stuck until the model passes.

The maintainer wants a convenient way to make any movie scene by hand, starting from the model's draft, and to make
the result the scene's real pass 2 output, which the model then never overwrites.

## Decisions (maintainer, 2026-12-09)

| # | Decision |
|---|---|
| 1 | A draft starts from the model's answer (written or failed) or blank; any entry can be cleared and written fresh |
| 2 | "Use as the scene's pass 2" makes a draft with no hard problem the scene's `pass2.json`, marked hand-made; pass 2 never overwrites it |
| 3 | Any movie scene, failed or written; evt scenes stay model-only |
| 4 | The page: entry to its footage span with its shots and lines, live checks, problems first, a name helper |
| 5 | The name helper shows the bible stand-in, or links to the character on the bible page when there is none |
| 6 | A new page (`/scene/{id}/edit`), not the listening room |
| 7 | The editor owns hand drafts; the listening room only plays them |
| 8 | Mockup approved: no side rail (scene facts under the entries); a compact player pinned to the top on narrow screens; the name helper shows the stand-in, it does not insert it |

## 1. Worker (fleet_worker.pass2)

- **Keep the failed answer.** When `run_scene` (or `run_split`) fails a scene, it writes the last answer it has to
  `<scene>/pass2.failed.json`: `{"schema": "pass2-failed-v1", "scene", "kind", "key", "prompt_version", "model",
  "entries": [the merged entries, skeleton fields included], "problems": [{"id", "code"}]}`. Codes and ids only in
  `problems`; texts only in `entries`. Written atomically; replaced by the next failure; deleted when the scene is
  written, on a cached run, and when a skipped scene's failed file is older than its `pass2.json` (stale). The review
  app treats a failed file a later run left behind as absent too, as a second guard. For a split scene, the entries of every call that passed plus the failing call's last answer. It lives on
  D: beside the scene and is never committed or logged (it holds derived text: CLAUDE.md data class).
- **Never overwrite a hand-made scene.** Before any work, `fleet-pass2 run` reads `pass2.json`; when its `producer`
  is `"hand"`, the scene's outcome is `hand` (status only: no model call, no cache check, no file touched). The run
  log records `status: "hand"`. Removing the hand-made file (or the editor's "Stop using") is the only way back to
  the model. The worker checks again right before it writes `pass2.json`, so a Use that lands during a run is not
  overwritten. Because a hand-made scene returns `hand` before its key is computed, a later change to the scene's
  borders, lines or names does not reach it and nothing flags it; a queue item for a hand-made file whose ids or
  skeleton no longer match today's is the follow-up (#202).

## 2. The hand-made `pass2.json`

The same `pass2-v2` document pass 2 writes, so the export, the pass 2 review page and the listening room read it
unchanged, with:
- `producer: "hand"`; `model`, `model_digest`, `prompt_version` and `key` set to `null` (no model made it);
- `checks`: the checks the draft was validated with (as hand drafts already carry them, `listen.py`);
- `based_on`: the hash of the draft it came from, and `started_from`: `"model"`, `"failed"` or `"blank"`;
- `inputs_sha256`: the hash of the scene's skeleton and checks at Use (ADR 0102; `null` without the script table),
  which the queue compares with today's to flag a stale file;
- flags rebuilt as pass 2 builds them (`answer_flags`), so soft `cap` flags still show in review.

The pass 2 review page's corrections are logged against the file's hash as today; a hand-made file is reviewed like
any other. The export accepts it like a model answer. A hand-made file's importance was set by a person, so it is
trusted without a model-agreement record; a reference scene still asks for its importance to be confirmed
(maintainer ruling P3).

## 3. The editor's draft (`pass2-draft.json`)

The editor owns it (decision 7). Create actions, each refused with 409 when a draft exists:
- `from-model`: from `pass2.json` (written scene, producer pass 2);
- `from-failed`: from `pass2.failed.json`;
- `blank`: from the skeleton (today's `blank_draft_v2`).

Save replaces the draft with a hash guard (409 "the draft changed in another tab: reload"). Save checks the texts as
a draft: it refuses (400) only a shape problem (an answer that does not fit the draft's entries) or an importance
that is neither essential, detail nor unset; every other problem is kept and shown (maintainer ruling P2). The page
takes the refusing codes and the soft (`cap`) codes from the server's payload, so the two cannot drift. Per-entry
Clear empties brief and full in the page (Undo in a toast); Save persists it. "Use as the scene's pass 2" validates
the saved draft with the review copy of the rules (`pass2rules`) and refuses (400, codes only) on any hard problem:
Use needs zero hard problems (P2). Use also refuses with the room's and the bible's message ("the script-run check
needs the script table: start fleet-review with --table") when the app runs without the script table and the draft
carries no checks of its own: its script-run check would otherwise pass on an empty script. On success it writes
`pass2.json` atomically and keeps the replaced file: a model's as `pass2.before-hand.json`, an earlier hand-made one
as `pass2.hand.json`. It deletes `pass2.failed.json` (Undo does not bring it back, so the scene leaves the queue until
the next run) and answers with a toast and Undo (restores the replaced file only). "Stop using" (shown whenever
`pass2.json` is hand-made, maintainer ruling) moves the hand-made file aside to `pass2.hand.json` so the next pass 2
run makes the scene again; it does not restore the model's file. Use, its Undo, Stop using and its Undo leave the
draft as it is, so texts typed since the last Save stay on the page, unsaved; while there are unsaved texts the
primary is Save, so Use is not offered until they are saved. Leaving the page with unsaved texts asks first.

The backup picks up `pass2-draft.json`, `pass2.hand.json` and a hand-made `pass2.json` (maintainer ruling P4). The
queue offers "Edit by hand" (the editor) on a movie scene's pass 2 card, and a movie scene with no `pass2.json` and a
current failed answer gets the item "Pass 2 could not write this scene.", linking to the editor (P6).

The listening room drops its draft create and save actions and its draft editing; it plays the scene's draft,
`pass2.json` or hand-made file as it plays `pass2.json` today, with a link "Edit in the scene editor" on movie scenes.

## 4. The page (`/scene/{id}/edit`)

As the approved mockup:
- **Header:** kicker (scene id, length), "Edit pass 2", a pill "in use" / "not in use", the draft's origin once. One
  primary (rule 1) that follows the state: Save while there are unsaved edits; "Use as the scene's pass 2" once saved,
  disabled with its reason beside it while hard problems remain (rule 3: "2 entries still have problems.").
- **How this page works** fold (closed).
- **Player** on the left, sticky; "Play span" plays exactly the entry's range (start to end, then pauses). On narrow
  screens (under 62rem) a compact player is pinned to the top (ADR 0101), so Play span is always in sight.
- **Entries** in scene order. An entry with a hard problem or over its cap is open; a clean entry folds to one row
  (span and brief). "Next problem" opens and focuses the next broken entry; disabled with "No problems left." when
  none. Each open entry: its problems in plain words (checked as you type with the mirrored rules: `name`,
  `script-run` with the copied words, `brief-longer`, over its cap as the counter "190 / 180 · 10 over"); Brief and Full
  with count / cap; Play span; Clear; below, its shots (pass 1: setting, people, actions, time) and the dialogue lines
  in its span.
- **Name helper:** on a `name` problem, "Refer to them as …" with the bible stand-in of that character; with none,
  "No stand-in yet." and a link to the character on the bible page.
- **This scene** (under the entries): kind, length, counts by state, links to the listening room and the bible.
- Movie scenes only: an evt scene's editor URL answers 404 with a link back.

## 5. Checks while typing

The page runs the same rules as the server: the review app's mirrored `pass2rules` exposed to the page as the scene's
checks (guarded names with what each entry may name, the script runs, caps). The page's verdict is a convenience; the
server's validation on Save and on Use decides.

## 6. Testing

- Worker: a failed scene writes `pass2.failed.json` (entries, codes; no text in `problems`); a written scene deletes
  it; a `producer: "hand"` `pass2.json` is reported `hand` with no ask and no write; the run log line holds no text.
- Review: the three create actions; Save's hash guard; Use refuses on a hard problem, writes the hand-made file,
  keeps the old one, deletes the failed file, and Undo restores; Stop using; an evt scene gets 404; the export and the
  pass 2 page accept a hand-made file; the listening room no longer edits drafts.
- Page (review-js, browser checks): live checks update as you type; Next problem; Play span pauses at the end; the
  primary's states and reason; Clear and Use with Undo; the compact pinned player under 62rem; design-check passes.

## Out of scope

Inserting the stand-in into the text; keyboard shortcuts; evt scenes; suggesting stand-ins from pass 1; any change to
the model's prompts.
