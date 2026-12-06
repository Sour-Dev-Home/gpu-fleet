# The speaker-first story bible: the cast from the script, the shots from line timing, the model only describes

**Status:** draft for the maintainer's review (2026-12-04). **ADR:** 0072 (Proposed), superseding the bible step of
ADR 0067 and section 3 of `2026-12-04-pass2-v2-design.md` (a model-proposed rolling bible). **Branch:**
feat/pass2-v2. **Keeps:** the `bible-v1` document shape, so pass 2, the listening room and the bible page read the
result unchanged.

## 1. Why

The rolling bible asked a text model to decide **who is who** from pass 1's one-line descriptions of every person in
every shot. On ch1 (5 scenes, 63 shots, 191 person sightings; 2026-12-04) every version failed:

| Run | Result |
|---|---|
| v2, 8B / 14B | 3 / 7 entities; s007 (112 sightings), s002 (46) and s008 (Russell) empty: an empty answer was valid |
| v3 (every sighting must be used), whole scenes | both models lumped everyone into one or two entities, then answered empty after the repair |
| v3, parts of 15 sightings | 14B: 24 characters, nearly one per sighting; 8B: 8, one "prone figure" in every scene and 4 different people linked to "Man Living on Street" |

Two models failing in opposite ways means the input lacks the signal. Descriptions drift between shots ("dark hair",
"dark blue hair"), so identity cannot be read from them. The identity signal is in the **script**: every line has a
speaker (`speakerName`), and the segmenter knows when each line starts in the footage (`lines.json`). The review
page's "Characters in the script" cards are already built from exactly that.

## 2. The new step

`fleet-pass2 bible` keeps its command, inputs, output file and exit codes (0; 3 with a skip; 1 with nothing written).
It runs three stages:

