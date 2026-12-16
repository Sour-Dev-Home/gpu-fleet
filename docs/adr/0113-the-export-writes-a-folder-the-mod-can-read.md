# 0113. The export writes a folder the mod can read

**Status:** Proposed
**Date:** 2026-12-16
**Amends:** [0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) (the mod's copy of a scene card)

## Context
Chapter 1's first full export (8 scenes) could not play in the mod, which reads
`data/scene-cards/<message file>/scene-card.json` (its ADR 0027):
- We wrote our scene id (`ch1-s002`); the mod looks a card up by the game's message file (`e01_007_001`). No scene matched.
- We call a movie's described moment `silent`; the mod plays only `cue` entries. 64 of them would have been ignored.

Both sides had `scene-card-v2` in their docs. Nobody had read an exported file with the other side's reader.

## Decision
1. The export also writes `<chapter>/scene-cards/<event>/scene-card.json`, one folder to copy into the mod's `data`.
   `scene` is the game's event name, and in a movie `silent` becomes `cue`. Everything else is the same.
2. `<scene>/scene-card.json` stays as the review's own record, with our ids.
3. A scene with no usable event name gets no card for the mod, and neither do two scenes of one event, which would
   overwrite each other. The export and the Export step say so.
4. The Export step is done only when both files are current, so a chapter exported before this asks to be exported again.

A movie cue's `at` counts from the start of our cut, which a person set by eye. The mod compares it with the movie
file's own clock, by its own reading from the first frame, so a cut that starts late shifts every cue. Neither is proven in
the game: `[NEEDS VERIFICATION]`. The fix needs one offset per movie, which the mod could log at each subtitle. An in-engine
`silent` entry stays `silent`: the mod ignores it (its ADR 0031), and folding it into the box before would tell the player
too early.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| We write the mod's names | The mod learns our ids and `silent` | A second file per scene | Another game's player reads the cards |
| A separate folder | Change `<scene>/scene-card.json` itself | The two files can differ in date, so the step checks both | Nothing reads our own copy |
| Refuse two scenes of one event | Join their entries | Such a scene has no descriptions until it is merged | A real chapter needs it |
