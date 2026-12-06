# Pass 2 v2: typed entries, dialogue as input, importance, a chapter story bible (design)

**Status:** Proposed (2026-12-04). ADR [0067](../../adr/0067-pass2-v2-typed-entries-dialogue-importance-bible.md).
**Builds on:** ADR 0053 and its design (`docs/superpowers/specs/2026-12-03-pass2-design.md`), which this replaces in
the parts ADR 0067 names; ADR 0066 (the release bar, branch docs/ideal-player-experience); 0042 (pinned model), 0046
(review app), 0048 (segmenter, `lines.json`), 0052 (shots and pass 1 results), 0055 (rules shared with the listening
room, branch feat/listening-room), 0063 (PC compute), 0065 (box detector, branch docs/box-detector).
**Maintainer decisions carried (2026-12-04, Q2-Q6, "yes to all"):** dialogue is input, never copied; an importance
tag per description, model-proposed and maintainer-confirmed until agreement is measured; a chapter story bible step
before pass 2; the model chosen by a comparison spike off the PC; one output with an entry type per moment. Also:
movies go through pass 2 (no hand-described movies), and pass 2 does not depend on box timing (ADR 0065).

All examples below are invented placeholder text, not the game's.

**The rule that runs through everything: code owns IDs, timestamps, anchors and boundaries; models fill text fields
(and the one `importance` field) only.**

## 1. Goal: the ADR 0066 bar items pass 2 v2 serves

| Bar item (ADR 0066, branch docs/ideal-player-experience) | What v2 provides |
|---|---|
| No scaffolding spoken (0066:24) | A code guard on every text field (section 6), and the mod/room guard test (section 9) |
| Don't repeat dialogue or on-screen text; read dialogue as input, never copy (0066:25) | Dialogue in the bundle (section 2); the 6-word check stays (section 6) |
| Every description tagged `essential` or `detail` (0066:27) | `importance` on `box` and `silent` entries; fixed by type on the others (section 5) |
| A wrong description blocks release; accuracy sampled (0066:28) | Accuracy verdicts in the review queue (section 8) |
| History and verbosity (0066:30-31) | Every entry has a stable `id` and `seq` (play order) and an importance the mod can filter on |
| Orientation before the first voice (0066:34) | The `orientation` entry, with names limited to those shown before line 1 |
| Essential plays during the held box; detail on F (0066:35) | `box` entries with importance |
| Movies: card, silences, pause for essential overflow, recap (0066:40) | `card`, `silent` (with `room` and a `pause-needed` flag), `recap` entries |
| No-dialogue stretches paced by shots (0066:44) | `silent` entries, one per shot run in a long stretch |
| Choice context before the options (0066:47) | The `choice` entry |
| Story bible: full first, brief after; names on reveal (0066:50) | The bible step (section 3) and per-entity `first_here` / `refer_as` in the bundle |

Not pass 2's job: speaker names at boxes (mod#1408, the mod's rule), holding the box or pausing the movie (the mod),
true box times (ADR 0065).

**Related work** (from a research pass, 2026-12-04; abstracts checked, full texts not, so specifics are
[NEEDS VERIFICATION]). A vision model's notes turned into AD text by a language model, our pass 1 then pass 2, is an
established two-stage design (AutoAD-Zero, arXiv 2407.15850; MM-Narrator, 2311.17435; LLM-AD, 2405.00983), and
Shot-by-Shot (ICCV 2025, arXiv 2504.01020) builds training-free AD per shot, as our join does. AutoAD III
(2404.14412) conditions on a character bank, the nearest thing to our story bible; gating names on the game's
reveals is not something these abstracts describe. Describe Now (2411.11835; 20 blind and low-vision users) found the
preferred amount of detail varied by video, which supports brief/full tiers on demand.

## 2. Inputs: the scene bundle (built by code)

v1 never sent the script text (2026-12-03 spec:96-98). v2 sends it. Every input is `derived` or `footage`-derived
text (GLOSSARY.md:38-41) and stays on the maintainer's backends: the PC's footage folder, and the maintainer's own
Colab (`colab2`, cleared for `derived`, ADR 0029:46-47) or Google Cloud project for model calls (section 7).

