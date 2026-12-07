# Six review pages in the design system: the listening room as a script, pass 2 one text at a time, and fixes to borders, names, history and the chapter page

**Date:** 2026-12-07 · **ADR:** [0093](../../adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md) (Proposed) ·
**Amends:** ADR 0046 (a revert can be undone), 0051 (the chapter view's plots), 0054 (the listening room's layout and
speech-rate save), 0083 (where texts are marked reviewed), 0088 (the names card's answers); and, once accepted, the
chapter-view part of 0090 · **Builds on:** ADR 0084 (work first), 0089 (`--field-edge`), 0091 (design system), 0092
(queue and bible: the Undo toast, return to the queue, the leftover card)

**Decided by the maintainer, 2026-12-07:**
- **Listening room: direction A, "The script".** The texts in time order beside a sticky player, each with a
  "✓ heard" mark and an editor that opens in place, and Voice, Rate and Pacing in one bar above the work. The text
  saves become one **Save edits** plus the primary. The primary is **Play from start** until every text has been
  heard, then **Mark texts reviewed**.
- **Pass 2: direction B, "One text at a time".** A list beside one large text. Choosing a verdict moves to the next
  text that has none. Keys 1/2/3, E/D, J/K. One **Save review** replaces Save texts, Confirm importance and Save
  verdicts. Undo comes as toasts.
- **Borders, names and history: the "After" boards are approved as drawn.** Each board's numbered change list is the
  requirement.
- **Chapter page: the re-mock is approved** (relayed by the coordinator, 2026-12-07), with one change: a selected
  leftover's panel shows the queue's gap-card decision block.

The maintainer approved every choice in this spec (2026-12-07). ADR 0093 stays Proposed until the PR is approved.

**Mockups** (kept outside the repo; invented data, the real `review.css`): `listen-a.html` and `pass2-b.html` (the
concept boards; each has a closed note at the bottom listing every real control and where it went), and the
before/after boards `borders.html`, `names.html`, `history.html` and `chapter.html` with their change lists. The
rejected directions are `listen-b` (The desk), `listen-c` (Listen, flag, fix), `pass2-a` (Review thread) and
`pass2-c` (Sheet); ADR 0093 weighs them.

## Why
ADR 0091's census found 24 drift cases and 7 contrast failures, and the maintainer's verdict on the pages was
"inconsistent" and "jank". These six pages are the "rest" of ADR 0091's migration order. Two of them need more than
a migration:
- **The listening room** puts the work (the texts) under a tall stage, in a two-column grid with a column per source,
  each text with its own Speak, Use the draft's text and Play from here. It has eight save-like buttons (Save the
  draft, Save pass 2 edits, Save speech rate, Save T, Copy settings, Start a draft, Play from start, Mark texts
  reviewed), and Mark texts reviewed is enabled before anything was heard, although its reason says "reviewed means
  you heard every text in place".
- **The pass 2 page** shows every text at once with unlabelled textareas, importance radios **pre-checked with the
  model's proposal** (rule 4), and three saves that each write a different part, so a review is three clicks and
  one of them is easy to forget.

## Goals
1. Each page uses only ADR 0091's canonical components and colour meanings, and passes `design-check.mjs` with its
   `styleguide.DRIFT` entries deleted.
2. One primary per view, following the state; no consequence text; a disabled control says what blocks it; nothing
   pre-selected; only what is needed to act (ADR 0091 rules 1-4 and 9).
3. Every existing control and endpoint has a place (or is dropped on purpose, said here).
4. Every save that can be undone shows a toast with **Undo**.

## Non-goals
- No change to the queue or the story bible (ADR 0092) or to the leftover page itself (ADR 0090).
- No change to pass 2's rules, the corrections log's schema (no new kind), `export`, or the player model.
- No new component kind, size or colour meaning beyond ADR 0091 and 0092's additions. The stage's problem colour
  (`--fleet-conflict`) comes with ADR 0091's foundation; this spec uses it, it does not add it.
- The listen simulation (pacing, F, A, PressWait, the pad) is unchanged; only where its controls sit changes.
- No new pages and no route removed.

## Shared pieces

### The player
The listening room and the chapter panel's leftover block both show a Night film player (ADR 0091 stage panel):
the `<video>` with native controls, a clock `m:ss / m:ss` in `--fleet-dim`, and stage buttons (40px, `--fleet-dim`
edge). The borders page keeps its own stage (sliders and ticks). On the listening room the player is sticky beside
the script at 62rem and wider (`position: sticky; top: 1rem`), and sits above the script when narrower. Its overlap
strip and legend stay under the video; a speech block in the strip opens that text's editor in the script. Stage
marks use stage tokens only: voice `--fleet-cut`, the mod's speech `--fleet-scene`, "over a voice"
`--fleet-conflict`, a quiet moment `--fleet-ghost` (each named in the legend, ADR 0091 rule 8).

### The toast with Undo
ADR 0091's `#toast` (`role="status"`), with an **Undo** link button for an action that can be undone. It stays until
the next action or 10 s after pointer and focus leave it. One helper in `review.js`:
`toast(message, {undo: () => Promise})`, so every page wires Undo the same way. An error toast (`role="alert"`) has
no Undo. Undo itself answers with a toast ("Undone."), without Undo.

Key **U** runs the visible toast's Undo on every page in this spec, as on the queue (ADR 0092), ignored while typing.

