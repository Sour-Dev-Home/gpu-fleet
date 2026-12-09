# 0085: Guard every unrevealed name in every chapter

**Status:** Accepted (the maintainer, 2026-12-06: "Guard everywhere"). Supersedes the per-chapter scope of the guard in
[0070](0070-names-page-game-wide-reveals.md); the rest of 0070 stands.
**Date:** 2026-12-06

## Context

Under ADR 0070, a chapter's `names.json` view lists only the characters who talk or are named in that chapter, so pass
2 guards only those names there. The final review of the names page found the gap: pass 2 is a vision model describing a
published game, and it can recognise a character who only appears on screen in a chapter before their name is revealed,
then name them.

## Decision

Every chapter's view lists every character in the game-wide record whose name is not yet revealed by that chapter,
whether or not they talk or are named in it. An undecided character, or one marked "never in the game", is guarded in
every chapter. A confirmed role is never guarded, as before. A character revealed in or before the chapter is not
guarded from the reveal on, as before.

## Consequences

- Pass 2 can no longer name an unrevealed character it only sees.
- The views get longer: every view carries every unrevealed character in the game.
- A new reveal decision changes the guard list of every chapter before the reveal, so those chapters' pass 2 results
  get new keys and must be re-run (content addressing, ADR 0003). Pass 2 has barely run yet, so little is lost now.
- "Every character" includes every script-table speaker with no record row yet: they are undecided, as the names
  page shows them, so they are guarded in every chapter too (final re-review N1). A generic table name that is
  really a role ("Guard") is then guarded everywhere until the maintainer confirms it as a role on the names page
  (its "Roles to confirm" group), so pass 2 may refuse more texts until then.
- A silent character whose reveal is in this chapter but at an event no scene holds is guarded through the whole
  chapter (the safe side) instead of withholding the chapter's view (final re-review N3).

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Guard every unrevealed name in every chapter | Guard only characters who talk or are named in the chapter (0070) | Re-runs of earlier chapters' pass 2 whenever a reveal is decided; longer guard lists | Re-runs become costly (many chapters described) and a check shows the model does not name characters it only sees |
| Guard table speakers with no record row everywhere too | Guard them only where they talk | More pass 2 refusals on generic names until they are confirmed as roles | The refusals block pass 2 work more than the roles take to confirm |

## Alternatives considered

- **Per-chapter scope (0070 as written):** fewer re-runs, but a character on screen before their reveal can be named.
- **Guard on-screen characters only:** would need per-scene character detection that pass 1 does not produce.

## Amendment (2026-12-08): a token speaker's stand-in is not a name

**Status of this amendment:** Accepted (maintainer, 2026-12-09).

**Context.** On ch1-s004, pass 2 refused descriptions with code `name` ("names someone the game has not shown yet")
because they said "the protagonist". The protagonist is a token speaker: its `names.json` row is
`{speaker: "Protagonist", box: "<HERO_NAME>", forms: ["<HERO_NAME>"]}`, and the guard took every table speaker id,
including the literal word "Protagonist". The bible requires that speaker's label to be exactly the token's stand-in
from `scaffolding.json` `token_fallbacks` ("the protagonist", ADR 0067's amendment of 2026-12-04), and the review page
and the worker's speaker bible already dropped words of that stand-in from their own guard. So pass 2 and the bible
gave opposite answers on the same word.

**Decision.** `guarded_names` (both copies: `fleet_worker.pass2.rules`, `fleet_review.pass2rules`) leaves out any
guarded word said inside a token speaker's stand-in label. A token speaker is a row whose `speaker` or `box` is a key
of `token_fallbacks`; the stand-in is read from that file, not hard-coded. The secret is the player's typed name: the
token and its forms stay guarded, and so does a default name on the row (`{speaker: "Wren", box: "<HERO_NAME>"}`:
"Wren" is not in "the protagonist"). The bible's guard and the speaker bible now call `guarded_names` with no filter of
their own, so one rule serves all three checks. The shared golden file `review/tests/golden/pass2v2/names-view-guard.json`
pins both cases for both packages.

**Consequences.** A pass 2 result for a scene with the protagonist gets a new guard list, so its content key changes
and it re-runs (ADR 0003); only ch1 has run. A different speaker whose id happens to be "the" or "protagonist" in any
case would also leave the guard; no such speaker exists.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Drop words of the token's stand-in from the guard, in `guarded_names` | Drop the token speaker's id whatever it is | Nothing on ch1; a default-name id stays guarded, so pass 2 must still use the stand-in or the token | The namer writes the hero under a default name that the game does show early |
| One rule in `guarded_names` for pass 2 and the bible | Keep the filter only on the bible side (as before) | The bible-side filters are gone; their callers rely on `guarded_names` | A check needs a stricter guard than pass 2 |
| Read the stand-in from `token_fallbacks` | Hard-code "Protagonist" | Nothing | A second token is added (it is covered by the same lookup) |
