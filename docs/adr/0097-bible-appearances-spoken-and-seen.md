# 0097. A character appears where they are seen, not only where they speak; the reviewer confirms what is seen

**Status:** Accepted (the maintainer, 2026-12-08: "approve, merge 187", as drafted)
**Date:** 2026-12-08
**Builds on:** [0072](0072-speaker-first-story-bible.md) (speaker-first bible), [0076](0076-game-event-data-as-bible-ground-truth.md)
(event data), [0080](0080-reviewer-places-speakers-code-cannot-locate.md) (the reviewer confirms what code suggests).

## Context
A bible character's `appearances` are the shots the speaker-first bible picked for **their own lines**
(`speaker_bible._entity`). A character on screen in a scene where they say nothing has no appearance there.

Pass 2 builds each scene's cast from those appearances (`bundle.py`: the bible entities with an appearance in the
scene). A silent character is therefore not in the cast: the model cannot name them and writes "a young man". On the
confirmed ch1 bible the Protagonist has 2 of the 5 scenes with confirmed borders, because they speak in only 2. For
audio description the silent person in the room is exactly what a listener needs to be told.

The evidence for a silent appearance already exists. For every scene with an event file, the bible computes
`on_stage` (the chapter speakers placed in the event) and, per shot, which of them the camera `likely` or `possibly`
shows (`evt.shot_visibility`, ADR 0076). ADR 0076 calls it "a prior, never a filter": walking actors, occlusion and
crowds are not modelled. Movie scenes have no event file.

## Decision
- **Two kinds of appearance.** Each appearance gets `via`: `"spoken"` (today's, from the character's own lines) or
  `"seen"` (from the event data). A scene can hold both; `spoken` wins for a shot that is both.
- **Code suggests, no model call.** The draft run adds, per character and confirmed scene, a `seen` suggestion for
  every shot where the event data says `likely` or `possible` and the character does not speak in that shot. Each
  suggestion carries its level. The draft keeps them in the entity's `seen_suggestions`, not in `appearances`.
- **The reviewer confirms.** The bible page lists a card's suggestions grouped by scene, `likely` first. One click
  confirms a scene's suggestion (a `seen` correction: id, scene, shots) and one rejects it. An unanswered suggestion
  does not block confirming the bible; it is left out.
- **bible.json** holds `spoken` appearances and confirmed `seen` ones, both with `via`. `first` is the earliest
  appearance of either kind: the listener meets a character when they are first on screen, not when they first
  speak.
- **Pass 2** builds a scene's cast from both kinds, so a seen character can be named. The bundle marks each
  character's `via` for the scene, and the prompt (a new prompt version) says a `seen`-only character is present but
  does not speak, so the model does not give them a line.
- **Movie scenes** get no suggestions in this ADR (no event data). The reviewer can still read their frames.
- **Existing bibles.** The suggestions come from a new draft. Re-drafting ch1 replaces the confirmed draft's hash, so
  it needs the maintainer's yes, as every draft overwrite in `D:/fleet-footage/ch1` does. *(Corrected 2026-12-08: this
  line first said "the reviewed text carries over as in ADR 0080". It does not: see the amendment below.)*

## Implementation (2026-12-08)
- **Worker draft** (`speaker_bible.seen_suggestions`, called by `run` when event data is given): per character, the
  confirmed scenes of kind `evt` with an event file, the shots `stage_facts` lists the character as `likely` or
  `possible` in, less every shot of the character's own lines (all of them, not only the `bible_candidates` the model
  saw). The entity gets `seen_suggestions: [{scene, shots, level}]` in chapter order, `level` `likely` if any shot is
  likely, else `possible`; a character with none has no key. Movie scenes and a run without `--evt-dir` give none.
  `appearances` are unchanged.