| Page | Action | Undo does |
|---|---|---|
| Borders | Looks right, Save borders | ADR 0092: returns to `/`; the queue's toast reverts the recorded ids, newest first |
| Borders | Scene card Save, Accept as is | the same as above |
| Listen | Save edits | draft: posts the previous draft entries back (`POST /draft` `save`); pass 2: reverts the recorded id |
| Listen | Mark texts reviewed | reverts the recorded `pass2` id |
| Listen | Speech rate saved | the new rate-undo action (Listening room, Data) |
| Listen | Save T | posts the previous T (`POST /api/pass2-config`) |
| Listen | Use the draft's text | puts the editor's previous text back (nothing was saved) |
| Pass 2 | Save review | reverts the recorded ids, newest first |
| Names | every card answer, Save changes | the rail's existing "Last change · Undo" (`/api/correction/<id>/revert`) |
| History | Revert | the new revert-undo action (History, Data) |
| Chapter | choice marks (the box, Save choice lines, the line's box) | posts the previous mark (`POST /api/chapter/<ch>/choices`) |
| Chapter | a leftover choice in the panel | ADR 0090/0092: reverts the recorded ids; Skip for now: unskip |

No Undo: Copy settings (nothing saved), Start a draft (creates a file; the toast says it happened), Run pass 2 again
(a started run, ADR 0092's rule).

### Pressed values and `data-saved`
A pressed segment on load is a saved answer, never a pre-selection (ADR 0091 rule 4). Decision groups carry
`data-decision`; a pressed option in one carries `data-saved` only when the value comes from the corrections log or
a file the maintainer wrote (a hand draft). A value the model wrote (`pass2.json`) is never `data-saved`: it is shown
as a muted fact ("Suggested: essential"). View settings (Hearing, Pacing, filters) are not decision groups and keep
their current value pressed. This is the rule `design-check.mjs` rule 5 reads; the pages below follow it.

## Listening room (`/scene/{scene}/listen`)

### What changes
- **Header:** kicker "Scene d1-s003 · 0:28"; title "Listening room"; one pill, `todo` "not reviewed" or `ok` "texts
  reviewed" (the pass 2 page's words); the summary line goes (the event and the text count are in the script; "N
  lines not placed" is the Not placed section; "voice measured" is said by the rate toast). "← Back to borders"
  above the title (was "← Review" inside the work area).
- **The primary** follows the state, one button `#primary`:
  | State | Label | Enabled | Reason (`.why`, shown only while disabled or as the count) |
  |---|---|---|---|
  | no pass 2 draft (`has_v2` false) | Play from start (the only state) | yes | none; a muted fact "No pass 2 draft" replaces the pill |
  | `pass2.json` unreadable | Play from start | yes | the `bad` pill "pass 2 draft unreadable" |
  | some texts not heard | Play from start (none heard) or Keep listening | yes | "3 of 7 texts heard" |
  | every text heard, edits not saved | Mark texts reviewed | no | "Save your edits first" |
  | every text heard, an importance missing | Mark texts reviewed | no | "2 texts need an importance" (see Importance) |
  | every text heard, clean | Mark texts reviewed | yes | — |
  | reviewed on this draft, clean | Mark texts reviewed | no | "Reviewed on this pass 2 draft" |
  "Keep listening" seeks to the first unheard text's place minus the line lead and plays; "Play from start" seeks to 0, as today's `#play-start`.
- **"Listen with" bar** above the split: Voice (select), Rate (range with its `×` output), Pacing (segment "As
  recorded | Wait at boxes"; movies show only "As recorded" with the reason "Movies have no text boxes"). Under it,
  the "No voices" note, only when there are none (ADR 0091 note, ink bar; was a `stale` note).
- **The split:** the sticky player on the left, the script on the right (one column below 62rem: work first, the
  player first since it is the work's tool).
- **The script** (`<ol>`): every placed line (`lines.json`, muted, time and speaker) and every text, in time order.
  A text row is one button (44px min): its place in words ("Scene opening", "At Bram's line", "Quiet moment after
  line 3"; no ids), its brief in the display face, and its state at the end: "✓ heard" in `--done` once heard, the
  `bad` pill "over a voice" when the plan says it overlaps a voice, or nothing. The row being spoken carries the
  current-row bar (`--ink`, ADR 0091). A line row being played turns from muted to ink.
- **The editor** opens under its row (one open at a time; `aria-expanded` on the row button): labelled Brief and
  Full fields for the column being heard, a counter shown only from 80% of the cap ("12 left", "3 over" in
  `--conflict`), the quiet-moment fit as a fact ("The quiet moment fits about 54 characters"), Importance (segment
  essential | detail, on box and quiet-moment texts only), and buttons Speak, Play from here (when the text has a
  line), Use the draft's text (on the pass 2 column, only when the draft's text differs, with the draft's text quoted
  under it).
- **Script head** (sticky over the script): "The scene, as the mod reads it", the **Hearing** segment "Pass 2 |
  Draft" (only the columns that exist), the `.dirty` line "N changes not saved", and **Save edits** (shown only while
  dirty; secondary).
- **After the script:** Not placed (each with Speak), Keys, This scene (Borders, History, Pass 2 texts), and two
  closed folds: The mod's open choices, Timing and settings.
- **How this page works** (closed, under the header): the play-then-mark loop, the box-close estimate (today's
  `CLOSE_NOTE`) and the PressWait caveat (`PRESSWAIT_NOTE`), which today sit in the rail.
- **Dropped:** "Spoken, in order" and "Heard so far" (the script is the order; ✓ heard replaces the log), the
  per-column Speak radios in the grid head (the Hearing segment), the counters at rest, the `gapinfo` line's raw
  seconds, the T preview's per-row "moves" text (it stays in the fold's sentence), the rail.

### Heard
A text counts as heard when its speech event fires in place during playback (the plan's `describe` or `speak`
event for that text's key), whether or not a voice is installed, since with no voices the strip and the script
still show what the mod would say. Speak and Play from here do not count: heard means heard in place. The set is
kept per tab in `sessionStorage` under the scene and the `pass2.json` hash, so a reload keeps it and a new draft
resets it. Nothing about heard is stored on the server.

### Importance
Box and quiet-moment texts carry importance. In the pass 2 column, a value from the effective `pass2` correction
on this draft is pressed with `data-saved`; the model's value alone is not pressed and shows as a muted "Suggested: detail" beside the segment. One secondary
button, **Use suggested for the rest (N)**, answers every text still unanswered with its suggestion and shows a toast
with Undo. **Save review** and **Mark texts reviewed** send the texts action, which needs an importance on every box
and quiet-moment text (`pass2rules.validate_answer`), so they stay disabled, with the reason "2 texts need an
importance", until every one is answered (today the model's value is sent unless changed). Pressing the
pressed value clears it. In the draft column, unset stays allowed (a hand draft may keep it unset, as today).

### Controls, old → new
| Today (id or text) | New |
|---|---|
| `#play-start` Play from start | the header primary's first state |
| `#mark-reviewed` Mark texts reviewed (enabled once loaded, disabled while dirty) | the primary's later state; disabled with a reason until every text is heard and saved |
| `#back-review` ← Review | "← Back to borders" above the title |
| video, `#clock` (0.00 s), `#box` readout | the player; clock `m:ss / m:ss`; the open box as a caption over the frame |
| `#strip`, legend | under the player; a speech block opens its text |
| `#speech-plan` Spoken, in order; `#speech-log` Heard so far | dropped: the script and ✓ heard |
| `#unplaced` Not placed + Speak | after the script, unchanged |
| entry grid head: Speak the draft / pass 2 radios | the Hearing segment in the script head |
| brief and full textareas, counter, `gapinfo` | the editor; counter near the cap only; the fit as a fact |
| importance select (not set, essential, detail) | Importance segment, nothing pressed unless saved |
| Speak, Use the draft's text, Play from here (every row) | in the open editor only |
| `#draft-save` Save the draft, `#pass2-save` Save pass 2 edits | one **Save edits** in the script head, saving whichever columns are dirty |
| `#draft-create` Start a draft | the empty state's one button ("No draft and no pass 2 output yet.") |
| pacing radios, `#pacing-note` | Pacing segment in the Listen with bar; the note becomes the disabled option's reason |
| `#presswait-note`, `#close-note` | How this page works |
| `#voice`, `#rate`, `#rate-value` | the Listen with bar |
| `#rate-out` (Measured / Saved sentence), `#save-rate` Save speech rate | **Use this rate** (secondary, shown only after a full play with a voice; below); the sentence goes, the toast says what was saved |
| `#no-voices` | note under the bar, only when true |
| Keys | after the script, unchanged |
| Borders, History links | This scene, after the script, plus "Pass 2 texts" |
| The mod's open choices (`#switches`) | closed fold after the script; still kept in `localStorage` (`fleet-listen-switches`) |
| `#t-slider`, `#t-out`, `#t-note`, `#t-new`, `#save-t` | Timing and settings fold; Save T disabled with "T is unchanged" |
| `#copy-settings`, `#settings-text` | the same fold; toast "Settings copied" |
| `#run-pass2` and its reason | the same fold, disabled with its reason |
| `#said` (screen-reader live region) | kept |

### The speech rate
Today `Save speech rate` posts the **measured** rate (`{voice, rate_setting, samples}` from what was spoken); the
slider alone is not a rate pass 2 can use. The board's "Rate saves when you let go" therefore becomes (decided 2026-12-07): **nothing saves by itself**. After a full play with a voice (the `pass` event, at least one
sample) a secondary **Use this rate** button appears; clicking it saves the measured rate, with the toast
"Speech rate saved: 14.2 characters a second" and Undo. The Rate slider sets the voice's speed for this visit, as today. Undo needs a new server action
(below), because the earlier file cannot be rebuilt from samples the page no longer has.

### Data and endpoints
| Endpoint | Use |
|---|---|
| `GET /scene/{scene}/listen` | the shell; gains `data-pass2-sha` (for the heard key) and the saved importances |
| `GET /api/scene/{scene}/listen` | unchanged payload |
| `POST /api/scene/{scene}/draft` `create` / `save` | Start a draft; the draft half of Save edits |
| `POST /api/scene/{scene}/pass2` `save` | the pass 2 half of Save edits (unchanged) |
| `POST /api/scene/{scene}/pass2v2` `texts` | Mark texts reviewed (unchanged, ADR 0083) |
| `POST /api/speech-rate` | the automatic rate save (unchanged body) |
| **`POST /api/speech-rate/undo`** (new) | puts back the file as it was before the last save: `write_rate` keeps the previous `speech-rate.json` as `speech-rate.prev.json` and the undo restores it (or deletes the file when there was none); 409 when the current file is not the one the last save wrote |
| `POST /api/pass2-config` | Save T and its Undo |
| `POST /api/correction/{id}/revert` | Undo of a pass 2 edit and of Mark texts reviewed |

**Save edits is two requests, not atomic:** the draft is a file and the pass 2 edits a corrections row, so one
transaction cannot hold both. It posts the draft first, then pass 2. If the second fails, the toast (error) says
"Draft saved; pass 2 edits not saved: <reason>", the pass 2 column stays dirty, and the draft's Undo is still offered.

**A pass 2 edit is already a review.** `POST .../pass2` and Mark texts reviewed both write the `pass2` target on the
same `pass2.json` hash (`listen.TARGET == pass2review.TEXTS`), so saving a pass 2 edit marks the texts reviewed for the
queue today. This spec keeps that; the pill shows the server's state after each save, and the primary still follows
heard.

v1 documents (summary and lines) render in the same script: the summary as the "Scene opening" row, each line text at
its line.

### Keyboard
Unchanged: F detail, A or Enter next box, Space play or pause (all ignored while typing or on a button); the pad's A
and R3. New: U for the toast's Undo (shared). Esc closes the open editor and returns focus to its row.

### Narrow screens (below 62rem)
The header and its primary, then the Listen with bar (wrapping), then the player (not sticky), then the script, then
the sections after it. Below 40rem a text row stacks its place above its brief; the editor drops its indent.

## Pass 2 (`/scene/{scene}/pass2`)

### What changes
- **Header:** kicker "Scene d1-s003"; title "Pass 2 texts"; the pill `todo` "not reviewed" or `ok` "texts reviewed";
  the summary becomes "4 of 7 have a verdict." (the model and prompt move to "About this draft"). One primary,
  **Save review**.
- **Two columns** at 60rem and wider: a sticky list of the texts (16rem) and the focused text.
  - List row (44px, one button): the place in words, then "✓ judged" (`--done`), the `bad` pill "too long" when a
    text is over its cap, or "to check" (muted). The current text has the current-row bar.
  - Under the list: the keys, as `kbd`.
- **The focused text:** heading = the place in words; a muted fact line ("Quiet moment · in the sample"); "←
  Previous", "2 of 7", "Next →" at the right. Then: the frames large (one column of frames beside the fields at
  70rem and wider), a note when a flag concerns this text ("Check. The model was not sure this moment is quiet."),
  labelled Brief and Full fields (counter near the cap), and the answers: Importance (segment, box and quiet-moment
  texts only, with a muted "Suggested: essential" as a fact, and one secondary "Use suggested for the rest (N)" with an Undo toast) and Verdict (segment Correct | Wrong | Unsure with `kbd` 1 2
  3). Under the pane, the `.dirty` line "N changes not saved".
- **A verdict moves on:** choosing a verdict (click or key) shows the next text after this one with no verdict,
  wrapping to the first; when every text has one, it stays. Pressing the pressed verdict clears it and does not
  move.
- **After the work:** This scene (Listen to the scene, Borders, History) and a closed "About this draft" fold (model,
  prompt version, the flags as words).
- **How this page works** (closed): read each text against its frames, fix the wording, answer importance and a
  verdict, then Save review; the server checks the texts with pass 2's rules; sampled texts decide whether the
  chapter needs a full review.
- **Dropped:** the entry id in headings, the type as a code word (said in words), the fixed importance (`, essential`
  after an orientation), the "caps 140 / 400 characters" line (the counter near the cap), the room line (the fit fact
  where it matters), the `badge` "sampled" (the muted fact), the raw "Flags: join-low" line (a note on the text it
  concerns; the rest in About this draft).

### Nothing pre-selected
Importance shows the saved answer (the effective `pass2.importance` row on this hash, `data-saved`) or nothing; the
model's proposal is a fact, never pressed. A saved verdict (the effective `pass2.verdict` row) is pressed with
`data-saved`. This changes today's page, whose importance radios start checked with the model's value.

### Save review
**Save review** sends everything the page holds in **one request**, a new `review` action on the existing endpoint:

```
POST /api/scene/{scene}/pass2v2
{"action": "review",
 "texts": [{"id", "brief", "full", "importance"?}, ...],      // every entry, as the texts action takes
 "importance": {"<id>": "essential" | "detail", ...},          // omitted when nothing changed
 "verdicts": {"<id>": "correct" | "wrong" | "unsure", ...}}    // omitted when nothing changed
```

It runs the three existing validations first (the texts action's `validate_answer`, `importance_value`, the verdict
check) and writes nothing if any fails (400, every message). It then writes the rows (`pass2`, `pass2.importance`,
`pass2.verdict`, in that order, the same values today's three actions write) **in one SQLite transaction**, through a
new `Store.add_many`, and answers `{"recorded": [ids]}`. **Atomic**: three
separate requests could leave the texts reviewed with the verdicts lost, and the toast's Undo would then have to
know which parts landed. The three existing actions stay for the listening room and for scripts.

- The `pass2` (texts) row is always written: it is the review, as Save texts was. `importance` is included when an
  answer differs from the saved row (every one is answered, or Save review is disabled, below); `verdicts` when one
  changed.
- **Disabled with a reason** while: a text is over its cap ("Bram's line: the brief is 12 over"), an importance is
  missing ("2 texts need an importance", the same rule as the listening room, with the same "Use suggested for the rest (N)" button), or the review is saved
  and nothing changed ("Saved; nothing new").
- The toast: "Review saved: 2 texts, 5 verdicts." with Undo, which reverts the recorded ids newest first. The page
  stays (no reload); the pill turns `ok` (today the page reloads).
- The `review` action's `verdicts` **replace** the saved map (the page holds every verdict, so a cleared verdict
  clears); the `verdicts` action keeps merging.

### In the queue: one card per scene (maintainer, 2026-12-07)
A pass 2 scene is **one Check card**, not one per reason. Its reason lists every sentence that applies (texts waiting,
importance not confirmed, pass 2 ran again, the flags in one sentence, sampled verdicts, unsure verdicts, a wrong
verdict in the chapter), in that order. The progress line's done count already counts a pass 2 scene once
(`stage_done`), so open and done now count the same units. A file that cannot be read stays a note above the deck.
`pass2review.scene_cards` folds the items; `queue_items` and `verdict_items` are unchanged otherwise.

### Controls, old → new
| Today | New |
|---|---|
| `#save-texts` Save texts (primary) | Save review (the one primary) |
| `#save-importance` Confirm importance, `#save-verdicts` Save verdicts | folded into Save review |
| importance radios `imp-<id>`, pre-checked | Importance segment, nothing pressed unless saved |
| verdict radios `ver-<id>` | Verdict segment, keys 1 2 3 |
| `textarea.brief`, `textarea.full` (no labels) | labelled Brief and Full |
| `h3` id, type, fixed importance, `badge` sampled | the place in words; a muted fact line |
| anchor, room and caps line | the place in words; the counter near the cap; the fit fact |
| frames (`img`, 200px) | large frames in the pane |
| "Flags: …" line; model and prompt in the summary | a note on the text a flag concerns; About this draft |
| This scene links, How this page works | after the work; closed fold under the header |

### Data and endpoints
| Endpoint | Use |
|---|---|
| `GET /scene/{scene}/pass2` | the page; gains the saved importance answers (`pass2.importance` `confirmed` values) as `data-saved` |
| `POST /api/scene/{scene}/pass2v2` **`review`** (new) | Save review |
| `POST /api/correction/{id}/revert` | the toast's Undo |
| `GET /media/{scene}/frame?t=` | the frames (unchanged) |

`pass2.js` keeps the page's state (texts, answers, verdicts, the saved copy) client-side and draws the list and pane
from it; the server renders every text's markup once (so no-JS still shows them, and the selectors of the checks
survive), and the script shows one at a time.

