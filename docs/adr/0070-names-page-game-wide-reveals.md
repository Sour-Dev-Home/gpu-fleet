# 0070. The names page: when the player first knows each name, decided once for the whole game

**Status:** Accepted (the maintainer, 2026-12-05: "approve adr 0070")
**Date:** 2026-12-05
**Supersedes:** the "per chapter, written by hand" part of [0055](0055-pass2-rules-shared-with-the-listening-room.md)
item 6. **Builds on:** 0053 (maintainer-confirmed names, "a names page"), 0055 (`names.json` shape; the room only
reads it), 0067 (pass 2 v2: the bible's speaker link, the `<HERO_NAME>` token), 0081 (character names may be
committed), 0083 (the page frame; a design step and mockup before code).
**Spec:** `docs/superpowers/specs/2026-12-04-names-page-design.md`, drafted in commits edf590a and 256b3d3 (role names
are not guarded), with the maintainer's decisions of 2026-12-05 below.

## Context
- A name reveal is a fact about a character for the whole game. Today it lives per chapter (`<chapter>/names.json`,
  `shown_from: {scene, order}`), and ch1's file was written by hand. The names page that 0053 and 0055 promised was
  never built.
- A reveal can sit hours later, in a chapter that is not captured yet. A per-chapter file cannot point there, the
  same reveal would be decided again in each chapter's file, and finding it means knowing a line's `order` number.
- Every table `speakerName` is guarded (`guarded_names`). Speakers whose "name" is a role the screen shows from the
  start ("Ferryman") are guarded too, so the bible cannot suggest "the ferryman" as a label (Task 13h: 29 of ch1's
  30 speakers had box = speaker).

## Decision
- **One game-wide record**, `<data>/names/names.json`, written only by the names page (atomic write, a
  corrections-log row and Undo per change). Per speaker: `speaker`, `box`, `forms`, `kind` (`name` or `role`),
  `known_from` (`{event, order}`, `null` for never, or `"unset"`), `decided_by` (`maintainer` or `migrated`).
- **Chapter views are generated.** Each captured chapter's `names.json` keeps its current shape, so pass 2, the
  listening room and the bible page read it unchanged. A reveal in a later chapter or never gives `shown_from: null`;
  in this chapter, the scene that holds the event; in an earlier chapter, the chapter's first scene at order 0. A
  chapter with an `"unset"` speaker who talks in it gets no view ("names not confirmed", 0055 item 3).
- **Roles are not guarded.** `kind: "role"` is proposed by the page and confirmed by the maintainer; proper names stay
  guarded until `known_from`. The guard is computed inside the readers (the review app and the worker), so chapter
  views gain an optional `roles` key that both readers exclude from the guard; a file without it reads as today
  (maintainer, 2026-12-05, the plan's choices).
- **Candidates, 2-3 for now** (maintainer, 2026-12-05): "someone says the name" (whole-word match on the name and its
  forms, the guards' matcher) and "their first line". "The box shows the name" waits for the script table's
  `speakerShown` field.
- **Chapters not captured yet** use event-id order, and the page labels those candidates "approximate" (maintainer,
  2026-12-05). Captured chapters use their confirmed borders.
- **Out of scope:** reveals by a sign or a menu (maintainer, 2026-12-05); per-chapter overrides; place names;
  automatic decisions.
- **The page uses the 0083 frame:** header with a progress pill and **Next undecided** as the primary action; a list
  with one row per speaker, the open row showing its candidates; a rail with To do (undecided, roles to confirm,
  migrated rows to check, problems), the chapter files' state, Undo, and folded help and settings.
- **Migration:** ch1's hand-written file becomes the first record, `decided_by: "migrated"`, listed under Check. This
  includes the 9 progress-dependent speakers, who keep their current values. A test checks that the regenerated ch1
  view equals today's file.
- **The maintainer's decisions** of 2026-12-05 ("yes to all") are recorded in spec section 12:
  - the default pick is "someone says the name", falling back to "their first line";
  - box and forms edits save with the decision, or with an accent Save on a decided row;
  - a shared form is red until marked "shared on purpose";
  - roles are proposed by a box-equals-speaker rule, with no word list;
  - a chapter captured later is re-ranked, and changed decisions move back to Check.

## Consequences
- A reveal is decided once and every captured chapter follows it. A moved reveal changes `names.json`'s hash, so the
  affected chapters' pass 2 output goes stale, as it should.
- The bible can suggest role labels ("the ferryman") because roles leave the guard list.
- Until `speakerShown` exists, a reveal that only shows in the text box (nobody says the name) needs the maintainer to
  pick "their first line" or a later line by hand.
- Uncaptured chapters' candidates may change order when the chapter is captured; those decisions go back to Check.
- The page reads only the script table contract (event id, order, text, speaker), so another game needs only an
  exporter.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One game-wide record, generated chapter views | Hand-written per-chapter files (0055 item 6) | A second file shape and a generator to test | Never for the record; the view shape can go when every reader takes the record |
| Keyed on the script table's event id and order | Keyed on fleet scenes and order | A mapping through borders for captured chapters | The table changes its ids |
| 2-3 candidates now (said aloud, first line) | Wait for `speakerShown` | Box-only reveals are picked by hand | The exporter writes `speakerShown` |
| Event-id order, labelled approximate, for uncaptured chapters | Decide only captured chapters | Some decisions may need a second look after capture | Event-id order proves wrong in a captured chapter |
| Each decision saved at once, with Undo | A batch Save button | A changes-then-save review moment | Undo proves not enough (a wrong decision ships to pass 2 before it is noticed) |
| Roles proposed by the page, confirmed by hand | Every speaker guarded; or roles inferred silently | A confirm click per role | The role proposal is right on two captured chapters in a row |
| Signs and menus out of scope | Rows for non-spoken reveals | Those reveals are picked from the nearest line | The table gains rows for signs or menus |

## Alternatives considered
- **Keep per-chapter files and build an editor for them:** the same reveal is decided in each chapter, and a reveal
  in an uncaptured chapter cannot be expressed.
- **Detect reveals automatically:** a wrong guess either leaks a name early (the thing the guard exists to stop) or
  hides it for hours. The page proposes; the maintainer decides.
- **Use the footage (OCR of the name box) to find reveals:** needs every chapter captured; the script table already
  covers the whole game.
