# 0080. The reviewer places the speakers code cannot locate; the model only describes them

**Status:** Accepted (the maintainer, 2026-12-05: "approve adr", as drafted: one click, a separate `--placed` run,
the sf5 pick kept but no longer the fallback)
**Date:** 2026-12-05
**Builds on:** [0074](0074-bible-picks-the-speaker-from-the-frames.md) (its geometry and crop amendment, `bible-sf6`),
[0076](0076-game-event-data-as-bible-ground-truth.md).

## Context
`bible-sf6` locates a speaker from the game's event data (actor position and camera) and asks the model only to
describe a crop. On ch1 every speaker it located got a right card. A speaker it cannot locate (no event actor for the
speaker id, or only movie shots) falls back to `bible-sf5`, where the model picks a person from a whole frame. That
fallback picked the wrong person for ch1's one such speaker: person 1, the first listed (the protagonist), in both
shots, the same first-listed failure as the text-only runs (learning log, 2026-12-05). The maintainer then pointed at
the right man in one sentence ("the man on the right of shot 34"), and a crop of that half, described by the same
model, gave a card the maintainer accepted (10.7 s, about 1,800 prompt tokens).

Game-wide, 90% of speakers are actors in their own event (783 events parsed), so most speakers are located by code; the rest,
mostly movie scenes and placeholder speaker ids, are where the model must pick and gets it wrong.

## Decision
- A speaker whose candidates have no geometry box is **not** sent to the model to pick. The draft gives it a
  **"place me" card**: its candidate frames, empty label and description, and `needs_place: true`.
- On the bible page the reviewer clicks the speaker in one candidate frame. The click is saved as a correction
  (`target "place"`: scene, shot, x, y as 0..1 fractions); no model runs in the page.
- `fleet-pass2 bible --placed` describes only placed speakers: a box around each click (a fixed share of the frame,
  then `crop_rect` as in sf6) goes through the sf6 describe path, and the answer fills the card in a new draft. The
  other cards keep their reviewed text (the draft carries confirmed entities through unchanged).
- The `bible-sf5` frame-only pick stays as code but is no longer the fallback. Prompt versions are unchanged
  (sf6 describes; the box source is recorded in the answers file as `via: "placed"`).

