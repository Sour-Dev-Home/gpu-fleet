# 0054. A listening room in fleet-review: a scene's recording plus the mod's speech, simulated from a cited player model

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Builds on:** [0046](0046-local-review-app-and-corrections-log.md), [0047](0047-review-app-look-demo-and-browser-check.md),
[0051](0051-chapter-view-and-script-table-contract.md), [0053](0053-pass2-scene-summary-and-line-descriptions.md).
Mod side: metaphor-accessibility ADR 0027, ADR 0031 (Proposed), #1326, #809, #1408.
Design: `docs/superpowers/specs/2026-12-03-listening-room-design.md`.

## Context
Pass 2's text has to fit around voices and text boxes, and pass 2 has several provisional numbers: the caps, T, the
gap margin and the speech rate. The mod's playback rules are still a proposal (its ADR 0031), and none of them is
built. The maintainer has no save for each cutscene, so hearing a description in the game means building it first
and finding the scene. Pass 2 is about to run for the first time.

## Decision
- **A new page, `/scene/{id}/listen`.** It plays the scene's existing preview clip, with its game audio, and speaks
  what the mod would say, through the browser's speech API at the maintainer's voice and rate.
- **Behaviour comes from `player-model.json`.** Each value cites the mod ADR, issue or file it comes from, and
  undecided values are switches. The 2026-12-03 values were checked by the Metaphor session:
  - the line reading: the name on a voiced line, the full text on an unvoiced one;
  - F reads the description, and a second press repeats it;
  - A cuts all speech, and the next box's speech replaces it;
  - a closing box cuts only the line reading;
  - movie gap text plays at `at`.
- **Two pacing modes:** as recorded, and wait at boxes.
- **An overlap strip** shows voice spans, speech spans and cut-off speech.
- **Editing:** an entries panel edits a hand draft (`pass2-draft.json`) or pass 2's output through the corrections
  log, with pass 2's validation. A T slider previews the join.
- **The speech rate is measured** and written to `speech-rate.json`, which pass 2's gap check reads.
- **Built before pass 2's first run,** so the numbers are tuned by ear on hand text first.
- **Not a replacement for testing in the game:** one by-ear check per chapter in the game stays.

## Consequences
- The maintainer can hear any scene in seconds without the game, and can try the mod's undecided choices before
  the mod builds them. Preferences go to the Metaphor session as proposals.
- The player model is a second copy of the mod's rules. Its sources make drift visible, not impossible.
- Box close times aren't in the recording, so window-close cuts are a worst-case estimate.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Browser speech, measured | NVDA via its DLL; pre-rendered WAVs | Exact voice fidelity | A sample disagrees with the game |
| A cited player model with switches | Hard-coded rules; read the mod repo's file | A copy that can drift | The mod's rules change often |
| The next line's start as the close time | Marking closes by hand | Close cuts are estimates | Precise closes are needed |
| A hand draft file | Writing `pass2.json` directly | One more file type | - |
| Built before pass 2 | Built with or after pass 2 | About a day before pass 2 runs | - |

## Alternatives considered
- **Rendered preview videos (speech mixed into an MP4):** shareable, but static and slow to iterate, and the footage
  can't leave the machine. Rejected for now.
- **Testing only in the game:** the most accurate, but it needs the mod's playback built and a save per scene.
  It stays as the final check, one per chapter.
