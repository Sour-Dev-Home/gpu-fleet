# Leftover clips: every second of a chapter is a scene or skipped on purpose

**Date:** 2026-12-07 · **ADR:** [0090](../../adr/0090-leftover-clips-cover-the-whole-chapter.md) (Proposed) ·
**Builds on:** ADR 0046 (review app and corrections log), 0048 (segmenter), 0050 (staleness from border fields),
0052 (confirmed borders to pass 1), 0069 (job queue items), 0083 (the page frame)

**Approved by the maintainer, 2026-12-07:**
1. **Leftover:** any stretch of a chapter's video covered by no scene that is 2 s or longer. Shorter stretches are
   ignored. **Spec approved as written, 2026-12-07:** the chapter runs from its earliest to its latest border, so only
   stretches between scenes are found (not before the first or after the last; recording the segmenter's span is the
   rejected alternative). Every detail of that version, and the ones added for decision 6 below, is
   marked "(approved 2026-12-07)". **Mockups approved 2026-12-07.**
2. **Live:** the review app computes leftovers from the current borders (confirmed borders plus corrections) whenever
   a page is built. A leftover is in the queue as soon as the save that made it lands, with no segmenter re-run. A
   leftover clip becomes a real scene with a new id when it is confirmed, in the blank-scene shape (no event) that
   the segmenter already reads (`_known`).
3. **Starting borders:** a leftover clip starts at exactly the leftover's edges. The reviewer trims it with the same
   sliders; anything trimmed off comes back as a smaller leftover. This is the loop.
4. **Nothing to describe here:** a button on a leftover clip records the stretch as skipped (loading screens, menus).
   It does not come back, and it can be undone like any correction.
5. **Done:** the chapter view shows coverage ("covered 98% · 2 leftovers (41 s)") and the queue's border count
   includes leftovers. A chapter is done when no leftovers remain: every stretch is a confirmed scene or skipped.
6. **Five choices (decided 2026-12-07, later the same day):** a leftover offers **Add to the scene before** (the
   previous scene's end moves to the leftover's end), **Add to the scene after** (the next scene's start moves back to
   the leftover's start), **Make it a scene**, **Nothing to describe here**, and, on the queue card only, **Skip for
   now** (ADR 0092: the card goes to the end of its stage; nothing is written). Wherever a leftover is decided (the
   queue card or the leftover page) it shows what the decision needs: a player over the leftover plus about 2 s on
   each side, one line about each neighbour scene, and whether the leftover holds spoken lines (from the script
   table). Nothing is pre-selected, the result comes after the click as a toast with Undo, no text explains what a
   button will do, and nothing else is shown.

7. **A joined scene is described again (decided 2026-12-07):** when a leftover is joined to a neighbour that already
   has pass 1 output, that scene goes back to the queue's **Describe** stage, because its descriptions do not cover
   the added seconds (see "Adding to a neighbour").

Every other detail below is marked **(approved 2026-12-07)**.

**Design step before code:** this changes three pages (scene borders, chapter view, queue). The mockups in the design
system (ADR 0083) were approved 2026-12-07; the implementation plan comes next.

## Why
The borders page moves one existing scene's start and end (`save_borders` in `review/src/fleet_review/app.py`).
Shortening a scene frees time that no scene covers. Only scenes in `borders.confirmed.json` are cut and described
(`cut_chapter` in `segmenter/src/fleet_segment/cutting.py`; the pass 1 runner exports first), so that time gets no
descriptions, and nothing on any page says so. A segmenter re-run places scenes only for script-table events
(`run` in `segmenter/src/fleet_segment/pipeline.py`), so it never fills the hole either. The maintainer has already
shortened one ch1 scene this way.

The maintainer's goal: "ideally i just run through the queue, and another pass generates the leftover clips and i do
another pass until all are done."

## Goals
1. Uncovered time shows up in the queue the moment it exists, and nowhere else needs to be checked.
2. One pass through the queue either adds a leftover to a neighbour scene, turns it into a scene, skips it, or trims
   it into smaller leftovers.
3. A confirmed leftover scene goes through export, `fleet-segment shots` and the pass 1 runner like any scene.
4. The chapter view says how much of the chapter is covered and when it is done.

## Non-goals
- **Splitting a scene** ("Split here"). Rejected in ADR 0090; a leftover is only uncovered time.
- **Pass 2 for leftover scenes.** They have no script event and no lines; pass 2 and the listening room keep requiring
  `evt` or `movie` (`listen.py`). A follow-up decides whether gameplay stretches get a pass 2 of their own.
- **Detecting cuts inside a leftover.** Its slider ticks come from what the app already has (see The leftover page).
- **Footage outside the segmenter's scenes,** for example a prologue before the first scene the segmenter placed (see
  Computing leftovers, extent).

