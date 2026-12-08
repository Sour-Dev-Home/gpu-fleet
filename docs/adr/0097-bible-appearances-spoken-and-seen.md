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