### Keyboard
J and K next and previous; 1, 2, 3 correct, wrong, unsure (then on to the next without a verdict); E and D essential,
detail (box and quiet-moment texts). Ignored while typing in a field or with Ctrl, Alt or Meta. **Esc** leaves a field
so the keys work again. U for the toast's Undo (shared).

### Narrow screens (below 60rem)
The header, then the focused text with ← Previous, "2 of 7", Next →; the list and the keys are hidden (the count and
the two buttons replace them). Frames above the fields.

## Borders (`/scene/{scene}`)
The board's change list is the requirement:
1. **The error sits by the End row, in red:** "Before the start" in `--fleet-conflict` on the row that caused it; the
   accent line with the pulsing dot under the stage goes (census T3, D12; accent use 7).
2. **A short reason, no consequence line.** "You moved the end by 3240 frames: Save keeps it" and "Looks right keeps
   the machine's borders" go. A disabled Save says what blocks it ("Fix the end first", "No border moved"). Save and
   Looks right answer with a toast and Undo.
3. **Stage buttons 40px with a 6:1 edge** (`--fleet-dim`, hover `--fleet-head`).
4. **"Moved" is legible and in words:** `--fleet-ink` 600, "6.00 s earlier", not frames in accent.
5. **Game events: one amber on both pages:** `--fleet-event` on the stage, `--event` on the chapter strip, the same
   legend word.
