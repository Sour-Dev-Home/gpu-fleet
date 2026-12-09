# 0102. The queue flags a hand-made pass 2 whose scene changed after Use

**Status:** Accepted (maintainer, 2026-12-09)
**Date:** 2026-12-09
**Amends:** [0100](0100-scene-editor-and-hand-made-pass2.md) (its "a hand-made scene can go stale with no signal"
consequence; issue #202)

## Context

A hand-made `pass2.json` (ADR 0100) is never re-checked. Pass 2 skips the scene (run status `hand`) before it computes
the scene's key, and Use checks only that the draft's entry ids are today's. A later change to the scene's borders,
script lines or names reaches neither the file nor the queue.

Pass 2's own cache key (`fleet_worker.pass2.bundle.cache_key`) is the natural thing to compare, but the review app
cannot compute it: it hashes the model digest, the prompt version and its options, and the bible slice in the bundle.
The review app has no model and does not build the bundle. It can build what Use already checks against: the scene's
skeleton (`listen.blank_draft_v2`) and the checks a blank draft gets (`listen.checks_v2`).

## Decision

- **Use records the inputs.** The hand-made file gets `inputs_sha256`: the SHA-256 of canonical JSON of
  `{skeleton, firstLineAt, checks}` as the review app builds them at Use (`editor.inputs_sha256`). The skeleton
  holds every entry's id, type, shots, anchor and room, so the borders, the shots and the placed lines count through
  it. The checks hold the scene's script lines and the names (guarded, shown per entry, exact-case forms).
  `fits_chars` is left out: it comes from the speech rate, not the scene.
- **The queue compares.** On each queue load, a movie scene whose `pass2.json` is hand-made gets the item "Your
  hand-made pass 2 may be out of date." when today's hash differs. It links to `/scene/{scene}/edit` and comes first
  among the scene's pass 2 items, so the scene's one card opens the editor. Use again (on the same or a new draft)
  records today's hash and clears it; Stop using clears it (the file is no longer `pass2.json`).
- **No verdict without the facts.** No item when the file has no `inputs_sha256` (made before this ADR, or Used
  without the script table, which records `null`), when the app runs without `--table`, or when today's skeleton
  cannot be built (no `lines.json`, no shots).
- **Design rules (fleet-design):** no new kind; the item is a pass 2 card reason like the others (rule 10), the card
  keeps its one primary (rule 1), and the sentence states the fact, not what to do about it (rule 2).

## Consequences

- A rerun of segmentation, a border correction, a script-table update or a names change that touches a hand-made
  scene now shows on its card. The maintainer opens the editor, checks the texts, and Uses again.
- Files made before this ADR stay unflagged until they are Used again. ADR 0100 landed the same day, so few exist.
- The comparison runs in the review app only; the worker and its run log are unchanged.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Hash what the review app builds (skeleton and checks) | Pass 2's cache key | Bible changes do not count (a new stand-in or description is a false negative); the two hashes can never be compared | The review app builds the bundle, or the worker writes the inputs hash into its run log |
| The derived checks, not the names file's hash | `names.json`'s SHA-256 | A names change that alters no check here (a box label, a form of a guarded name) does not count | A hand-made text is found wrong after a names change the item missed |
| Count every skeleton change, including the config (`silent_min`, `snap_t`) | Only ids | A config change flags every hand-made scene it moves: false positives the maintainer clears by Use | The config changes often |
| Leave out the speech rate | Hash `fits_chars` too | An answer now over a smaller cap is not flagged here (the editor still shows it) | Caps start to matter for hand-made scenes |
| No item for an old file or without the table | An "unknown" item | Old files stay silent until Used again | Old files turn out to matter: add an "unknown" reason |
| Recompute per queue load | Cache by file mtimes | Each hand-made movie scene costs one context build (lines.json, names.json, a pass over the script table, the manifest): an estimated 10-50 ms each at ch1's sizes (not yet measured), so 20 hand-made scenes add under a second | Hand-made scenes reach the hundreds or the queue feels slow |

False positives: a config change, a line moved by a few milliseconds, a names change on a speaker of this scene that
changes no text. False negatives: a bible change, a box label, a change while the app runs without `--table`, and
every file made before this ADR.

## Alternatives considered

- **Share `cache_key` with the worker.** Rejected: it needs the model digest and the bundle; making the review app
  build the bundle would duplicate the worker's chapter loader for one flag.
- **Have the worker report staleness.** Pass 2 could compute the key for a hand-made scene and log it. Rejected for
  now: the worker never compares against what the hand file was made against, and the maintainer reads the queue, not
  the run log.
- **Refuse a stale file** (treat it as absent so pass 2 runs again). Rejected: it throws away hand work for changes
  that often leave the texts right.