- **Review** (`fleet_review/bible.py`, `app.py`, `pages.py`, `static/bible.js`, `bible-plan.js`): `{action: "seen",
  id, scene, accept}` is stored as a `seen` correction (`bible.check_seen` refuses an unknown id, a scene that is not
  one of the card's suggestions, an `accept` that is not true or false). The latest answer per (id, scene) on this
  draft wins (`current_seen`); a revert through `/api/correction/{id}/revert` takes it back; History keeps one live
  row per (id, scene). Nothing is mirrored for the worker: bible.json carries the result. The card lists its
  suggestions under "Seen without speaking", likely first, each with an On screen | Not here pair (a saved answer
  pressed, nothing pre-selected); a click posts at once and the toast carries Undo.
- **Confirm** writes `with_seen(entities, answers, scene order)`: every appearance gets `via`; an accepted scene adds
  `{scene, shots, via: "seen"}` with the suggestion's shots less the spoken ones (none left: nothing added); `first`
  is the earliest of either; `seen_suggestions` are dropped, so unanswered and rejected ones never reach bible.json
  and do not block Confirm. The review store's bible rows keep the cards without `via` (merge, split and Keep/Drop work
  as before). `bible_state` compares bible.json with `with_seen` of the current cards and answers, reading a missing
  `via` as spoken, so ch1's confirmed bible (no `via`) still reads as confirmed, and an answer after Confirm makes the
  bible unconfirmed as an edit does. A merge unions both cards' suggestions (likely wins); a split-off card gets none
  (the event data placed the script speaker, who stays on the old card).
- **The maintainer's answers (2026-12-08):** the section's look and wording approved; each suggestion shows a
  thumbnail per suggested shot (`seen_rows` frames, the page's `_thumb`); a card with an accepted seen scene is not
  warned as having no shots (`bible.shotless`); a split-off card gets no suggestions.
- **Merging cards carries answers** (`bible.merged_answers`, review fix round): an answer covers only the shots it was
  given for. A scene the kept card answered keeps that answer while its shots are unchanged, and goes back to
  unanswered when the merge grew it; a scene only the dropped card answered carries over when the merged scene holds
  exactly its shots. Known limit: undoing the merge in History brings the cards back but not an answer the merge
  cleared; that scene shows as unanswered (never a wrong answer, since answers only count for shots a card holds).
- **Pass 2** (`bundle.py`): a scene's cast is still every bible entity with an appearance there, now of either kind.
  Each bible entry carries `via` for the scene: `spoken` when the scene's script rows give the character (speaker or
  `also_speakers`) a line, else from its appearances there (missing `via` reads as spoken); and `shots`, the scene's
  shots it appears in, both kinds. `load_chapter` refuses a bible.json appearance that is not an object or has another
  `via`. The bundle schema is `pass2-bundle-v3` (v2 plus required `via` and `shots`); the prompt is `pass2-v4` (v3 plus
  one paragraph: a `seen` person is present and silent, named in the entries holding their shots, never the speaker of
  a line), with v3's options and answer schema. `spike` keeps pass2-v2 and its v2 bundles. Bible scoring counts only
  spoken appearances, and a shot in the middle of a long line counts as spoken (`cast.spoken_shots`).

## Amendment (2026-12-08): suggestions beside a reviewed draft
**Status of this amendment:** Accepted (the maintainer, 2026-12-08).

- **What `--replace` really does.** Every review row (edits, merges, splits, shot adds, place clicks, Keep/Drop
  marks, seen answers) is stored against the draft's sha256 (`based_on`). A new draft has a new hash, so the page
  starts again from the new draft's own cards: nothing the reviewer did carries over, and bible.json no longer
  matches, so the bible is unconfirmed. The old draft is kept as `bible.draft.<12 hex>.json`, so its rows still
  have the draft they were made on; they are not applied to the new one. ADR 0080 never carried reviewed text across drafts; it avoided a new draft.
- **Decision.** Copy ADR 0080's pattern: `fleet-pass2 bible --seen --evt-dir DIR` reads the existing
  `bible.draft.json` (exit 1 when there is none), computes each draft entity's suggestions with the draft run's own
  function (`speaker_bible.chapter_seen`, through `seen_beside`), and writes `bible.seen.json` atomically:
  `{schema: "bible-seen-v1", draft_sha256, suggestions: {entity id: [{scene, shots, level}]}}`. No model call; the
  draft's bytes never change; a rerun overwrites the file. With `--placed`, `--replace`, `--pick` or `--no-frames`,
  or without `--evt-dir`, it is an argument error. It prints counts only.
- **The review app lays the file over the cards in one place** (`bible.bible_state`, `seen_file` then
  `with_seen_file`), so the page, the answers, Confirm, the confirmed check, merges and the no-shots warning all see
  the same suggestions. A file made on this draft is merged into each named card's own suggestions
  (`merge_suggestions`: union of shots per scene, likely wins); a card the file does not name keeps its own. Merging
  rather than replacing keeps a merged card's union: the dropped card's suggestions live in the kept card's stored
  row, not under the kept id in the file.