1. **Cast (code).** One character entity per `names.json` speaker with at least one timed line in the chapter's
   confirmed scenes (the lines `rules` places in a scene; a line with no `speakerName` is narration and makes no
   entity). Ids `char-01`... in order of first line; `speaker` = the names.json speaker; `first` = the scene and shot
   of that first line. ch1: at most 13 speakers (the script table's speakers in the 5 confirmed scenes), Russell and the
   protagonist included.
2. **Candidate shots (code).** For each timed line of a speaker, the shot whose span holds the line's start (a line
   that spans a cut adds the shot it ends in too). These are candidates, not proof: the camera often shows the
   listener. Up to `bible_candidates` (12) per speaker, spread over scenes (first line's shot first, then one per
   scene before a second from the same scene, in time order: the page's rule for cards).
3. **Describe (model, one call per speaker; prompt `bible-sf1`).** Input: the speaker id (`spk-NN`, never the name),
   the box text as shown before any reveal (`box_text`, e.g. "???" or a role), the candidate shots, each with its
   pass 1 `people[]` numbered by code (`<shot>:<n>`), its `setting`, and the line's text. Answer:
   `{"picks": [{"shot", "ref": "<shot>:<n>" | null}], "label", "full"}`: in each shot, which person is the speaker
   (null when none fits: an off-screen or listener shot); then a label and one-sentence appearance from the picked
   people only. The same guards as today: no name in `label` or `full`, caps 40 / 200, no 6-word script run,
   scaffolding, labels unique in the chapter; up to 4 attempts with repair notes, then the speaker is skipped
   (`{"scene": <first scene>, "speaker": "spk-NN", "reason": "invalid", "codes": [...]}`).
   `appearances` = the shots with a non-null pick. A speaker whose picks are all null keeps its entity with no
   appearances and a label from the box text (below), marked `"seen": false`.

**Fixed by code, not asked:** a token speaker (the protagonist) gets the label "the protagonist" (Task 13h rule); a
speaker whose box text is a role ("Resting Soldier") gets "the resting soldier" as a proposed label, which the model's
label replaces only when the box is "???" or the speaker's own name. Role labels need the names page's `kind:"role"`
(names spec, section 3); until it lands the guard refuses them and the model's descriptive label is used.

**Not in the bible:** people who never speak (crowds, a silent guard) and places. Pass 2 describes them from pass 1's
per-shot `people` and `setting` as it does today. ADR 0067 kept places never named; nothing downstream needs a place
id (pass 2's `refer_as` keys on speakers). A non-speaking character who recurs across chapters is the revisit case.

**Amendment (maintainer, 2026-12-04): call order and "others" (prompt `bible-sf2`).** The first ch1 run (`bible-sf1`)
gave Gallica the protagonist in all 12 of her shots, with both models: she is always beside him, so "the person who
repeats" in her shots was him. The calls now run in this order: the protagonist (a token speaker) first, then
speakers by number of candidates, fewest first, so companions with many shots go last. Each call's input adds
`"others"`: the `label` and `full` of every speaker already described and seen. The prompt rules those people out
before picking the one who repeats, says the order of `people` means nothing (sf1 picked ref `:1` every time) and
answers null when nobody is left. Entity ids and the document stay in cast order. A candidate the answer leaves out
counts as null, and is no longer a problem. A 12-shot answer kept dropping its last three candidates on every repair.

## 3. Output

The `bible-v1` document as today, plus `"method": "speaker-first"` and, per entity, `"candidates": [{scene, shot,
line}]` (the evidence the page shows) and `"seen"`. `inputs_sha256` covers the cast, the candidates and their pass 1
text. Draft → review → `bible.json` exactly as now.

## 4. Review (fleet-review bible page)

The page needs fewer tools, not more:
- One card per speaker (they already exist): label, full, the picked frames, and the unpicked candidates greyed, so
  the maintainer can **add** a shot the model missed or **remove** a wrong one (each a corrections-log row).
- Merge and split stay for one real case: one person under two script names (a "Mysterious Voice" who is later
  named). Merging two speakers keeps both links (an entity may list several speakers; `problems()` changes from
  "one speaker per entity" to "one entity per speaker").
- "Who is this" is set by code and read-only; the protagonist lock stays.

## 5. Cost and time

ch1: at most 13 calls of ~1-3k tokens each (≤12 shots × a few people), against 5-15 calls of up to 15k before. Expected well
under the 7.4 minutes the chunked 14B run took; measured in the first run.

## 6. Testing

Pytest, each failing without its rule: the cast from timed lines (narration and an unplaced line make none; order of
first line); candidates (the shot holding the line start; a line across a cut adds its end shot; the cap and the
spread rule); picks narrow appearances (null drops the shot); all-null keeps the entity unseen; the protagonist and
role labels are code's; a name in a label is repaired then the speaker is skipped while others are kept; the document
keeps the bible-v1 shape (the page's and pass 2's own readers load it); the page's add/remove-shot corrections and
the two-speaker merge. One live run on ch1 with both models; pass mark for the spike: Russell, the protagonist and
Gallica each a separate entity with at least one correct picked shot, checked on the page.

## 7. Migration

Old drafts stay readable (same shape, no `method`). The ch1 drafts in `D:/fleet-footage/ch1/bible-*` are kept for
comparison. `merge_answer`, `chunks` and the rolling loop are removed with their tests once the new step passes; the
`bible-v3` prompt and schema stay as history (prompt files are never deleted).

## 8. Open questions (each with a recommendation)

1. **Speakers whose lines are never placed** (all their lines fall outside confirmed scenes): no entity until a scene
   holding them is confirmed. *Recommend:* yes, and the page's cast count says "N speakers without footage".
2. **Silent recurring characters:** out of scope; the revisit row in ADR 0072. *Recommend:* revisit when pass 2's
   output on a captured chapter needs one.
3. **Candidate cap 12:** enough for ch1 (Gallica has 30 lines). *Recommend:* keep 12, revisit if a picked set misses
   a distinctive look (the page's add-shot covers it meanwhile).

## 9. Accuracy roadmap (2026-12-04, after the ch1 runs)

Results on ch1 (9 speakers) are in `docs/learning-log.md`: `bible-sf2` on qwen3:14b found Gallica and lost Russell,
and qwen3-vl:8b ignored `others`. Picks are judged by text that has lost the cues showing who talks. Each item below
is a Proposed ADR, in build order:

| # | ADR | What | When |
|---|---|---|---|
| 1 | 0073 | Score every change against the maintainer's confirmed `bible.json` (`fleet-pass2 bible-score`, built) | Now: the maintainer's ch1 review is the first gold |
| 2 | 0074 | The pick step sees one frame per candidate (vision model): **the maintainer's lead choice** | Next build, kept only if it beats `bible-sf2` on ch1's gold |
| 3 | 0076 | Check the game's event scripts for actors on stage or camera targets | A 15-minute look, any time; decides whether it becomes a build |
| 4 | 0075 | Confirmed speakers carry into later chapters | When ch2 is captured |
| 5 | 0078 | A second model marks agreed and disputed picks for the reviewer | After 0074, if review time is the bottleneck |
| 6 | 0077 | Pass 1 marks `speaking` per person | With the next pass 1 re-run only |
| 7 | 0079 | Image embeddings decide "same person across shots" | Only if 1-6 leave companions wrong |
