# 0076. Check the game's event data for who is on stage, and use it if it is there

**Status:** Proposed (an investigation first; the decision below applies only if it finds the data)
**Date:** 2026-12-04
**Builds on:** [0072](0072-speaker-first-story-bible.md).

## Context
The bible infers who is in a shot from pictures and pass 1's text. The mod already decompiles the game's script into
the script table. A game's event scripts often also name the character models placed in a scene: who is on stage,
sometimes who the camera targets. If Metaphor's do, that is ground truth for "could this speaker be in this shot",
at no model cost.

## Decision
1. **Investigate (about 15 minutes):** read one ch1 event's decompiled script and its model or actor references.
   Record whether it lists the actors present, the camera target, or neither.
2. **If actors are listed:** the cast step drops candidate shots of a scene where the speaker is not on stage, and the
   describe step gets that scene's actor list (as speaker ids, never names). **If the camera target is listed:** a
   line whose camera target is its speaker becomes a near-certain pick, and the model only describes.
3. **If neither:** this ADR is marked Rejected with what the data holds, so nobody looks again.

## Consequences
- Game data stays derived text on the maintainer's machine (ADR 0067's data class). Only ids reach the model.
- It ties the bible to Metaphor's event format. Another game would need its own reader, or none.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Investigate before deciding | Assume the data exists and build | A small delay | Never |
| Use actor lists as a filter and a hint | Use them as the only answer | Actors listed but off camera still need the model | The camera target turns out to be reliable |

## Alternatives considered
- **Read the game's memory at runtime** while playing: more data, but the capture stays video-only (ADR 0067).
