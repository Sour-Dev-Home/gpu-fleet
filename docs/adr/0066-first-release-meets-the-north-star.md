# 0066. The first release meets the north star, checked against a fixed bar

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04

## Context
The north star for the mod's story-scene audio description is written in
[docs/research/2026-12-04-ideal-blind-player-experience.md](../research/2026-12-04-ideal-blind-player-experience.md):
the player follows the story as well as a sighted player, at the pace of the voices, and never has to choose between
hearing a line and hearing what happened. On 2026-12-04 the maintainer decided to "aim for gold on first release",
with no release until the ideal is met, and to wait for the mod's answer on holding a box before choosing
the default. The mod answered the same day (build 548ddc95): holding the next box is possible with work (about one
PR: withhold A through the input hook `InputFrame` already uses for F2, gated on "a box is open and a description is
playing"; nothing built), with auto-advance or timed boxes unknown; pausing a movie is possible with work (the
Skip? menu's pause call, read statically, untried); waiting before line 1 is unknown (mod#1424); the #1408 name rule
is behind a testing setting; F during a choice is blocked by mod ADR 0031's rule, not by technique. "Ideal" with no fixed definition moves with every listen, so this ADR fixes the bar.

## Decision
The first public release of the description data ships when every item below holds on the reference scenes (mod
issue #1025 item 6, 5-10 scenes covering each scene type) and blind testers confirm it in a private alpha.

**Every scene**
- Nothing automatic is spoken over a voiced line.
- No scaffolding is ever spoken (IDs, placeholders, "line N"); a guard test checks the spoken text.
- Descriptions do not repeat what the dialogue or on-screen text already says; pass 2 reads the dialogue as input
  and never copies it (the 6-word check stays).
- Every description is tagged `essential` or `detail`; essential means a player who misses it loses the story.
- A wrong description is a release blocker; accuracy is sampled in the review queue (ADR 0046) on the reference set.
- Speaker names follow mod#1408: first time per speaker in a voiced scene, on change when unvoiced.
- History: the player can step back through the scene's descriptions; F repeats the current one.
- Verbosity: off / essential / every description / full, default essential.

**In-engine dialogue**
- A short orientation plays before the first voice (mod#1424).
- Essential descriptions play by themselves while the game holds the box before the next voice (the mod withholds A
  while a description plays; a second A skips). Boxes that advance on their own are held too, or re-decided. Detail descriptions are announced by the cue and read with F.
- Box timing comes from the footage (ADR 0065), not from the voice alignment.

**Movies**
- A scene card before playback; short descriptions in the silences; the movie pauses for essential text that does
  not fit (mod#1356); a recap on F after.

**No-dialogue stretches**
- Descriptions are paced by the shots, not collapsed into one summary.

**Choices**
- The context needed to choose is spoken before the options, and F repeats it.

**Continuity**
- A chapter-wide story bible: a character or place is described fully the first time, briefly after; names only
  once the game reveals them.

**Validation**
- A private alpha with blind testers who own the game, playing in game with the shipped data (footage never leaves
  the maintainer's backends). Release needs their sign-off on the defaults (on-demand vs essential-automatic,
  verbosity, voice).

If the mod cannot hold a box, pause a movie or speak before line 1, the matching item is re-decided in a new ADR
before release, not dropped silently.

## Consequences
- Pass 2 v2 (dialogue input, importance tag, story bible, orientation, choice context, shot-paced silences, movie
  cards and recaps) is on the critical path and starts first.
- The box detector (ADR 0065) moves from "after pass 2" to "required before release".
- The listening room simulates this bar, not today's mod, so the maintainer hears the target before the mod has it.
- Release dates follow the bar; nothing is published early.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Release only when the fixed bar is met | Ship the current baseline (summary, cue, F) and improve | Months without any public release or public feedback | The private alpha shows a baseline would already serve players well |
| A written, per-scene-type checklist | "Ideal" judged by ear at release time | Flexibility to add ideas late without a new ADR | A tester finds a need the bar misses: add it by ADR |
| Private alpha with blind testers as the gate | Maintainer's ear only | Time to recruit and run it | Testers can't be found within a reasonable time |
| Essential-automatic as the target default | On-demand only | Player control over every description | Blind testers prefer on-demand |
