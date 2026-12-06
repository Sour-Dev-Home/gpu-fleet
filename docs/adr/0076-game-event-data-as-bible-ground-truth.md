# 0076. Check the game's event data for who is on stage, and use it if it is there

**Status:** Accepted (the maintainer, 2026-12-05). Decision 1 is an investigation; decisions 2-3 apply only to what it finds. Decisions 4-5 (the amendment) apply as written.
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

## Result of decision 1 (2026-12-05)
Read from `e01_008_001.EVT` (ch1-s008, Russell's scene) with the mod's archive reader, after the mod's own findings
(`docs/findings/event-and-scene-data-static.md` in the accessibility mod: objects of `0x510` bytes, count and offset
at header `+0x30`/`+0x34`).
- **Actors: yes.** Objects of type `0x01000101` carry a resource id equal to the script table's `speakerId`. Here:
  1 (protagonist), 11 (Gallica), 81 (Russell, all 7 of his lines), 80 (Old Hermitess, her 1 line). The mod found the
  same match in `e01_004_001` and `e01_007_001`. One more object of type `0x00040101` (resource 9) matches no
  speaker; whether it is a non-speaking character is `[NEEDS VERIFICATION]`.
- **Camera target: not as a reference.** `CSD_` (camera set) data is a flag word and world-space floats; no field
  holds an object id. A target could be derived from geometry (the camera's look direction against the actors'
  `MSD_` positions), which is a separate investigation, not part of this decision.
- **Coverage:** only in-engine events have an EVT; movies have none. Of ch1's scenes, 3 are EVT events
  (`e01_004_001`, `e01_007_001`, `e01_008_001`).

So decision 2's actor half applies: a speaker absent from a scene's EVT actors loses that scene's candidates, and
the describe step gets the actor count (and speaker ids) of the scene. For ch1 it removes nothing (every speaker is
on stage in their own event), but it tells the model a speaker IS present: Russell (picked nowhere by both models)
is on stage in ch1-s008. The camera half is open, pending the geometry investigation.

## Camera geometry investigation (2026-12-05)
The camera half was investigated from the bytes (no exe decompiling needed), checked against ch1-s008 and ch1-s002.
- **Enabled flag:** the command header's word at `+0x0C` is 1 for a disabled command. Counting only enabled `CSD_`
  gives exactly the video's shots (ch1-s008: frames 0, 90, 130, 165 = shots 1-4, each within 0.1 s of the cut).
- **`CSD_` data:** `+0x00` flags; `+0x04..0C` camera position (Y up); `+0x10` yaw and `+0x14` pitch in degrees;
  `+0x1C` vertical FOV; `+0x20` focal length; `+0x24` sensor height 24 (FOV = 2·atan(12/focal) in 36 of 42).
  `CMD_` (camera move) holds the end pose at the same offsets. Flag meanings, depth-of-field fields: unverified.
- **Actor positions:** `MSD_` data `+0x00..08` (position) and `+0x0C..14` (rotation); they hold until the next
  enabled `MSD_`. `MRgs` shows or hides an actor (likely). Type `0x00040101` is a character model too.
- **Result:** projecting the actors into each enabled camera matched the named actors in 11 of 13 shots (2 partial,
  both with walking actors); the speaking actors were right in every shot; screen side about 85%.
- **Limits:** actor heights are guessed per model; walking (root motion) and occlusion are not modelled; field crowds
  are not in the EVT; one enabled camera in `e01_007_001` never appears on screen (unexplained).

So the camera half applies as a **prior, not a filter**: per shot, EVT actors projected in frame become "likely
visible" (edge cases "possibly visible") hints for the bible, never a complete list and never a reason to rule out a
walking actor. Before relying on it beyond ch1, check a few more scenes.

## Implementation (2026-12-05): prompt `bible-sf3`
Built, not yet run on ch1. Code: `pass2/evt.py` (reader, projection, per-shot visibility), `cast.py` (drop a speaker's
candidates in an EVT scene that lacks them), `speaker_bible.py` (staging hints, glossary), `cli.py bible`.
- **Where the EVTs come from:** `fleet-pass2 bible --evt-dir DIR`, a folder of `.EVT` files extracted with the mod's
  tool (searched recursively, any letter case); each chapter scene of kind `evt` is matched by its `event` name
  (`e01_008_001` -> `e01_008_001.EVT`). A scene with no file (a movie, or not extracted) is unchanged; a file that is
  not an event file stops the run before any model call. Extracted files are game data: keep the folder git-ignored
  and delete it afterwards. Rejected: reading the game's archive from the worker (a second dependency on the mod's
  tooling and the game's install) and a chapter-level manifest of event paths (one more file to keep in step).
- **The cast rule:** a speaker whose script `speakerId` is not among an EVT scene's person models loses that scene's
  candidates. A speaker with no id, or one the EVTs would remove from every scene, keeps all candidates: a wrong or
  partial EVT never deletes a cast member.
- **The model sees ids only:** per candidate a `staging` object (`on_stage`, `likely`, `possible` as `spk-NN`, and
  `other_actors`, a count of placed models that are not chapter speakers). The prompt calls them hints from the
  game's staging, not a complete list.
- **Visibility levels:** `likely` is at least 3 of 11 height samples inside a 16:9 frame with the median one inside
  85% of the half-width; `possible` is any fewer, or nearer the edge. Heights per resource are guesses (a small
  table with a default). A shot takes the best level over the cameras that begin in it, so a shot whose camera
  pans a speaker out of frame still lists them as `possible`.
- **Limits kept:** aligning `Msg_` k to the k-th heard line breaks if a spoken line went unheard; walking actors,
  occlusion and crowds are not modelled; only ch1's three EVT scenes were checked.

## Amendment (2026-12-05): look-alike groups and a lore glossary
Reviewing ch1, the maintainer found Russell is one of a race whose members share a look (small, large bat-like
white ears, wings they glide with), and several appear. Pass 1 called his ears "wings" and him a "creature", not a
person, so the bible step never matched him; any description built on the shared look fits every member of the race.

4. **A lore glossary as input.** A short, maintainer-written file per game on D: (game-derived text, ADR 0067's data
   class, never committed) lists groups whose members look alike and what they share, with words that keep
   pass 1 and the bible from misreading them (here: the ears are ears, the wings may be folded, they are people).
   Pass 1 and the bible step get the relevant entries; names stay out (each group is an id with a plain description).
5. **The look-alike rule.** When a speaker belongs to a group, the bible prompt asks for what is unique to them
   (clothing, accessories, colouring) and the label must name one such detail, not the group's shared traits.
   The proposed copy check (a description closer to another speaker's than to the person picked; not built yet,
   awaiting the maintainer) would also catch two members described alike.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A glossary on D: built from a fan wiki page the maintainer supplies, paraphrased to visible traits, and checked by the maintainer (the maintainer's choice, 2026-12-05; the wiki refuses automated fetching) | Hand-writing every entry; fetching the wiki automatically | A wiki can be wrong or spoil the story, so only looks go in, never member lists | A trait in the glossary disagrees with the frames |
| Group traits as hints, labels from unique details | Labels from the group's look | A label can need a detail the models misread (ch1: a "key pendant" the maintainer could not see) | Never: the reviewer checks labels |