| Bundle field | From |
|---|---|
| `scene`, `kind` (`evt` / `movie`), `start`, `end` | `<chapter>/borders.confirmed.json` (2026-12-03 spec:41) |
| `shots[]`: `{shot, start, length}` and the merged pass 1 observations (`setting`, `people[]`, `actions[]`, `on_screen_text[]`, `camera`, `confidence`) | `<scene>/manifest.tsv` and `<scene>/pass1/<shot>-<piece>.json` (ADR 0052; schema `worker/src/fleet_worker/schemas/pass1-v2.json:7`) |
| `dialogue[]`: every script row of the scene in table order: `key` (`event:order`), `speaker_as_shown`, `text`, `voiced`, `t`/`end` when placed, `placed` | `script-table.jsonl` (`docs/script-table.md:10-19`; label and speaker per 2026-12-03 spec:46), `<chapter>/lines.json` (ADR 0048) for times |
| `speaker_as_shown` | `<chapter>/names.json`: the name from `shown_from` on, the box text before it (ADR 0055 item 6, branch feat/listening-room) |
| `entries[]`: the skeleton (section 5): `id`, `type`, its anchor, `room` in seconds and `fits_chars` (room x speech rate) where timed, the shot ids it covers, and `refer_as` per entity | code (section 4) |
| `bible[]`: the confirmed entities seen in this scene: `id`, `label`, `full`, `first_here` (this scene holds the entity's first appearance in chapter order), `first_entry` (the entry id holding it) | `<chapter>/bible.json` (section 3) |
| `card` (optional context card) | `<scene>/card.json` (2026-12-03 spec:46) |
| `choices[]`: keys of choice lines | `script-table.jsonl` optional `choice` field, or the review app's marks (open question 1) |

`refer_as` is computed per entry and entity: the entity's name if its speaker's name is shown by that entry's anchor
(the v1 shown-names rule, 2026-12-03 spec:71-75), otherwise its bible `label`. The model is never asked to decide
whether a name is revealed. Lines not in `lines.json` (unvoiced, untaken branches) are in `dialogue[]` with
`placed: false`, because the mod reads unvoiced lines aloud too (ADR 0055 "Readings": unvoiced lines are unplaced).

A scene with a missing input (a pass 1 result, `lines.json`, a confirmed `bible.json`, a confirmed `names.json`) is
skipped with its reason, as in v1 (2026-12-03 spec:49-50). v2 adds the bible and names to the list: v1 ran without
`names.json` and named nobody (spec:77); v2 needs it because the bible links entities to speakers.

## 3. The story bible step (`bible-v1`)

> **Superseded (proposed) by ADR 0072** and `2026-12-04-speaker-first-bible-design.md`: the cast comes from the
> script's speakers and the shots from line timing; the model only describes. Kept below as the record of v1-v3.

**Why a step of its own:** one call per scene can't know that the hooded woman in scene 12 was fully described in
scene 3. Napkin: a chapter of ~40 scenes x ~20 shots x ~150 tokens of pass 1 text is ~120k tokens
[NEEDS VERIFICATION: scene and shot counts for chapter 1], beyond a sensible `num_ctx` for an 8B model on 16 GB. So
the bible is built **rolling**: one call per scene, in chapter order, each seeing the bible so far.

**Command:** `fleet-pass2 bible --data <footage> --chapter ch1 --table <dir>` (same package and Ollama client as
`run`). Writes `<chapter>/bible.draft.json`.

**Per-call input (code):** the scene's shots with pass 1 `people[]` and `setting`, numbered by code (`shot:person`
refs); the scene's `dialogue[]` with `speaker_as_shown` (so a visible person can be linked to a speaker); the bible
so far (`id`, `kind`, `label`, `full`); the allowed `speaker` values (the speakers in `names.json`).

**What the prompt says (`bible-v1`):** describe appearance and place, not story or intent; never use a name in
`label` or `full` (names attach only through `speaker`); for each person or place in this scene, either match it to an
existing entity id or propose a new one; a label is a short descriptor a listener can recognise ("the hooded woman");
link a person to a speaker only when the dialogue makes it clear.

**Model answer:** `{matches: [{ref, entity}], new: [{refs: [ref...], kind: "character"|"place", label, full,
speaker: <allowed>|null}]}`. Code assigns the new ids (`char-01`, `place-01`, in order of first appearance), records
appearances, and never lets the model name an id.