6. **"Not saved"** in `--ink-soft` words beside the primary, no dot, no pulse.
7. **Hidden:** the kicker's "demo_006 · evt"; frame numbers (in a closed "Exact frames" fold on the stage); raw seconds
   (now `1:30.00`); "start from machine, end from machine; machine confidence high" (now the `todo` pill and the
   muted fact "Machine borders"; confidence in the fold); the History save count.

### Controls, old → new
| Today | New |
|---|---|
| `#confirm` Looks right, `#save` Save borders | header, unchanged; the primary follows the state (`review.js` already moves `.p`) |
| video and its controls | the stage; Play is the native control |
| `#start`, `#end` sliders, ticks, ghosts, playhead | the timeline, unchanged |
| `[data-goto]` Go to saved start/end, `[data-set]` Set start/end here | the border rows, canonical stage buttons |
| `#start-label`, `#end-label` (frame and seconds), `#playhead` | `m:ss.ss`; frames in "Exact frames" |
| `#start-moved`, `#end-moved` ("moved +N frames") | "6.00 s earlier", `--fleet-ink` 600 |
| `#dirty` ("unsaved changes" / the start-before-end error) | `.dirty` "Not saved" beside the primary; the error on the End row |
| `#snap` Snap to cuts and events | the rail's Keys section, ink checkbox |
| Listen to it, History (N saves), Widen, Skip | the rail's This scene; History without its count |
| `#listen-hint` (F and A work in the listening room) | kept, as a plain note |
| How this page works | closed fold under the header |
| Scene card (`#card-save`, `#card-accept`, `#add-person`, fields) | under the stage once the borders are confirmed; "Confirm the borders to open the scene card." while blocked |
| conflict and stale notes | ADR 0091 notes, unchanged words |
| run section (ADR 0069) | unchanged, under the borders |

