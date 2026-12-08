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
  it needs the maintainer's yes, as every draft overwrite in `D:/fleet-footage/ch1` does; the reviewed text carries
  over as in ADR 0080.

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