**Output (`bible.draft.json`, then `bible.json` after review):**
```json
{"schema": "bible-v1", "chapter": "ch1", "inputs_sha256": "...", "model": "...", "model_digest": "...",
 "entities": [{"id": "char-01", "kind": "character", "label": "the hooded woman",
               "full": "A tall woman in a grey hooded cloak, a sealed letter at her belt.",
               "speaker": "spk-03", "first": {"scene": "e01_010", "shot": 4},
               "appearances": [{"scene": "e01_010", "shots": [4, 5]}]}]}
```
The draft also carries `"reference": null` and `"skipped": [{"scene", "reason"}]` (always written, `[]` when none):
skipped: scenes whose model call failed; the review page shows them before Confirm. The CLI exits 3 when any scene
was skipped (draft still written) and 1, writing nothing, when no scene answered.
Caps (provisional): `label` 40 characters, `full` 200.

**Validation (code, one repair retry, as v1):** every `ref` exists and is used at most once; every `entity` exists;
`speaker` is an allowed value or null; texts non-empty and within caps; no guarded name (v1 rule, spec:76-77) in
`label` or `full`; no 6-word script run; the scaffolding guard; labels unique in the chapter (case-folded).

**Review flow (fleet-review, `/chapter/{chapter}/bible`):** one row per entity with its first frame, label, full,
speaker link and appearance count. The maintainer edits text, merges two entities, splits one (by appearance), fixes
the speaker link, then **Confirm** writes `<chapter>/bible.json` atomically. Every action is a corrections-log row
against the draft's hash (ADR 0046:17-19). The same caps and checks apply to edits. A later edit makes the chapter's
pass 2 results stale (the bundle holds the bible slice, so its hash changes). Queue reason: "bible not confirmed".

## 4. The join (code)

Kept from v1: snap forward with T for `evt` box entries; the line before the gap for movies, with `at`, `gap` and
`firstLineAt` from the movie's first frame (2026-12-03 spec:54-70); `occurrence` as an input (ADR 0055 item 4); the
`join-low` flag. Changed:

- **Orientation, not summary.** Shots before line 1 no longer all collapse into the summary (spec:61). The orientation
  is written from the shots up to line 1 minus T, but if that opening is a long silent stretch (below), its shots
  also get `silent` entries.