## Terms
- **Leftover:** a computed stretch, never stored. It has no scene id, only a chapter and two times.
- **Leftover scene:** what a leftover becomes when confirmed: a real scene, kind `leftover`, id `<chapter>-x<NNN>`.
- **Skipped stretch:** what a leftover becomes after "Nothing to describe here". Not a scene.
- **Joined leftover:** one added to the scene before or after it. It leaves no stretch of its own: the neighbour's
  border moved over it.
- The pages say "leftover", never "gap": the listening room already has a "movie gap" legend (`pages.py`, the speech
  strip), which means a silence inside a movie. **(approved 2026-12-07)**

## Computing leftovers
A pure function in a new `review/src/fleet_review/leftovers.py`, called from `state()` in `app.py` and from the chapter
API, so the queue, the chapter view and the leftover page always agree.

**Which borders count. (approved 2026-12-07)** Every scene of the chapter covers its *shown* borders,
`SceneView.start.value` .. `SceneView.end.value`, whatever its state: machine, proposed, corrected, stale (which shows
the machine value) or in conflict. Unreviewed scenes count as covering: they are in the queue already, and if their
review shortens them the freed time appears then. Leftover scenes count like any scene; skipped stretches count as
covered. Covered intervals are merged (overlaps are the conflict check's job, not this one), and what remains between
them, inside the chapter's extent, is the candidate list.

**The chapter's extent. (approved 2026-12-07)** From the earliest to the latest of: every scene's
machine borders in `borders.json`, and every shown border. The review app does not know the video's length
(`borders.json` has no duration, and the segmenter's `--from`/`--max-hours` mean one longplay file can hold several
chapters), and the stretch before the segmenter's first scene may be the previous chapter. With this extent, a first
or last scene that was shortened leaves a leftover at the chapter's edge (decision 1), and another chapter's footage
never does. Recording the segmenter's searched span in `borders.json` and using it instead is the alternative
(ADR 0090, Trade-offs).

**The 2 s rule and rounding. (approved 2026-12-07)** Borders are saved rounded to 1 ms
(`save_borders`). A candidate is a leftover when `end - start >= 2.0 - EPS` (`EPS` = 0.0005, as in `state.py`); 1.999 s
is ignored, 2.000 s is listed. A leftover's edges are its neighbours' exact borders, not snapped to the 0.5 s preview
keyframe grid (`media.snap`): snapping would leave slivers or overlap a neighbour. Only the preview window is snapped,
as on the scene page.

**Example (invented):** ch1-s004 shows 380.000-412.500 and ch1-s005 shows 453.500-501.000: one leftover,
412.500-453.500 (41.0 s), "after ch1-s004, before ch1-s005". A 1.2 s hole between ch1-s005 and ch1-s006 is ignored.

## Leftover addresses and scene ids
**A leftover's address. (approved 2026-12-07)** `/leftover/<chapter>/<start>-<end>` with 3-decimal
seconds, for example `/leftover/ch1/412.500-453.500`. It has no id because it is not stored. If the address no longer
matches a current leftover (a neighbour moved meanwhile), the page says "This stretch changed" and links the leftovers
and scenes that overlap it now; it never saves against an old stretch.

**A leftover scene's id. (approved 2026-12-07)** `<chapter>-x<NNN>` (for example `ch1-x001`), its own
counter per chapter: one more than the highest `x` id in any `leftover` row of `corrections.db`, reverted rows
included, so an id is never handed out twice. The segmenter's `assign_ids` (`borders.py`) only counts ids that
fully match `<chapter>-s\d{3}`, so it can never hand out an `x` id, and the review app never hands out an `s` id: the
two counters cannot collide even if export has not run before a segmenter run. `ch1-x001` passes the scene id rule of
ADR 0039 (`SCENE` in `runner.py`, `SCENE_ID` in `cutting.py`). Skipped stretches draw from the same counter, so every
row in History has its own id.

## The leftover page
The scene borders page (`scene_page` in `pages.py`) with these changes **(approved 2026-12-07; the
mockups settle the look)**:
- Kicker "Leftover · ch1", title "41.0 s in no scene", and the neighbours named as links: "after ch1-s004, before
  ch1-s005"; at an edge, "before ch1-s001" or "after ch1-s012". The header pill says "leftover".
- The video, sliders and readout are the scene page's. Both sliders start at the leftover's edges and may move only
  inward: the server refuses a start before the leftover's start or an end after its end (400, nothing saved). Time
  goes to a neighbour only through the two Add buttons below, which take exactly the leftover, so a leftover never
  creates an overlap.
- **The decision block** (decision 6), the same one the queue card shows (ADR 0092):
  - **The player** covers the leftover plus about 2 s on each side (decided): the window is the leftover ± 2 s, its
    start snapped down to the 0.5 s preview grid (`media.snap`), so 2-2.5 s of each neighbour's end shows. This
    replaces the scene page's ±50 s window here **(approved 2026-12-07)**. It is served by a new
    `GET /media/leftover/<chapter>/<start>-<end>/preview`, which calls the same `media.preview` as the scene preview
    with that window and refuses an address that is not a current leftover (404) **(approved 2026-12-07)**.
    Slider ticks are the neighbours' cuts that fall in the window; there is no event row (a leftover has no
    script event).
  - **One line per neighbour (approved 2026-12-07):** `Before: ch1-s004 · in-engine scene · 32 s ·
    "…"`, the quoted part the script-table text of that scene's last placed line (its first, for the scene after),
    the line a reviewer needs to hear whether the leftover continues it. The kind word is the page's ("in-engine
    scene", "movie", "leftover"); with no placed line or no script table (`--table`), the quote is left out. At an
    edge with no scene, that side's line is absent.
  - **Spoken lines (approved 2026-12-07):** the `lines.json` entries (script-table lines the
    segmenter placed in time) whose `t`..`end` overlaps the leftover: "No spoken lines" or "2 spoken lines, from
    ch1-s005's event" (the event's scene, from `borders.json`; "from no scene's event" when it has none). Without a
    `lines.json` for the chapter: "Spoken lines not known". The text of each line is served one per request, as the
    chapter view does today (`chapter.py`), so the page carries no script text in its payload.
