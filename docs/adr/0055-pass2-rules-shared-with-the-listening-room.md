# 0055. Pass 2's rules live in fleet-review first, pinned by shared golden cases; the room's open readings of the spec

**Status:** Accepted (the maintainer, 2026-12-05)
**Date:** 2026-12-03
**Builds on:** [0053](0053-pass2-scene-summary-and-line-descriptions.md), [0054](0054-listening-room.md).
Plan: `docs/superpowers/plans/2026-12-03-listening-room.md`.

**Amendment, 2026-12-04 (maintainer, after listening on real footage; PR #123; still Proposed):**
1. **Wait at boxes is the default pacing** in the room (as recorded stays selectable).
2. **A box's description plays before the box.** New player-model switch `description_placement`, decided "before the
   box", choices "before the box", "reading pause" (the description right after the previous voice, the earlier
   behaviour), "after the box". Before the box: A on box N-1 holds, speaks box N's description (after its cue), and box
   N opens when it ends; a second A cuts it and opens the box. After the box: A on box N speaks N's description, then
   opens N+1. As recorded, the video pauses at the next line's start (less the 0.3 s lead) until the description ends;
   the first box's description plays before line 1. Nothing automatic is spoken over a voice; A still cuts all speech.
   `listen-plan.js` (`schedule`, `speechOf`, `holdOnA`) carries all three so the estimate and the room agree; the
   estimate stops its clock while a held description plays, as the room does. A description plays once per pass.