- **An id merged away before `--seen` ran** (the file keys suggestions by draft id) goes to the current card whose
  `speaker` or `also_speakers` holds that draft entity's speaker; an id with no speaker, or no card holding it, is
  ignored.
- **An answer covers only the shots it was given for**, the rule merges already follow (`merged_answers`). The app
  records the scene's suggested shots in the `seen` row at answer time, from the card (a client's `shots` is
  ignored); `current_seen` treats an answer whose shots differ from the scene's current suggestion as unanswered, so a
  `--seen` rerun that adds a shot asks again instead of widening an old "On screen" (and Confirm writes no seen shot
  for that scene until it is answered). A row from before shots were recorded counts as before.
- **The review app does not trust the file**: one that does not parse (a deeply nested file included), is not an
  object, has another schema or no `suggestions` object counts as absent; an entry whose scene is not a string naming
  one of the chapter's scenes, whose level is not `likely` or `possible`, or whose shots are not a non-empty list of
  integers >= 1 is left out. A file for another draft is ignored with a note on the page, as for `bible.placed.json`.
- **Shot checks at Confirm**: `with_seen` writes no seen shot the scene's manifest does not list when the manifest
  reads (`bible.known_shots`, through `listen.read_shots`); the confirmed check uses the same shots, so a filtered
  bible still reads as confirmed. A scene without a readable manifest is not checked.
- **The page asks only about silent shots**: a suggested shot the character speaks in is not listed or counted
  (Confirm drops it anyway: spoken wins), and a suggestion with no other shot is not shown.
- **A confirmed bible stays confirmed** when the file appears: unanswered suggestions are dropped at Confirm, so
  bible.json still equals the cards with their answers. The first answer unconfirms it, as an edit does.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A sidecar keyed by the draft's hash | `--replace` to get the suggestions | One more file and one more command | Never for a reviewed chapter: a re-draft costs the whole review |
| Merge the file into the card's suggestions | Replace the card's suggestions with the file's | A rerun of `--seen` cannot take back a suggestion an edit already stored | The suggestion logic changes enough that old suggestions mislead |
| An answer covers the shots it was given for | An answer covers the whole scene, whatever its shots become | A rerun that adds a shot asks the reviewer again | Reruns add shots often enough that the repeat clicks cost more than the risk |
| A merged-away id routes by speaker | Ignore a merged-away id | A wrong route if two cards share a speaker (the first card wins) | Cards sharing a speaker show up in review |
| Shots checked against a readable manifest at Confirm | Trust the file's shot numbers | A scene re-cut after the answer loses the shots its new manifest lacks; no check without a manifest | Seen shots need to survive a re-cut |

## Consequences
- More of each chapter's cast is named in pass 2, and the first full description lands where the character first
  appears.
- The reviewer gets one more kind of click per card. On ch1 that is at most 9 cards x 5 scenes; a crowded scene with
  many `possible` levels costs the most.
- The event data's guesses never reach pass 2 unreviewed, so a wrong guess costs a click, not a wrong name read
  aloud (a wrong name is a hard pass 2 failure).
- The scene count stays the ceiling: only scenes with confirmed borders give suggestions.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Event data suggests, the reviewer confirms | Event data accepted unreviewed | Clicks per card | The visibility guess scores near 1.0 precision against confirmed bibles over a few chapters |
| `seen` from the event data | Matching people by looks across frames | Movie scenes stay uncovered | Movie scenes hold a large share of silent appearances |
| One click per scene | One click per shot | Shot-level precision for a scene's suggestion | A reviewer finds whole-scene confirms wrong often |
| Unanswered suggestions are dropped at confirm | Confirm blocked until every suggestion is answered | A missed silent appearance stays missed | Missed appearances show up in pass 2 review |

## Alternatives considered
- **Keep appearances spoken-only.** Certain, but silent characters are never named, which is the gap described above.
- **Match by looks** (compare a shot's people with each card's description). The lookalike guard in
  `speaker_bible.py` exists because that went wrong once: similar people got copied descriptions. The event data is
  the game's own record of who is placed in the scene.
- **Let the model pick silent characters from frames** (as `bible-sf5`). ADR 0080 retired that path after it picked
  the first-listed person.