- **Silent stretches.** A stretch is the time from one voice end (or the scene start) to the next voice onset (or the
  scene end). In a stretch of at least `silent_min` seconds (config, provisional 6.0), shots become `silent` entries:
  one per shot, a shot shorter than `silent_shot_min` (config, provisional 2.0 s) merged into the one before. A
  shorter stretch in a movie gives one `silent` entry (v1's per-gap entry); in an `evt` scene its shots snap to box
  entries as v1.
- **Without box times (ADR 0065 not built):** in `evt` scenes the recorded gap after a voice includes the recorder's
  wait at the open box, so a long gap may be a wait, not engine time. Such entries get `estimated: true` and the
  `silent-unsure` flag; the reviewer keeps or drops them. When `<chapter>/boxes.json` exists and matches
  `lines.json`'s hash, the stretch runs from `box_close` to the next `box_open` and the flag is not raised. Pass 2
  reads the file when present and never requires it.
- **Anchors.** `evt` silent entries carry `after` (the key of the last line before, or null) and `offset` (seconds
  from that box's close, which the mod knows as the A press; estimated from the voice end without box times). Movie
  silent entries carry `at` from the first frame. All carry `room` (seconds to the next voice or the scene end).
- **Choices.** A `choice` entry is anchored on the choice line's key; its shots are those the box entry of that line
  would get (the entry replaces the box entry there, so one line has one description).
- **Card and recap** (movies) have no shots of their own: the card is written from the whole movie, the recap from
  the movie's other entries.
- **Order.** Code sets `seq`, the play order the history key steps through.

## 5. Output: entry types, schema and caps

Allowed types per kind: `evt`: `orientation` (exactly 1), `box`, `silent`, `choice`. `movie`: `card` (exactly 1),
`silent`, `recap` (exactly 1).

| Type | Anchor (code) | `importance` | brief cap | full cap | Played (ADR 0066 target) |
|---|---|---|---|---|---|
| `orientation` | scene start | fixed `essential` | 120 | 400 | Before the first voice |
| `box` | `key` (`event:order`), `label`, `occurrence` | model proposes | 120 | 200 | Essential: during the held box; detail: cue, then F |
| `silent` | evt: `after` + `offset`; movie: `at`; both `room` | model proposes | 100 | 200 | At its time; movie essential that doesn't fit pauses the movie |
| `choice` | `key` of the choice line | fixed `essential` | 120 | 200 | Before the options; F repeats |
| `card` | before the movie | fixed `essential` | 150 | 400 | Before playback |
| `recap` | after the movie | fixed `detail` | 200 | 600 | On F after the movie |

Caps are characters, provisional, config keys like v1's (ADR 0055 item 1); v1's summary and line caps carry over to
`orientation` and `box`. Napkin: 120 characters at the provisional 15 characters per second (2026-12-03 spec:111) is
8 s; at an experienced reader's ~300 words per minute (~25 characters per second) about 5 s.

**What the model returns (`pass2-v2`):** `{entries: [{id, brief, full, importance?}]}`. `importance` only for `box`
and `silent` ids. Code merges the answer into the skeleton.

**`<scene>/pass2.json` (machine output, derived, local):**
```json
{"schema": "pass2-v2", "scene": "e01_010", "kind": "evt", "key": "...", "model": "...", "model_digest": "...",
 "prompt_version": "pass2-v2", "names_sha256": "...", "bible_sha256": "...", "flags": [],
 "entries": [
  {"id": "orientation", "seq": 1, "type": "orientation", "importance": "essential", "shots": [1, 2],
   "brief": "Night. A crowded tavern.", "full": "..."},
  {"id": "box:e01_010:12", "seq": 2, "type": "box", "event": "e01_010", "order": 12, "label": "...",
   "occurrence": 1, "shots": [3], "importance": "essential", "brief": "A hooded woman sits down across from him.",
   "full": "..."},
  {"id": "silent:1", "seq": 3, "type": "silent", "after": "e01_010:14", "offset": 1.2, "room": 9.5,
   "estimated": true, "shots": [6], "importance": "detail", "brief": "Smoke over rooftops.", "full": "..."}]}
```
Movie entries use `at`/`gap`/`room` and the scene keeps `firstLineAt` (v1). `scene-card.json` (the export for the
mod, 2026-12-03 spec:121-124) gets the same entries minus `shots`, `estimated` and model fields, with
`"schema": "scene-card-v2"`, written only from reviewed state.

## 6. Validation (code; one repair retry; shared rules)

Each rule returns a path and a code, as v1's do (ADR 0055 item 5); the copies in pass 2 and fleet-review stay pinned
by golden files.

1. **Keys:** the answer's ids are exactly the skeleton's: none missing, none extra, none twice.
2. **Fields:** exactly `id`, `brief`, `full`, plus `importance` on `box`/`silent` ids and on no other.
3. **Importance present:** `essential` or `detail` on every `box` and `silent` entry.
4. **Caps:** every text non-empty (not only spaces) and within its type's caps; `brief` no longer than `full`.
5. **Copy check:** no run of 6 or more consecutive script words, across line ends (v1 rule, spec:106-107; ADR 0055
   "Readings"). The script is the whole scene's `dialogue[]`, not only placed lines.
6. **Scaffolding / ID guard:** no text contains an entry id, a line key, an event id pattern, an entity id
   (`char-NN`, `place-NN`), "line" or "box" followed by a number, a speaker id, braces, angle brackets, or a
   placeholder word (`TODO`, `TBD`, `N/A`, `null`, `undefined`, `???` unless the box itself shows it). The patterns
   live in one list shared with the mod's guard test.
7. **Names only after reveal:** a guarded name in a text is allowed only if shown by that entry's anchor:
   `orientation` and `card`: names shown strictly before line 1 (v1's `summary_before_line1` becomes true for these);
   `box`/`choice`: up to and including the line; `silent`: up to `after`; `recap`: up to the scene end.
8. **Types per kind:** the skeleton obeys section 5's counts (a code bug, not a model error, if not).

A scene that still fails after the retry is reported failed; its old `pass2.json` stays (v1, spec:108). Flags (rank,
never block): `join-low` (v1), `silent-unsure`, `pause-needed` (an essential `silent` brief longer than `room` minus
the margin at the speech rate), `gap-overflow` (the same for `detail`), `choice-unknown` (a scene whose table has no
choice data and the maintainer has not marked it as choice-free).

**Cache key:** SHA-256 of the bundle (which now holds dialogue, names-derived `refer_as` and the bible slice), the model
digest and the prompt version (v1 rule, spec:109-110; ADR 0012).

## 7. Prompts (what they're told)

**`pass2-v2`:** you describe a scene for a blind player who hears every line of dialogue. You get the shots in time
order with what pass 1 saw, the dialogue in order with who speaks, the entries to write and the room each has.
Describe what the audio doesn't carry: who appears, what they do, where, what changes, and on-screen text that
carries story. Don't restate what a line says. When a line refers to something visible ("look at that"), say what it
is in the entry that line belongs to. Never quote the dialogue. Refer to a person or place exactly as `refer_as`
says; when `first_here` is true, give the bible's full description in that entry's `full`, otherwise the label.
Present tense, no interpretation of feelings beyond what's visible. `essential` means a player who misses it loses
the story; otherwise `detail`. The orientation says where and when and who is present. The card says what the movie
shows overall and includes anything essential the silences may not hold; the recap retells the movie's entries in
order. A choice entry says what the player needs to know to choose, not which option to take. Fit `brief` into
`fits_chars` where given.

**`bible-v1`:** section 3.

Both run with `"think": false` on a model whose card lists no `thinking` capability (ADR 0042:23), `use_mmap=false`
and an explicit `num_ctx` (CLAUDE.md, local AMD rule; applies to Ollama anywhere).

## 8. Review-queue changes (fleet-review)

- **Pass 2 panel** (v1, spec:128-135) shows entries by type and `seq`, with each type's anchor and caps.
- **Importance confirmation** (reference scenes, ADR 0066:20, mod#1025 item 6): a two-way toggle per `box`/`silent`
  entry; **Confirm** records the confirmed value beside the model's in the corrections log. Queue reason
  "importance unconfirmed" on reference scenes, and on every scene until the model's tag is trusted.
- **Agreement metric:** on the confirmed entries of the reference set, per model and prompt version: **essential
  recall** (of the entries the maintainer marks essential, the share the model marked essential) and **Cohen's
  kappa** on both labels. **Proposed threshold:** at least 60 confirmed entries, essential recall >= 0.95 and
  kappa >= 0.6. Recall weighs most because a missed essential is the error the player can't recover from; kappa
  stops "everything essential" from passing. Napkin: with ~30% essential, 60 entries hold ~18 essentials, and
  17/18 = 0.94 fails, so in practice the bar means no missed essential in the set. Kappa on 60 items has a wide
  interval (about +/-0.2 [NEEDS VERIFICATION: the exact interval]), hence a floor, not an estimate. A new model or
  prompt version starts untrusted.
- **Accuracy sampling:** a verdict per entry, `correct` / `wrong` / `unsure`, with the entry's shots' frames beside
  it. Reference set: every entry. Other scenes: a random 10% of entries per chapter (at least 20). Any `wrong` in a
  sample sends the chapter to full review. Napkin (rule of three): 0 wrong in 60 reviewed entries bounds the wrong
  rate below ~5% at 95% confidence; 0 in 300 bounds it below ~1%. Edits of a `wrong` entry are training data
  (ADR 0046:23-24).
- **Bible page** and "bible not confirmed" (section 3). **Choice marks** on the chapter view when the table has no
  choice data (open question 1).
- **Flags as queue reasons:** `silent-unsure`, `pause-needed`, `gap-overflow`, `choice-unknown`, plus v1's.
- **Spike mode** (section 10): two outputs per scene shown as A and B, blind.

## 9. How each entry type is consumed

| Type | The mod (target, ADR 0066) | The listening room (simulates the bar, ADR 0066:65) | Interim while the mod lacks a capability |
|---|---|---|---|
| `orientation` | Spoken before line 1 (mod#1424) | Before the first voice | After line 1's voice (player model `summary_when`) |
| `box` essential | Plays while the box is held; second A skips | Held box simulated | On demand: cue, then F (ADR 0055 amendment 2a) |
| `box` detail | Cue; F reads brief, hold F full | Same | Same |
| `silent` evt | At `offset` after the A press on `after` | At the offset; `estimated` marked | Same |
| `silent` movie | At `at`; essential that doesn't fit pauses the movie (mod#1356) | Pauses the video | Detail plays if it fits; essential goes in the card (research note, Appendix B) |
| `choice` | Before the options; F repeats | Before the options | Before the options; F blocked by mod ADR 0031's rule (ADR 0066:16) |
| `card` / `recap` | Before playback / on F after | Same | Same |

All types: history steps by `seq`; verbosity filters on `importance` (off / essential / every / full = `full` text).
The mod's guard test and the room both run the scaffolding list (rule 6) over every spoken string. The room's
`pass2rules.py` (`LINE_FIELDS`, `review/src/fleet_review/pass2rules.py:21`, branch feat/listening-room) and its golden
files gain the v2 shape.

## 10. The model comparison spike (Q5)

- **Contestants:** the pinned `qwen3-vl:8b-instruct` (`worker/src/fleet_worker/models.lock`), text only, against
  **`qwen3:30b-a3b-instruct-2507`** at Q4: same family and prompt habits as the pinned model, an Instruct (no
  thinking) edition so ADR 0042's refusal passes, and a mixture of experts with ~3B active parameters, so it should
  run near 8B speed. [NEEDS VERIFICATION: the Ollama tag name, that its card lists no `thinking`, its ~19 GB Q4 size,
  tokens per second on an L4 and on a T4 with CPU offload.] Fallback if no 24 GB GPU is available: `gemma3:12b`
  (fits a 16 GB T4) [NEEDS VERIFICATION: size, no `thinking`].
- **Where:** the 8B arm and the bible on the maintainer's laptop (RTX 4070 laptop GPU, 8 GB; a maintainer-owned
  machine, so `derived` data may go there; it ran 20 of chapter 1's 21 pass 1 pieces, docs/learning-log.md:666-684);
  the 30B arm on the maintainer's own Colab (`colab2`) or a Google Cloud GPU on the credits (an L4 needs the quota
  still pending), since about 19 GB does not fit 8 GB [NEEDS VERIFICATION: whether CPU offload on the laptop is
  usable for an MoE with ~3B active parameters]. Never the PC (ADR 0063). Bundles are copied to the runtime's `/tmp` and deleted after, as clips are
  (ADR 0039:78). Code is the same `fleet-pass2 run --ollama-url`.
- **Scenes:** 2-3 reference scenes: one `evt` with references to things on screen and a choice if one exists, one
  movie, one with a long silent stretch if available. Both contestants also build the bible for those scenes' chapter
  slice; the bible is confirmed once and both pass 2 runs read the same confirmed bible.
- **Scoring (blind; A/B order random per scene; the mapping sealed in `spike-key.json` until scoring ends):** per
  entry: accuracy (correct / minor error / wrong), repeats dialogue (yes/no), resolves a reference (yes/no/n.a.),
  importance agrees with the maintainer (yes/no), listenability 1-3 heard in the room, and the right person
  (refers to the person on screen by the right `refer_as`, in the spirit of AutoAD III's CRITIC character metric).
  Code adds: name leaks before the reveal (rule 7, counted before the retry), fit (a brief that does not fit its
  `room` or hold at the speech rate, in the spirit of MTG-AD, arXiv 2610.39955), validation failures before and after
  the retry, cap hits, seconds per scene, peak VRAM.
- **Considered, not in the spike:** Shot-by-Shot's protocol of several candidates per entry with the reviewer picking
  one. It would also suit the reference-scene review later (best-of-3 from the winning model), at three times the
  model time; recorded as an option, not built.
- **Decision rule:** fewer `wrong` wins. On equal `wrong`, the larger model must beat the 8B by at least 15% on the
  summed per-entry score to justify a new download and pin; otherwise the 8B stays. The winner is pinned in
  `models.lock` and recorded in a new ADR (as 0053's trade-off row said a text model would be).

## 11. Migration from v1

No v1 machine output exists: pass 2 v1 was designed and its rules built in fleet-review, but no runner is merged
(`main` has no `fleet-pass2`). The v1 data that exists is the listening room's hand drafts, `<scene>/pass2-draft.json`
(`review/src/fleet_review/listen.py:70`, branch feat/listening-room). A one-shot converter in fleet-review:

- keeps the v1 file as `pass2-draft.v1.json` (never deleted);
- maps `summary` to `orientation` (evt) or `card` (movie); evt line entries to `box` entries; movie line entries to
  `silent` entries keeping `at`/`gap`;
- leaves `importance` unset and new types (`choice`, `recap`, long-stretch `silent`) empty; a draft may hold empty
  text and unset importance (drafts already allow empty, ADR 0055 "Edits"), the export refuses both;
- corrections-log rows on the v1 hash stay in the log and are not shown (ADR 0055 item 7).

The reader accepts `schema` absent (v1) or `pass2-v2` during the change; the export writes v2 only.

## 12. Failure modes

| Failure | Effect | Handling |
|---|---|---|
| Model copies dialogue or names someone early | Spoiler or redundancy | Rules 5, 7; retry; then the scene fails and the old file stays |
| Model writes a plausible but wrong description | Release blocker (ADR 0066:28) | Accuracy sampling; full review on any `wrong` |
| Model marks essential as detail | Player misses story | Confirmation until trusted; recall-first threshold; importance in the sample after |
| Bible merges two people or splits one | Wrong "first appearance" | Bible review (merge/split); staleness forces a rerun |
| A long `evt` gap is really the recorder's wait | A `silent` entry the player never has time for | `silent-unsure`; the reviewer drops it; ADR 0065 removes the cause |
| Movie essential text has no room | Overlap or loss | `pause-needed`; card carries it until mod#1356 |
| No choice data | No `choice` entry | `choice-unknown` flag; marks in the review app |
| Scene bundle beyond `num_ctx` | Truncated input, bad text | Code measures the bundle's tokens and refuses over budget [NEEDS VERIFICATION: largest scene's size] |
| Colab disconnect mid-run | Partial chapter | Per-scene results and the cache key make reruns skip finished scenes |
| `names.json` or `bible.json` edited after a run | Stale text | Their hashes are in the bundle; the scenes rerun |

## 13. Test plan (each fails without its rule)

| Rule | Test |
|---|---|
| Keys exact (6.1) | An answer missing one id, one extra, one twice: each rejected with its path |
| Fields (6.2) | `importance` on an `orientation` id; an unknown field: rejected |
| Importance present (6.3) | A `box` entry without it: rejected |
| Caps (6.4) | A `silent` brief of 101 characters; a brief longer than its full; spaces only: rejected |
| Copy check (6.5) | A 6-word run spanning two script lines, including an unplaced line: rejected; 5 words pass (v1 golden cases kept) |
| Scaffolding (6.6) | "line 12", an entry id, `char-01`, `{name}`, `TODO`: each rejected; "a box of letters" passes |
| Names after reveal (6.7) | A name in the orientation when its reveal is line 1: rejected; the same name in line 1's box: passes |
| Types per kind (6.8) | A movie skeleton with an `orientation`: code error |
| Silent stretches (4) | A 7 s stretch with three shots gives three entries; a 5 s one snaps to boxes; a 1 s shot merges |
| Box times optional (4) | Without `boxes.json`: `estimated` and `silent-unsure`; with a matching one: neither; with a stale hash: ignored |
| `refer_as` (2) | Before the reveal the label, from the reveal line on the name |
| Bible ids (3) | A model answer naming a new id is rejected; code numbers new entities in order of first appearance |
| Bible names (3) | A name in `label`: rejected |
| Staleness | Editing `bible.json` changes the scene's cache key |
| Agreement metric (8) | Fixed confirm sets give the expected recall and kappa; 59 entries never report "trusted" |
| Migration (11) | A v1 draft converts; the export refuses its unset importance; the v1 file remains |
| Shared rules | Every new rule has a golden file run by both pass 2 and the room (ADR 0055) |

Mutation check with `scripts/mutate.py` on rules 6.1-6.7 once built.

## 14. Open questions (each with a recommendation)

Answered by the maintainer 2026-12-04: "yes to all" below, adding that the laptop contributes compute too (pass 2
and the bible run on the laptop when the chosen model fits its 8 GB, otherwise on Colab).

1. **Where do choice points come from?** The table format has no choice field (`docs/script-table.md:13-19`).
   Recommend: an optional `choice` field written by the exporter from the game's event data; until then the
   maintainer marks choice lines in the chapter view, and `choice-unknown` keeps unmarked chapters in the queue.
2. **Where does pass 2 run after the spike?** v1 said the PC (2026-12-03 spec:32-33); ADR 0063 keeps the PC for
   other work. Decided: the laptop when the chosen model fits its 8 GB, else the Colab path as the spike, started by hand per chapter, until the broker can sign
   `derived` links; the PC only when the maintainer says so.
3. **`silent_min` and `silent_shot_min`?** Recommend: start at 6.0 s and 2.0 s and tune them on the reference scenes
   in the room, as T was.
4. **Is the trust threshold right?** Recommend: adopt it as proposed (recall >= 0.95, kappa >= 0.6, n >= 60) and
   revisit after the first chapter's confirmations.