2a. **Later the same day, the maintainer decided descriptions are on demand by default** ("on demand (F)", now the
   switch's value; still decided). The player holds at the end of a box's dialogue and presses F to hear its
   description; a second F repeats it; A just advances, with no hold, so nothing depends on PressWait for the default.
   In an in-engine scene no description or gap text is scheduled; the cue still plays as a box with a description
   opens (the summary keeps its own switches). The three placements above stay as choices for comparison, and the
   room page offers the switch for this visit only (not saved). Trade-off: the player hears a description only if they
   ask, so a description that matters is missed by a player who never presses F; in return nothing is spoken over a
   voice or holds a press, and the mod needs no new hook.
2b. **The summary plays before line 1, and the video waits for it** (maintainer, 2026-12-04, after a listen of a
   real scene: `summary_when` is "before line 1", now decided). After line 1's voice it cut into the first box, because
   the recording's voice end can be a pause inside the box. It is the scene's orientation that ADR 0066 asks for
   before the first voice. The room holds the video while it is said, as the mod would wait before line 1 (mod#1424,
   unverified); "after line 1's voice" stays a choice. Trade-off: every in-engine scene starts with a wait the length
   of its summary, and the default depends on a mod hook nobody has tried; if the mod cannot wait there, ADR 0066's
   "orientation before the first voice" is re-decided and this with it. It starts `summary_delay_s` (0.5 s, tuned by
   ear) into the scene, so the fade from black ends first and a player with some sight sees the scene; never after
   line 1's start. Trade-off: half a second more of silence at each scene's start.
3. **No names.json, no names:** the room reads nothing for a line with no speaker (it said "line N"); the cue stays.
3a. **Speaker names follow the mod (mod#1408; maintainer, 2026-12-04, #123).** In a voiced scene the room names each
   speaker the first time they talk in the scene and never again; in an unvoiced scene it names the speaker only when
   the speaker changes. A box closing between lines is not a speaker change. `name_once_per_scene` is now the decided
   rule; "name at every box" (`voiced_name_every_box`, earlier decided) is an undecided switch kept for comparison.
   Trade-off: a listener who joins mid-scene (a seek past the first box) misses a name they would have heard at
   every box; the room forgets the names on a seek back before the first box, as before.
4. **Unverified:** holding A depends on the mod's PressWait hook (mod issue #1413). The room page says so.
Trade-offs: before the box matches what the maintainer heard as natural (no description starting inside an open box),
but it needs the mod to hold a press, which may not be possible; the room cannot prove it. Reading pause needs no hold
but lets a description overlap the next box's voice. After the box delays the next box by a description the player may
not want.

## Context
The listening room (ADR 0054) is built before pass 2 (ADR 0053), but it needs pass 2's join, caps, name check and
script-run check now: a hand draft must pass the checks pass 2's output will pass, and the T slider must move shots
the way pass 2 will. Pass 2 runs in the worker package, which cannot import fleet-review. Building the room also met
gaps between the two specs and the code.

## Decision
- **One rules module, two languages, one set of cases.** `review/src/fleet_review/pass2rules.py` holds the join, the
  gap check, the names and the text validation; `static/pass2join.js` holds the join for the T slider. Both are pinned
  to the golden files in `review/tests/golden/pass2/`. Pass 2 copies the rules and pins its copy to the same files.
  The room provides no shared Python module to pass 2: the golden files are the only link.
- **The shared contract** (pass 2's plan, "Prerequisites", finds exactly this):
  1. **Config keys.** `review/src/fleet_review/pass2-config.json` is a flat object with exactly `snap_t` 1.0,
     `summary_brief_cap` 120, `summary_full_cap` 400, `line_brief_cap` 120, `line_full_cap` 200, `gap_margin` 0.5,
     `fallback_cps` 15.0, `low_score` 0.6, `near_boundary` 0.25, `script_run_words` 6, `summary_before_line1` false.
     `<data>/review/pass2-config.json` holds a subset of the same keys; the room writes only `snap_t` ("Save T",
     `POST /api/pass2-config` with `{snap_t}`). Both copies refuse an unknown key in either file; the package file is
     never written at run time.
  2. **Golden files:** `review/tests/golden/pass2/`, one case per file, `join-<name>.json` and
     `validate-<name>.json`.
  3. **Join files:** `{config, kind, scene: {start, end}, lines: [{event, order, t, end, score, label, occurrence}],
     shots: [{shot, start}], expect: {summary: [shot...], groups: [{key, shots, at, gap}], firstLineAt, flags:
     [kind...]}}`. Flag reasons are the room's words, tested by the room only.
  4. **`occurrence` is an input to the join, never computed in it:** 1 plus the number of earlier lines in the same
     event with the same label among the lines the recording played (`lines.json`'s matched lines). Unplaced rows
     (untaken branches, unvoiced lines, any row without a time) get no occurrence. Every line entry carries `order`
     (table order) as well, so the mod can fall back to it. Decided 2026-12-03 with the Metaphor session's facts.
  5. **Validation files:** `{config, groups, shown, guarded, script, doc, expect: [{path, code}]}`, `doc` in pass 2's
     answer shape. The room's validator returns pass 2's paths and codes with its own sentences alongside.
  6. **Names:** `<chapter>/names.json` is `{chapter, speakers: [{speaker, box, forms, shown_from: {scene, order} |
     null}]}`, written by pass 2's names page; the room only reads it. Names come only from `names.json`, never the
     table (the box showed "Masked Stranger" where the table says "Lead"): the room says what the box shows,
     the name from `shown_from` on, `box` before it. When the file is absent nobody is shown, so every guarded name
     is refused. Guarded names are the chapter's table `speakerName`s plus every speaker and form in `names.json`
     (the scene card holds appearances, not names).
  7. **Edits of `pass2.json`** go to the corrections log (target `pass2`) with `based_on` = the SHA-256 of the
     `pass2.json` file's bytes (not canonical JSON). An edit made on another `pass2.json` stays in the log but is not
     shown.
  8. **The room's `pass2.json` reader** also allows `names_sha256` and `producer`.
- **Edits:** a hand draft is written atomically and may hold empty texts; pass 2's output is never written.
- **Readings of the specs:**
  - F's second press repeats the same text; "which text F reads first" is brief, full or brief then full.
  - `lines.json` lists heard lines only, so an unvoiced line has no time: it is unplaced, and its click reads the
    speaker and the full line.
  - The line reading and the cue sit on the voice by design and are exempt from the overlap warning.
  - "Wait at boxes" applies to in-engine scenes; movies have no boxes and play as recorded.
  - Without `--table`, unplaced lines are the missing orders, their text unknown, and Save explains that the
    script-run check needs the table.
  - The room's join assigns a shot by time order. The golden files pin only cases both copies must agree on, except
    `join-evt-table-order.json`, which records the room's time-order reading for pass 2 to confirm or overturn.
  - The join's time-order check includes lines that own no shots, so pass 2's copy must do the same.
  - The time-order check compares neighbouring table rows. Any line out of time order makes some neighbouring pair
    descend, so the join-low flag is always raised, but its reasons may not name every out-of-order pair.
  - The script-run check counts runs across script line ends: the script is one word stream, so a 6-word run may
    span two script lines. The word split removes the straight apostrophe and the curly ones (U+2018, U+2019) so they
    join their word, and Unicode letters stay in the word. The golden cases `validate-script-run-across-lines.json`,
    `validate-straight-apostrophe.json`, `validate-curly-apostrophe.json` and
    `validate-accented-word-is-one-word.json` pin this.
  - The player model's `nothing_automatic_over_voice` is not a switch the room reads: the schedule obeys it by
    construction.
  - Clip start (ADR 0056, merged after the plan was written): the room plays the scene's existing preview clip, which
    the chapter proxy cuts from the scene start snapped down to the keyframe grid. Clip time = source seconds -
    `clip_start`; pass 2's join still uses the scene start.

## Consequences
- Pass 2's first plan starts from tested rules and cases; the risk is drift between the copies, which the golden
  files make visible in both packages' tests.
- The room can be used on hand text before any model runs.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Rules in fleet-review, copied by pass 2, pinned by golden files | A shared package both import | One copy to keep in step | A third user of the rules appears |
| The join in JS too, for the T slider | A server round trip per slider move | A second implementation | The join grows beyond a page |
| A local T override file | Writing the package's config at run time | One more file | Pass 2 has its own settings store |
| Nobody named until `names.json` exists | Trusting the table's names | Drafts can't name anyone before the names page exists, and the room says no speaker names | Pass 2's names page ships |
| Pass 2's config keys, paths and codes in the room | The room's first names (`T`, nested caps, sentences only) | Shorter names in the room's code | Never: renaming a shared key means both copies and every data file |
| One case per golden file | One file of many cases | More files to list | Never: a failing file names its case in both packages |
| `occurrence` counted among the played lines, passed into the join | Counting every table row of the label (pass 2 plan's Deviation 2), or counting inside the join | An unvoiced box the game showed does not count | The mod's own count is verified against a recording |
| `based_on` = the hash of `pass2.json`'s bytes | Canonical JSON | A rewrite with the same content but other formatting counts as a new run | Never for pass 2: it writes the file once per run |

## Alternatives considered
- **Waiting for pass 2 to own the rules:** the room would ship without validation, and hand drafts could fail pass 2's
  checks later. Rejected.