### Data and endpoints
`POST /api/scene/{scene}/borders` (`confirm`, `save`) and `POST /api/scene/{scene}/card` (`accept`, `save`)
unchanged. After a save the page returns to `/`, where the queue shows the toast with Undo (ADR 0092; it replaces
today's jump to `r.next`). Undo uses `POST /api/correction/{id}/revert`. No new server action.

### Keyboard and narrow screens
Unchanged: `,` `.` step a frame, S and E set the start and end, Space play or pause. Narrow: the header, the stage and
the border rows, then the scene card, then the rail (ADR 0084).

## Names (`/names`)
ADR 0088's page, with the board's four census fixes and what rules 2 and 9 remove:
1. **The current answer is a pressed segment** (ink fill, `aria-pressed`, `data-saved`), not the accent primary. The
   page's one accent fill is Save changes while a row is open (census B10, D5; accent use 5).
2. **One accent rule:** while a table row is open, the card's top rule turns ink and the open row holds the accent;
   closing the row gives it back (C4, R5).
3. **Segment dividers at 3:1** (`--field-edge`) on the filter and the card's answers (B9).
4. **"Not saved" only when true:** the clean state's "No changes" with a dot becomes the disabled Save's muted reason
   (D12, M3).
5. **Rule 2:** "Each answer saves when you click it", "saves now" and "nothing is rewritten now" go; a toast with Undo
   says what was saved. "3 to decide" is said once (the pill).
6. **Hidden:** the kicker's chapter counts; "6 speakers"; the line number and the "d1 · d1-s001 · 1 · 0:00:03" chain
   (now "d1-s001 at 0:03"); "moved from the hand-written chapter file" (now "moment moved"); the names.json file list,
   closed under "Chapter files".

### Controls, old → new
| Today | New |
|---|---|
| card answers (name / label, capital only, box, pick) as `.btn p` | the card, as segmented choices; the chosen one pressed with `data-saved` |
| card steps, Back | the card head; Back on step 2 and later |
| Find a name, filter segments, Any chapter | the filters row, unchanged |
| row openers, "decide it in the card" | the table |
| make it a label / name, Before the reveal, Other spellings, Capital only, choose a line, back to undecided | the open row, unchanged |
| Save changes (`.save-edit`) | the open row; the one primary while a row is open |
| To do, Last change · Undo (`#names-undo`) | the rail, unchanged |
| Chapter files | the rail, a closed fold |
| How names work | "How this page works", under the header |
| Settings (candidates per kind, hide chapters) | the rail's fold, unchanged |

### Data, keyboard, narrow
No endpoint changes: `POST /api/names` and the revert. The toast after each answer's reload carries Undo wired to
the same revert as `#names-undo`. Keys unchanged (Tab through the step's answers, Enter submits step 3). Narrow:
ADR 0084, unchanged.

## History (`/history/{scene}`)
1. **"In effect" is said once:** the `ok` pill. The accent bar on the row goes (D19; accent use 11).
2. **Kinds are sentence-case text, and Revert is ink:** no caps chips; `--stale` stays for stale only, and confirm is
   not green (green is "in effect") (P4, D10).
3. **The way back is a link,** "← Back to the scene", above the tables; "a revert is a new row" moves into the fold
   (D20).
4. **Revert acts, then confirms:** the new row appears, the earlier value takes effect, and a toast says which value
   is back ("Start is 1:24.00 again."), with Undo.
5. **Hidden:** record ids (#6, "reverted by #8") behind a "Show record ids" checkbox under the tables, off by default;
   the producer; seconds and the timestamp's year and seconds (now `0:34.00` and "7 Dec, 05:43"); the header's "2
   saves" pill.

### Controls, old → new
| Today | New |
|---|---|
| `[data-revert]` Revert on the in-effect row of each target | unchanged place; toast with Undo; the page redraws without a full reload |
| "Back to the scene" inside a muted sentence | "← Back to the scene" above the tables |
| (new) Show record ids | a checkbox under the tables; a view setting, not remembered |
| (new) How this page works | closed fold under the header |

Values: a number is `m:ss.ss`; a text, verdict or importance row says what it holds ("7 texts", "5 verdicts", "the
scene card") instead of up to 200 characters of JSON, and the JSON shows with the record ids. Every target gets a name (Start, End, Scene card, Pass 2 texts, Importance, Verdicts, Placed
speakers, Story bible, Frame marks, Leftover), so the tables for ADR 0090 and 0092's rows read the same way.

### Undo of a Revert: a new server action
`Store.revert` refuses a revert of a revert ("make a new correction instead", ADR 0046), so the toast's Undo needs a
new action:

```
POST /api/correction/{revert_id}/undo
```

- Valid only for a `revert` row that is still the newest row on its scene and target (409 "changed since: reload"
  otherwise; 400 for a row that is not a revert).
- Writes one new row that copies the reverted correction: same target, kind, value, `based_on` and `producer`, reason
  "undoes revert #<id>". The log stays append-only, no new kind is added, and `Store.effective` needs no change: the
  copy is the newest live row.
- For `place` and `bible` targets it runs the same `mirror_places` step as the revert. The names target keeps its own
  path (`names.current`/`after_revert`) and its own rail Undo; this action refuses it (400).
- Answers `{"recorded": [id]}`; the page redraws.

### Keyboard and narrow
Tab order: back link, the tables' Revert buttons, the checkbox. U for Undo (shared). Narrow: the tables scroll
sideways inside their section; the When column drops below 40rem (the record ids still under the checkbox).

## Chapter (`/chapter/{chapter}`)
The re-mock, approved with one change (the leftover's decision block):
1. **Two columns:** the work (the strip, then the scenes list) and one sticky detail panel for the selection, which
   is a scene, a leftover or a line, with its frame and its actions. On a phone the panel opens under the selected
   row.
2. **No To do or Links rail:** the queue owns to-dos; the header keeps one count ("7 to review" pill, "1 with a
   problem" muted) and the one primary, Review next →. **Queue** and **Story bible** are header nav items.
3. **No stray links:** a scene row is one click target (the whole row); its one secondary action, ▶ Listen, shows on
   hover, focus, selection, and always on touch (`@media (hover: none)`). Open scene, Listen and **Mark choices** live
   in the panel as secondary buttons.
4. **Plots:** "At the run (frames moved from your confirmed borders)" is dropped; a scene it flags says so in its
   panel as a `conflict` note ("The run moved the start 0:41 from your border."). The alignment plot moves into a
   closed **Timing details** fold; a scene's lines are listed in its panel instead.
5. **Scenes list:** time ranges ("1:24 to 4:12") as on the queue, the id muted; a status word (pill) only when the
   scene needs the maintainer (problem, to review, stale, neighbour changed); a quiet `--done` ✓ (with "confirmed"
   for screen readers) when confirmed. The leftover keeps its hatched block and row ("leftover, in no scene yet");
   skipped stretches are muted strip blocks with no row.

### The panel
- **A scene:** heading = its time range and pill; the id muted; a frame; the note when it has one (problem, stale,
  neighbour changed, weak matches); "✓ Confirmed" as a fact when confirmed; buttons **Open scene**, **▶ Listen**,
  **Mark choices** (or "Edit choices" with "2 choice lines" / "No choices" as a fact); then "Lines N", each line a
  button with its time, script text and "weak match" when weak.
- **Mark choices** opens, in the panel: the "No choices" checkbox (saves on change), the "Choice lines" field
  (`event:order`, comma separated; disabled with the reason "No choices is ticked" while ticked) and **Save choice
  lines**. Each save: toast with Undo.
- **A line** (from the panel's list or a plot dot): "Line 4"; "0:52 in 0:38 to 1:24"; the frame; Script and Heard;
  the "This line leads to a choice" checkbox (saves on change, toast with Undo); **Open at 0:52** (`/scene/<s>?at=`)
  and ▶ Listen; "← Back to 0:38 to 1:24"; a closed "Match details" fold with the score.
- **A leftover** (the approved change): the **same decision block as the queue's gap card** (ADR 0092, ADR 0090's
  leftover page): the player over the leftover ±2 s (`GET /media/leftover/<chapter>/<start>-<end>/preview`), one line
  per neighbour, the spoken-lines fact, and the five choices of equal weight: Add to the scene before, Add to the
  scene after, Make it a scene, Nothing to describe here, Skip for now. None is primary and focus starts on the
  player (ADR 0090). The four post `POST /api/leftover/<chapter>/<start>-<end>`; Skip for now posts `POST
  /api/queue/skip`. Each answers with ADR 0090's toast and Undo; the chapter page stays and redraws (the leftover
  becomes a scene block, a skipped block, or joins a neighbour); the leftover
  page returns to `/`, the chapter stays where the maintainer is (decided: the choice stays on the chapter page). "Open leftover" links to the leftover page for
  trimming.
- **A skipped stretch:** its range, "Skipped", a frame, "Nothing to describe.", and a History link to its row
  (ADR 0090). The board shows ▶ Listen here, but the listening room needs a scene, so it is left out.

### Controls, old → new
| Today | New |
|---|---|
| Review dN-sNNN → (primary), its reason | Review next →; the reason only while disabled ("Every scene is confirmed") |
| `#whole` Whole chapter, `#axis-range` | the strip's head; disabled with "Not zoomed" |
| strip blocks, drag to zoom (`#zoom-band`) | unchanged; a click selects into the panel |
| `#acceptance` plot | dropped; its flag is the scene panel's note |
| `#alignment` plot (dots, arrow keys, Enter) | inside the closed Timing details fold, unchanged keys |
| `#scene-list` rows: scene link, pill, line count, Mark choices / Edit, Listen | the whole row selects; ▶ Listen on the row; Open scene, Mark choices, the line count in the panel |
| inline choice-mark inputs (No choices, the keys field, Save choice lines) | in the panel under Mark choices |
| `#panel` line panel (order, scene, score, time, script, heard, frame, Open scene at this moment, Listen to this scene, the line's choice box) | the line view of the panel; score in Match details |
| `#notes` | above the strip, unchanged |
| rail To do, Links (The story bible, Whole chapter) | dropped; Story bible in the header nav |
| How this page works | closed fold under the header, with the footage and coverage sentence |
| kicker "Chapter d1 · 8:40 of footage", summary line | kicker "Chapter"; the pill and one muted count; footage and coverage in the fold |

### Data and endpoints
`GET /api/chapter/{chapter}` (gains `leftovers` and `skipped` from ADR 0090; its `acceptance` deltas stay, and
`chapter.js` words an out-of-band one as the scene's note, "The run moved the start 0:41 from your border"), `GET /api/chapter/{chapter}/runs`, `GET /api/chapter/{chapter}/line/{event}/{order}`, `POST
/api/chapter/{chapter}/choices` (unchanged; Undo posts the previous mark), and ADR 0090's leftover endpoints and ADR
0092's skip. The page's selection is in the URL hash (`#s=d1-s003`, `#l=d1:4`, `#x=412.500-453.500`) so a reload keeps
it. **Depends on ADR 0090 and 0092** for the leftover block; until they land
the leftover rows are absent and the panel has three kinds.

### Keyboard and narrow
The row buttons and strip blocks are Tab stops; Enter or Space selects; the alignment plot keeps ← → and Enter. Esc in
the panel returns focus to the selected row. Narrow (below 60rem): the header, the strip, the list, and the panel
inserted under the selected row; Timing details stays closed.

## Build order
After **ADR 0091's foundation** (inventory, `design-check.mjs`, the skill, `--step--2`, `--fleet-conflict`) and its
AA-failures PR, and after ADR 0092's queue PR (its Undo toast and its return to `/` are used here). Each page is one
PR through the `fleet-design` skill's five steps (the mockup steps are done: these boards), each deleting its
`styleguide.DRIFT` entries. The order is ADR 0091's approved order:

1. **Shared toast helper** with the first page's PR: `toast(message, {undo})`, the U key, the inventory entry.
2. **Borders** (no server change).
3. **Listening room** (`speech-rate/undo`; the heard set; Save edits).
4. **Pass 2** (`review` action, `Store.add_many`).
5. **Chapter** (after ADR 0090 for the leftover block; the panel works without it).
6. **Names** (no server change).
7. **History** (`/api/correction/{id}/undo`).

Listen and pass 2 share the importance rule; if the maintainer changes it, both PRs follow.

## Verification
- **pytest (each red without its change):**
  - `review` action: all three rows in one transaction; a bad verdict writes nothing (no `pass2` row either);
    importance left out when incomplete; the texts row always written; a mutation that commits per row fails the
    "nothing written" test.
  - `Store.add_many`: an exception mid-list leaves no row.
  - `/api/correction/{id}/undo`: copies the reverted row; 409 when the revert is not the newest on its target; 400 on a
    non-revert and on the names target; mirrors places for `place`/`bible`.
  - `/api/speech-rate/undo`: restores the earlier file, deletes when there was none, 409 when the file changed.
  - pass 2 page markup: no importance option pressed without a saved row; a saved answer carries `data-saved`.
  - listen shell: `data-pass2-sha`; no `#speech-plan`/`#speech-log`; one `.btn.p`.
  - chapter shell: no rail; Queue and Story bible in the nav; no `#acceptance` element.
- **Browser** (headless Edge through `cdp.mjs`, demo data):
  - `listen-check.mjs`: play through, every text gets ✓ heard, the primary turns into Mark texts reviewed, it marks,
    Undo reverts; an edit makes Save edits appear and disables the primary with its reason; a reload keeps heard.
  - a new `pass2-check.mjs` (joins `scripts/check.sh`'s `review_js` loop): 1 moves to the next text without a verdict;
    J/K; E/D; Save review saves all three and Undo reverts them; nothing pressed on load.
  - `browser-check.mjs`: borders error on the End row; save returns to the queue with Undo; history Revert, its toast
    and Undo.
  - `names-check.mjs`: card answers are pressed segments; one primary with a row open.
  - a chapter check: row selection, panel kinds, Mark choices with Undo, the acceptance note on a demo scene moved
    out of band, the leftover block (once ADR 0090 lands).
- **design-check:** all seven rules pass on the six pages with their drift entries deleted; rule 5 is shown red by a
  mutation that presses the model's importance on load, and green on a saved verdict with `data-saved`.
- `scripts/mutate.py` on the heard rule (a Speak counting as heard), the verdict-advance rule, and the undo's
  newest-row check. `scripts/check.sh` in full. `capture.mjs` before/after screenshots, both themes, 1440 and 390.

## Risks
- **Importance gating adds clicks** on every box and quiet-moment text (rule 4's price). If the maintainer declines
  it, the texts row keeps the model's value unless changed (today), and the importance row is written only when all
  are answered.
- **Heard depends on the simulation's events.** A text whose event never fires (cut off by a seek, a pacing mode that
  skips it) blocks the primary. Mitigated: Play from here and Keep listening reach it; the count names how many are
  left. If a case appears that cannot be heard, the primary needs an escape, which this spec does not add.
- **An automatic speech-rate save** may write a rate from a short, unrepresentative pass. Mitigated by Undo and by
  needing a full pass (the `pass` event).
- **A pass 2 edit marks texts reviewed** before everything is heard (existing behaviour, kept). The pill tells the
  truth; the queue counts it reviewed.
- **The revert-undo copy** writes a row with a reason that the export ignores; History shows it as a new row, which is
  honest but makes the table longer.
- **Two requests for Save edits** can half-succeed; the toast and the dirty count say which part is still unsaved.
- **The chapter page waits on ADR 0090 and 0092** for the leftover block; its PR can merge before with three panel
  kinds.
- **One-at-a-time pass 2 hides the other texts.** The list beside it and the "4 of 7" count keep the whole in view.