- **The choices**, four buttons of equal weight in this order: **Add to the scene before**, **Add to the scene
  after**, **Make it a scene**, **Nothing to describe here** (decided). None is the primary (`.btn.p`) and focus
  starts on the player, not on a button: a primary, or Enter on a focused button, would be a pre-selected answer
  **(approved 2026-12-07)**. "Skip for now" is the queue card's only (decided).
  - **Make it a scene** saves the sliders as they are (untrimmed or trimmed).
  - **Nothing to describe here** skips the whole leftover as shown (trimming first is not needed: whatever is skipped
    is the leftover, not the slider range).
  - **Add to the scene before / after** take the whole leftover too, whatever the sliders say: giving only part of it
    to a neighbour is done on the neighbour's border page **(approved 2026-12-07)**. A side with no
    scene touching the leftover has no button (see "Adding to a neighbour").
  - All four post `POST /api/leftover/<chapter>/<start>-<end>` with `{"action": "before" | "after" | "scene" |
    "skip"}` (plus `start`/`end` for `scene`), which answers `{"recorded": [ids]}` like `save_borders`. The server
    recomputes the leftovers first and refuses an address that is no longer one with 409 and nothing written ("This
    stretch changed") **(approved 2026-12-07)**.
  - The result is shown after the click as a toast with **Undo** (decided), for example "Added 41 s to ch1-s004.",
    "Made ch1-x001 from 41 s.", "Marked 41 s as nothing to describe." **(wording approved 2026-12-07)**.
    Undo posts `/api/correction/<id>/revert` for each recorded id, newest first. Then the page goes where a
    border save goes: today the next queue item, as `save_borders` does; once ADR 0092 lands, back to `/`.
- The rail's To do lists the chapter's other leftovers; "How this page works" explains the trim loop in two lines
  (it is the page's closed fold, not text beside the buttons).
- A confirmed leftover scene opens on the normal scene page afterwards, with the kind shown as "leftover" (today the
  page shows "in-engine scene" for `evt` and "movie" for everything else, `pages.py`).

## What confirming writes
**corrections.db (approved 2026-12-07).** No schema change. One request writes three rows:
1. `scene=ch1-x001, target=leftover, kind=set, value={"chapter": "ch1", "as": "scene", "start": 412.5, "end": 453.5,
   "source_sha256": "<the chapter's borders.json source hash>"}, based_on=<that same source hash>,
   producer=fleet-review`.
2. and 3. `border.start` and `border.end`, `kind=confirm`, the same values, `based_on=border_sha(entry)` of the entry
   below. With both borders confirmed, `scene_views` treats the scene as reviewed, and every existing rule (History,
   Revert, later moves, staleness) works unchanged.

**The scene list (approved 2026-12-07).** `load_scenes` (`sources.py`) gains the store's live
`leftover` rows with `"as": "scene"` as `SceneBorders`: `event=""`, `kind="leftover"`, `confidence="high"`, no cuts or
events, `sha256=border_sha({"scene", "event": "", "kind": "leftover", "start", "end"})` from the row,
`producer="fleet-review"`, and `source`/`source_sha256` from the chapter's `borders.json`. A `borders.json` scene with
the same id wins (it cannot happen with the `x` counter; the rule only makes it safe). The merged list is re-sorted by
`(chapter, start)`. The app stays the only owner of leftover scenes: the segmenter never writes them.

**Staleness (ADR 0050) (approved 2026-12-07).** A leftover scene has no machine output, so a segmenter
re-run cannot make its own confirmation stale. It goes stale only if the chapter's video changes: when its `leftover`
row's `based_on` differs from the chapter's current `source_sha256`, it is shown and queued as stale, with the reason
"the video changed since this leftover was confirmed". A crash between rows 1 and 3 leaves a scene that is not
reviewed; it is queued as "not reviewed" and nothing is lost.

**borders.confirmed.json (approved 2026-12-07).** `export` already writes every reviewed, non-stale,
conflict-free view, so a leftover scene is written with no change to the loop:
`{"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 412.5, "end": 453.5}`. This is the blank-scene shape
`_known` reads (decision 2). Export also writes skipped stretches in a new optional list,
`"skipped": [{"id": "ch1-x002", "start": 501.0, "end": 509.5}]`, so the pipeline (and later the mod) can tell
"nothing here on purpose" from "never reviewed". `_scenes_of` reads only `scenes`, so the segmenter ignores it.

## Adding to a neighbour
**Recorded as an ordinary border correction of the neighbour (approved 2026-12-07).** No schema
change and no `leftover` row: "Add to the scene before" for 412.500-453.500 after ch1-s004 writes one row, the shape
`save_borders` (`app.py`) writes for a moved border:
`scene=ch1-s004, target=border.end, kind=set, value=453.5, based_on=<ch1-s004's SceneBorders.sha256>,
producer=<ch1-s004's producer>, reason="leftover joined: 412.500-453.500"`. "Add to the scene after" writes
`target=border.start` on the next scene with the leftover's start. The value is rounded to 1 ms as `save_borders`
rounds; a neighbour's unrounded machine border then differs by under `EPS`, which the overlap check ignores. The
`reason` prefix lets History say what the row was and lets the queue's progress (ADR 0092) count a joined leftover
as done.

**Only the moved border is written (approved 2026-12-07).** `save_borders` writes both borders (the
unmoved one as `confirm`); a join does not, because the reviewer saw only the leftover and the neighbour's touching
end, never its other border. So nothing about the neighbour is confirmed blind:
- A neighbour that was **not reviewed** stays not reviewed (`scene_views` needs both borders corrected) and stays in
  the queue's Borders stage, now showing the new border.
- A neighbour that was **confirmed** stays confirmed with the longer span: the moved border was decided with the
  leftover in view, and its other border keeps its earlier confirmation. Making it unconfirmed instead would need a
  row that undoes its other border's confirmation (a revert the reviewer did not ask for) or a new state rule; the
  rejected alternative is to write both rows and confirm it blind.
- **A neighbour that already has pass 1 output goes back to Describe (decided 2026-12-07).** Its descriptions were cut
  from the shorter span and do not cover the added seconds, so the queue lists "describe not run" for it again, at
  stage 4 (ADR 0092). **Detection, no schema change (approved 2026-12-07):** `not_run` in `app.queue()` today reports a
  job type when `runner.snapshot(scene, type)["state"] == "none"`, and `none` is `Runner.disk_state`: no results on
  disk. A joined scene has results, so the hook gains a second test: the scene has a live (not reverted, not stale,
  per `Store.effective`) `border.` row whose `reason` starts with "leftover joined" and whose `made_at` is later than
  the newest modification time under `<data>/<scene>/<results>/`. If so the job counts as not run, with the reason
  "described before the leftover was joined". The `reason` prefix is the marker already written for History and
  progress, so nothing new is stored. It clears itself: re-running pass 1 writes newer results, and Undo or a stale
  join (ADR 0050, `state.py`) removes the live row. The old results stay on disk until the re-run replaces them. A
  scene that never ran pass 1 needs no test (state `none` already queues it). A border moved by hand on the border
  page is a separate case and is not covered here (Risks).
- **"Neighbour changed":** the join is the newest `border.` row, so `build_queue`'s existing rule flags the moved
  scene's own neighbours that are not confirmed (for "before", ch1-s005, which the leftover separated from ch1-s004,
  and ch1-s003). A confirmed one is not flagged; that rule already skips confirmed scenes.
- **Staleness:** the row's `based_on` is the neighbour's current hash, so a later segmenter re-run that changes the
  neighbour makes the join stale like any border correction (ADR 0050): the machine value shows again and the
  leftover comes back.

**Undo (approved 2026-12-07).** The toast's Undo reverts the one row through the existing
`/api/correction/<id>/revert`; `Store.effective` falls back to the neighbour's previous live correction or its
machine value, so the border returns where it was and the same leftover, at the same address, is back on the next
page build. History lists the row under the neighbour (`/history/ch1-s004`), where Revert does the same. If the
neighbour's border was moved again in between, reverting the join changes nothing shown (the newer row wins); the
toast's Undo only lasts until the next action, so from the toast it is always the newest.

**Edge cases (approved 2026-12-07).**
- **No scene before** (the leftover starts at the chapter's extent start, for example a first scene whose start was
  moved later): no "Add to the scene before" button and no "Before" line; the server refuses `before` with 400.
  "Add to the scene after" moves the first scene's start back, which undoes the shortening.
- **No scene after** (the leftover runs to the extent's end): the mirror image; no "Add to the scene after".
- **A touching stretch that is skipped, not a scene:** a side counts as having a scene only when a scene's shown
  border equals the leftover's edge (within `EPS`). A skipped stretch on that side gives no Add button for it; the
  reviewer can skip this leftover as well.
- **The neighbour is a leftover scene** (`ch1-x001`): the same row on `ch1-x001`. Its `based_on` is its own
  `SceneBorders.sha256`, which `load_scenes` derives from its `leftover` row, not from its current borders, so the
  join does not make it stale. The inward-only rule is the leftover page's, not the scene's: growing `ch1-x001` into
  uncovered time cannot overlap anything. Export then writes its longer span.
- **A stale neighbour** (its correction no longer matches its machine output, so the machine border shows and
  bounds the leftover): the join writes against the current hash, so that border is no longer stale; the other one
  still is, and the scene stays in the queue as stale.

## Skipped stretches
**Stored (approved 2026-12-07)** as one `leftover` row with `"as": "skip"` under its own `x` id, the
same shape as row 1 above, `reason` defaulting to "nothing to describe here". It is not a scene: it is never in
`scene_views`, the queue's scene list, export's `scenes`, or a job. It counts as covered.

**Undone (approved 2026-12-07)** with the toast's Undo right after the click (decision 6), or later
with the existing Revert: History (`/history/<id>`) accepts a
leftover id as well as a scene id, and the chapter view's skipped block links to it. Reverting the row brings the
leftover back on the next page build. Reverting a leftover scene's `leftover` row removes the scene the same way; its
id is not reused, and any pass 1 results already under `<data>/ch1-x001/` stay on disk, out of export, until the
maintainer removes them (Risks).

**A neighbour grows into a skipped stretch (approved 2026-12-07):** the scene wins and the skipped
stretch is clipped for coverage; no conflict is raised, since a skip holds no description that could disagree.

## The overlap check and a segmenter re-run
- **Overlap (approved 2026-12-07).** Leftover scenes are in the scene list, so `scene_views` treats
  them as neighbours like any scene. Their borders are corrected, so a machine border that a re-run moves into one
  yields to it ("proposed"), and if the reviewer later moves a neighbour's corrected border into one, the older
  correction is flagged as a conflict (`state.py`, the existing rule). At creation no overlap is possible, because the
  leftover page only trims inward and a join moves a border only across uncovered time, to the next scene's edge.
- **Segmenter re-run: a small segmenter change is required (approved 2026-12-07).** Today `_known`
  puts every confirmed scene without an event into `blank`, and `map_blank` gives a blank scene's id to the first
  script event whose first heard line falls inside it; a blank scene with none is reported "not carried over", and
  blank scenes are never written to the new `borders.json`. A leftover scene with a misheard line inside it would
  therefore hand its id to an event scene, and `calibrate` would then use it as a voice-delay sample. The change:
  `_known` and `calibrate` skip entries of kind `leftover` when mapping (their ids stay reserved in `taken`). The
  review app keeps the scene from `corrections.db`, so it survives every re-run; `cut_chapter` already cuts every id in
  `borders.confirmed.json`, placed by the segmenter or not. This ships in the same PR as the review change.
- **Stale neighbours.** When a re-run moves a neighbour's machine border, that neighbour's confirmation goes stale
  (ADR 0050) and shows the new machine value. If it now leaves new uncovered time, that is a new leftover; if it now
  reaches into a leftover scene, it yields as above.

## Queue and chapter view
**Queue item (approved 2026-12-07).** One `QueueItem` per leftover: `panel="leftover"`, rank 5 (the
"not reviewed" rank), `url` the leftover's address, reason "leftover: 41.0 s in no scene, after ch1-s004". Its
`scene` field is the neighbour before it (or the chapter's first scene for a leftover before it), so the existing sort
(`order[i.scene]`) places it in chapter order right after that scene's own items and never fails on an unknown id.
Every count built from the queue (the queue page's "N waiting", the chapter's "N to review") therefore includes
leftovers, as decision 5 asks. On ADR 0092's queue the item is a stage 3 card that holds the decision block and the
five choices itself (decision 6; the card's layout is in that spec); the leftover page is where trimming happens.

**Chapter view (approved 2026-12-07).**
- Summary line: "14 scenes · 11 confirmed · 0 with a problem · covered 98% · 2 leftovers (41 s)".
- Covered = 1 − (seconds in leftovers) ÷ (the chapter's extent), rounded **down** to a whole per cent, so it reads
  100% only when no leftover remains; holes under 2 s do not hold it below 100%.
- Status pill: "all confirmed" (done) only when every scene is confirmed **and** there are no leftovers; otherwise
  "N to review", leftovers included.
- The scene strip (`chapter.js`) draws leftovers as hatched blocks labelled "leftover" that open the leftover page,
  and skipped stretches as plain muted blocks that open their History. `/api/chapter/<chapter>` gains `leftovers` and
  `skipped` lists, and `duration` becomes the extent's end.
- The "Next" link and "Review next →" reach a leftover when it is the first item, through its `url`.

## The leftover that already exists
Nothing to migrate **(approved 2026-12-07)**. The maintainer's shortened ch1 scene left its freed time
uncovered; because leftovers are computed live, it appears in the queue the first time the app starts with this
change, provided it is 2 s or longer. If it is at the chapter's edge, the extent rule above (machine borders) is what
makes it visible. If it is under 2 s it is ignored, as decision 1 says.

## How the description pipeline picks it up
No change to cutting or the runner **(approved 2026-12-07)**:
1. The leftover scene is confirmed in `scene_views`, so `runnable()` (`app.py`) is true and the queue shows "pass 1
   not run" (rank 6, ADR 0069) on it, like any scene.
2. The pass 1 runner's prepare step runs `fleet-review export` (which writes the scene into
   `borders.confirmed.json`), then `fleet-segment shots --scene ch1-x001`.
3. `cut_chapter` finds `ch1-x001` in `borders.confirmed.json`, takes the video from `borders.json`'s `source`, and
   cuts it like any scene; the id passes `SCENE_ID`.
4. Pass 1 describes its shots; the scene's `kind` is never read on this path.

## Design step (before any code)
High-fidelity mockups in the design system (ADR 0047 look, ADR 0083 frame), invented data:
1. the leftover page: untrimmed, trimmed (with the readout of what will come back), at the chapter's edge (three
   choices plus the one Add button that applies), with and without spoken lines, the toast with Undo after each
   choice, and "This stretch changed";
2. the chapter view: summary with the coverage line, the strip with leftover and skipped blocks, the done state;
3. the queue with leftover rows among scene rows;
4. narrow screen (ADR 0084).
Published as private artifacts and approved by the maintainer before the implementation plan is written.

## Verification
- **Python (each test red without the change):** leftovers between scenes, at both edges of the extent, none inside a
  scene; 1.999 s ignored and 2.000 s listed; unreviewed and stale scenes cover their shown borders; a skipped stretch
  covers; "Make it a scene" writes the three rows and the scene is confirmed; a trimmed save leaves exactly the
  trimmed-off pieces as leftovers; a save outside the leftover is refused with nothing written; the `x` counter never
  reuses a reverted id and never yields an `s` id; Revert brings the leftover back; export writes the scene in the
  blank shape and the `skipped` list; a leftover scene goes stale only when `source_sha256` changes; a queue with a
  leftover before the first scene sorts without error; coverage rounds down.
- **Adding to a neighbour (each red without the change):** "before" writes exactly one `border.end` row on the
  previous scene (kind `set`, the leftover's end, the neighbour's hash and producer, the `leftover joined:` reason)
  and the leftover is gone; "after" the mirror on `border.start`; neither writes the other border, so a not-reviewed
  neighbour stays not reviewed and a confirmed one stays confirmed; the scene beyond a not-confirmed neighbour gets
  "neighbour changed"; reverting the row brings back the same leftover at the same address; `before` at the extent's
  start and `after` at its end are refused with 400, as is a side where a skipped stretch touches; a join onto
  `ch1-x001` leaves it not stale; a join onto a stale neighbour clears that border's staleness only; an address
  that is no longer a leftover is refused with 409 and nothing written; the leftover preview refuses one with 404.
- **The decision block:** spoken lines counted by overlap (a line ending exactly at the leftover's start does not
  count), "Spoken lines not known" without `lines.json`, the neighbour line without a quote when `--table` is
  absent; the page has no `.btn.p` among the choices and no text after the buttons until a click.
- **Segmenter:** `_known`/`map_blank` never map a `leftover` entry to an event and `calibrate` takes no sample from
  one; `assign_ids` output is unchanged by `x` ids; `cut_chapter` cuts `ch1-x001`.
- **Browser check:** walk one invented leftover through trim, "Make it a scene", the smaller leftover, "Nothing to
  describe here" and Revert; another through "Add to the scene before", its toast's Undo, then "Add to the scene
  after"; the chapter view reaches "covered 100%" and "all confirmed".
- Mutation checks (`scripts/mutate.py`) on the 2 s comparison, the extent, the inward-only check, the join's target
  (`border.end` for before, `border.start` for after) and the "a scene touches this side" test. `check.sh` in full.

## Order
1. Mockups, approved 2026-12-07.
2. Implementation plan, approved, with its execution method.
3. One PR, held for the maintainer, with ADR 0090 (then Accepted), the runbook's "Fixing a border" and "Segmenter"
   sections updated, and a learning-log entry.

## Risks
- **Edge footage the segmenter never placed is invisible** (the extent rule). Accepted for now; the span alternative is
  recorded in ADR 0090.
- **Imprecise joins make many small leftovers.** Napkin math (illustrative numbers): a chapter of 40 scenes has 41
  joins counting both edges; if one in eight drifts by 2 s or more, that is about 5 extra queue items, each one click (most likely "Add to the scene
  before" or "after", since a drifted join belongs to a neighbour). If that proves noisy, raise the threshold; it is one constant.
- **Orphaned results** after a leftover scene is reverted (its `x` id is never reused, so they are never mistaken for a
  new scene's). Listed for the cleanup follow-up, not handled here.
- **A segmenter run from before this change** could map a leftover scene to an event. Ship the segmenter change in the
  same PR, and do not run an older segmenter on a chapter with leftover scenes.
- **Three rows per confirm are not one transaction.** A crash in between leaves an unreviewed scene in the queue; no
  data is lost.
- **A wrong join grows a confirmed scene quietly.** It stays confirmed, and a scene that already ran pass 1 goes back
  to the Describe stage (decided 2026-12-07; "Adding to a neighbour"), so its old results are replaced on the next
  run and cost one more pass 1 run. The runner's state is per scene (`runner.snapshot`), not per span, so this
  rests on the join row's timestamp against the results' modification time: a copied or touched results folder can
  hide it, and a clock step can fake it. Moving a border on the border page has no such rule today; a follow-up can
  key run state to the scene's borders for both. Napkin math (illustrative): a 41 s join onto a 30 s scene more than
  doubles it, so the toast says the seconds added, and Undo is one click, which also clears the Describe item.
- **A join is easy to mistake for its mirror** ("before" and "after" side by side). Both are undone from the toast,
  and the toast names the scene that grew.