### Implementation note (2026-12-05, before building)
"Fills the card in a new draft" would orphan the reviewer's edits: they are corrections against the draft's SHA-256,
and a new draft makes the bible unconfirmed. So `--placed` writes `<chapter>/bible.placed.json` instead (per entity:
the click, the box, the model's `label` and `full`, the model and prompt version), and the page applies each one to
its card as an ordinary `edit` correction. The draft's bytes never change. Clicks are kept in the review store as
`place` corrections and mirrored to `<chapter>/bible.places.json` for the worker, which never reads the review store.

## Implementation (2026-12-05)
- **Worker draft** (`speaker_bible.run`): with frames and no geometry box, no model call. The entity has empty
  `label` and `full`, `seen: true`, its candidates, every candidate shot as an appearance, and `needs_place: true`;
  the answers file says `outcome: "needs_place"`. `--no-frames` keeps the text path. The sf5 pick is behind
  `run(pick=True)` / `fleet-pass2 bible --pick` (not the default; the old tests of it use it).
- **Clicks** (`fleet_review/bible.py`, `app.py`, `static/bible.js`, `bible-plan.js`): `{action: "place", id, scene,
  shot, x, y}` is stored as a `place` correction (`bible.check_place` refuses an unknown id, a card that no longer
  needs placing, a shot that is not a candidate, x or y outside 0..1) and mirrored to `bible.places.json`. The latest
  click per entity wins; reverting a click through `/api/correction/{id}/revert` rewrites the mirror. An `edit` that
  leaves both texts non-blank drops `needs_place`, so a described card is an ordinary card (and bible.json never
  carries the flag).
- **`fleet-pass2 bible --placed`** (`speaker_bible.describe_placed`): the box is `place_box(x, y)`, `PLACE_BOX_W` 0.30
  x `PLACE_BOX_H` 0.70 of the frame centred on the click and shifted back inside the frame; `frames.crop_rect` adds its
  usual margin. The sf6 payload, schema, text checks, copy rule and repair attempts are the ones `run` uses.
- **No event data** (fix round 1): with frames on, no `--evt-dir` and no `--pick`, every speaker becomes a "place me"
  card and nothing is asked. That stays, but the run now says so on stderr before it starts, and its summary line
  counts the cards ("9 entities in bible.draft.json (2 need placing)").
- **The worker does not trust the places file**: `--placed` refuses (exit 1) a file that is not an object, has no
  `draft_sha256` or another draft's, or whose `places` is not an object; it skips (exit 3, reason `bad-place`) a place
  without scene, shot, x and y or with x or y outside 0..1, and (`not-placeable`) an id not in the draft, a card that
  no longer needs placing, a shot that is not a candidate, or a speaker not in names.json. `--placed` with
  `--no-frames` or `--pick` is an argument error, and it runs the same vision-capability check as the draft run.
- **Stale clicks**: only entities whose current card still needs placing are in `bible.places.json` (and on the
  page's card). Every write of the bible (an edit, a revert of a click or of an edit) rewrites the mirror, so a card an
  `edit` filled costs no second model call. A click made on another draft is never listed. The click row and its mirror
  are written under one lock, so two clicks at once both reach the file.
- **Apply**: `bible.placed.json` made on the page's draft fills the card's empty label and description boxes, unsaved;
  the reviewer keeps it with the ordinary Save (a normal `edit`), and the page's unsaved-changes guard holds Confirm
  until then. Text already in a box is never replaced. One made on another draft is ignored with a note on the page.
  (First built as a "Use this description" button beside the boxes; the maintainer looked in the boxes and missed it,
  2026-12-05.)

The two files:
- `bible.places.json`: `{schema: "bible-places-v1", chapter, draft_sha256, places: {id: {scene, shot, x, y}}}`,
  written by the review app; the worker refuses one whose `draft_sha256` is missing or another draft's.
- `bible.placed.json`: `{schema: "bible-placed-v1", chapter, draft_sha256, model, model_digest, prompt_version,
  entities: {id: {scene, shot, x, y, box, label, full}}}`, written by `--placed`. The draft file is never rewritten, and
  the draft run's `bible.answers.json` gains `via: "placed"` for these entities.

## Consequences
- Each unplaced speaker costs the reviewer one click and a second short describe run (seconds per speaker on the
  RX 9070) instead of a wrong card to find and rewrite.
- The first draft of a chapter can have blank cards until the reviewer places them; confirming is blocked by blank
  cards already (the page refuses to confirm a card without a label).
- A click is a correction like any other edit: logged, revertable, and kept in the review store's history.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The reviewer places, the model describes | The model picks from a whole frame (sf5 fallback) | One click per unplaced speaker; the first draft is incomplete | A pick method scores as well as placing on the gold bibles (0073) |
| A click on one frame | Drawing a box, or a side (left/right) choice | The crop size is a guess around the click; a click near a frame edge crops off-centre | Placed crops miss the speaker's head or include two people often enough to matter |
| A separate `--placed` run | The page calls the model when the reviewer clicks | The reviewer waits for a run instead of seeing the card at once | The review page gains a job runner for local model calls |
| The reviewer writes nothing | The reviewer types the description (the blank card already allows it) | Nothing: typing stays possible; placing is the faster default | Reviewers prefer typing in practice |

## Alternatives considered
- **Image embeddings to match the unplaced speaker against located people** ([0079](0079-image-embeddings-match-people-across-shots.md)):
  helps only when the speaker also appears in a located shot, which movie-only speakers do not.
- **A second model must agree with the pick** ([0078](0078-two-models-agree-or-the-reviewer-decides.md)): both
  models share the first-listed bias seen on ch1, so agreement can still be wrong.
