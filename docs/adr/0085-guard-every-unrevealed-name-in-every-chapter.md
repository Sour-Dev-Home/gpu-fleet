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
