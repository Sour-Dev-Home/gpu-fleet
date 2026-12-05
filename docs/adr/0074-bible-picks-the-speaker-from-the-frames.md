# 0074. The bible's pick step looks at the frames, not only pass 1's text

**Status:** Accepted (the maintainer, 2026-12-05: "assume 0074 will be needed and build and approve", after two
text-only runs with the event hints left 4 of 9 ch1 speakers skipped). The prompt version below is `bible-sf5`:
`sf3` and `sf4` were used by the 0076 and 0072 amendments first. It builds on sf4's inputs (staging, glossary,
`described_as`), so the frames add to them rather than replace them.
**Date:** 2026-12-04
**Builds on:** [0072](0072-speaker-first-story-bible.md), [0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md).

## Context
The describe step reads pass 1's text about each candidate shot ("a person with orange hair…") and picks which
listed person is the speaker. That text has lost the cues that show who talks:
- mouth movement;
- who faces the camera;
- framing;
- size. Gallica, a small winged fairy, is "a person" in three of her four sightings.

On ch1 both models picked the protagonist for Gallica, or the first-listed person every time. qwen3-vl:8b is a
vision model used text-only. The problem is missing signal, not model size (0072's diagnosis, one stage later).

## Decision
- In the describe step, each candidate also carries **one frame**: the mid-point of the line inside the candidate
  shot. It is sent as an image to a vision model (qwen3-vl:8b-instruct first), with pass 1's numbered people kept as
  text so the answer still names a ref.
- The prompt asks for the person who is speaking in each frame (mouth open, facing the camera, framed as the subject)
  and rules out `others` (0072 amendment) by look as well as by text.
- Frames are read from the local footage at call time and never stored, uploaded or committed (copyrighted footage
  stays on the maintainer's machine). They are downscaled to the model's smallest useful size, starting at 448 px on
  the long side.
- A new prompt version (`bible-sf5`, see Status); the answer shape is unchanged. It is kept only if its score
  ([0073](0073-bible-scored-against-the-maintainers-confirmed-bible.md)) on ch1's gold beats `bible-sf2`.

## Consequences
- Rough cost: 12 frames at 448 px is about 3-6k image tokens per speaker, roughly 20-60 s per speaker on the RX 9070.
  ch1's 9 speakers take a few minutes, up from under a minute.
- The bible becomes a vision step. Only vision models qualify, and a text-only model cannot run `sf5`.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One mid-line frame per candidate | A short clip or several frames per line | Mouth movement is judged from a single still (an open mouth, not motion) | Gold scores show picks wrong on speakers whose mouths are closed mid-line |
| Frames plus pass 1's numbered people | Frames only, the model describes people itself | Two inputs to reconcile, and refs still come from pass 1 | Pass 1 misses people the frame shows (Gallica as "a person") often enough to matter |
| 448 px downscale | Full-resolution frames | Small details (a fairy at the frame's edge) may be lost | Misses cluster on small or distant speakers |
| Kept only on a better gold score | Switch now on the Gallica case | A slower start | Never: 0073 is the rule |

## Alternatives considered
- **Crops per person instead of the whole frame**: needs pass 1 boxes per person, which pass 1 does not produce.
- **Ask pass 1 who speaks** (0076): fixes the input at its source, but means re-running pass 1.

## Implementation
Built as prompt `bible-sf5` (`prompts/bible-sf5.txt`, `schemas/bible-sf5.json` = sf4's shape, `OPTIONS["bible-sf5"]`).
`bible-sf4` stays as it ran and is what `--no-frames` runs.
- **Which frame.** `speaker_bible.frame_times`: the middle of the candidate line's heard time (`ch.lines` `t` and `end`,
  chapter seconds, which are source-video seconds), clamped to `[shot start + inset, shot end - inset]` by
  `frames.frame_time`. Shot bounds are the shot's start in `manifest.tsv` (`scene_shots`) to the next shot's start, or the
  scene end. The inset is 0.1 s (a quarter of a shot under 0.4 s): a seek that lands on a cut shows the neighbouring
  shot. A line that starts in one shot and ends in the next has a candidate in each, and each gets a frame inside its
  own shot.
- **Where the video is.** `<data>/<chapter>/borders.json` `source` (what `fleet-review` serves), relative to the data
  folder and refused if it points outside it. It is checked before any model call; a missing video or ffmpeg stops
  the run (exit 1).
- **Grabbing.** `ffmpeg -ss T -i VIDEO -frames:v 1 -vf scale=...448 long side, never up` into a temporary directory
  (`fleet-bible-frames-*`) per speaker; the bytes are read into memory and the directory is removed before the model is
  asked, also when a grab fails. Frames are not stored, uploaded or committed. A repair attempt reuses the same images.
- **Sending.** `llm.ask(..., images=[jpeg bytes])` base64-encodes them into the message's `images` field, as pass 1
  does. Each candidate carries `"frame": N` (the Nth image), because Ollama's images have no labels of their own.
- **CLI.** `fleet-pass2 bible --frames` (the default) runs sf5; `--no-frames` runs sf4. With frames the model must list
  `vision` in Ollama's `/api/show` capabilities, else exit 1 naming `--no-frames`; when the capabilities cannot be read
  the run goes on with a note. Per call it prints the image count and Ollama's `prompt_tokens` (numbers only).
- **Image cost (measured 2026-12-05).** The first guess (one token per 32x32 px, so a 448x252 frame about 112 tokens;
  `IMAGE_TOKENS` 400 as a ceiling) was wrong. The real sf5 ch1 run (qwen3-vl:8b-instruct) printed 2865 prompt tokens
  for 1 image, 7377 for 4 and 19446 for 12: a slope of (19446 - 2865) / 11, about **1500 per image** (the server
  enlarges small images). `bundle.IMAGE_TOKENS` is now **1500** (a test pins it); with 400 the budget check let
  overflowing calls through. 12 images (19446) plus the 1k answer still fit `num_ctx` 24576, but the estimate adds a
  character-based text estimate, so a 12-candidate speaker may now be skipped `too_long` slightly early.
- **`num_ctx` 24576** (`num_predict` 1024). 12 shots of text were about 7.6k tokens (sf1's measurement); with 12 x 400
  of images and the 1k answer that is about 13.4k, so the repair note and a longer shot list fit. 24576 is what
  `bible-v2` already ran on the 16 GB card (about 1.2 GB more KV cache than 16384 on the 8B).

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Grab with the ffmpeg command line, into a per-speaker temp directory | PyAV decoding in the worker (as pass 1) | A subprocess per frame (about 0.1-0.5 s each, a few seconds per speaker) and ffmpeg on PATH; `source` is a long file, where ffmpeg seeks fast | ffmpeg is missing on a target machine, or the grabs become the slow part |
| 1500 estimated tokens per image (measured) | 400 (a guess), or counting pixels per image exactly | A speaker with many shots can be skipped `too_long` a little early, since the text part is estimated by characters | A different model or image size changes the measured slope |
| `num_ctx` 24576 | 16384, as sf4 | About 1.2 GB more KV cache and slower prompt reading | Measured `prompt_tokens` stay under about 12k |
| `--no-frames` runs sf4 | `--no-frames` as sf5 with no images | The text-only path is one fixed older version, not a switch inside sf5 (a prompt that mentions images and has none misleads the model) | sf4 is retired |
| A 0.1 s inset from the shot's ends | The exact mid-point, unclamped inside the cut | A line heard mostly at a shot's edge is sampled 0.1 s in | Frames still show the neighbouring shot |
| Capability check from `/api/show`, unknown allowed with a note | Always require a known `vision` capability | An older Ollama gets no early refusal; its first answers show it | Ollama versions without `capabilities` are gone |

## Amendment (2026-12-05, Accepted by the maintainer: "yes both"): code locates the speaker, the model describes a crop
**Why.** Three text-only runs and the sf5 frames design all ask the model to pick which person in a shot speaks. On ch1
it keeps picking the protagonist, who stands beside almost everyone. In an event scene the game's own data says where
each actor stands and where the camera looks (ADR 0076), so the location is computable.

This reverses the alternative "crops per person: needs pass 1 boxes, which pass 1 does not produce": the boxes come
from the event data, not from pass 1.

**Decision (prompt `bible-sf6`, `prompts/bible-sf6.txt`, `schemas/bible-sf6.json`, `OPTIONS["bible-sf6"]`).**
- **Box.** `evt.speaker_box(e, seconds, t, resource)`: the actor's normalised screen box `(x0, y0, x1, y1)` (0..1, y down)
  at event time `t`, from the camera active then (the last enabled `CSD_`/`CMD_` at or before `t`; a `CMD_` counts by
  its end pose, as for visibility) and the actor's held `MSD_` position. Root-to-head samples from the `HEIGHTS` table, as
  `_level` does, each with a guessed half-width (0.3 of the height) to the side. None when the actor is hidden
  (`MRgs` 2), behind the camera, not placed, or less than `likely`.
- **Geometry candidates.** `speaker_bible.geometry_boxes`: per candidate of a speaker in an EVT scene, the frame time
  (line middle clamped into the shot, `frames.frame_time`) as scene seconds, against the speaker's own resource id
  (`cast.speaker_ids`). A candidate with a box is a geometry candidate.
- **Describe-only call.** A speaker with at least one geometry candidate gets: a crop of each geometry candidate's frame
  (`frames.crop_rect`: the box plus 30% of its size on each side, at least 20% of the frame height in both directions,
  shifted inside the frame at the edges, then at most 448 px on the long side, cut from the full-size frame by ffmpeg)
  and a call of `{speaker, box, others, crops, glossary}`. The model answers only `{"label", "full"}`. `others`, the
  glossary, the look-alike rule, the label checks and the copy rule stay. Code makes the picks: the entity's
  appearances are the geometry candidates' shots, and `bible.answers.json` records them as `ref: null` with
  `"via": "geometry"` (and `"via": "geometry"` on the speaker's record). For the copy rule's "picked" text, the pass 1
  appearance of the one person whose `position` words name the box's third of the frame (`people_at`); else none, so
  the 0.8 bar applies.
- **Copy rule for located speakers (2026-12-05, maintainer-approved, ADR 0080 fix round).** A geometry or placed
  speaker always gets the 0.8 bar (`copied(..., located=True)`), whatever `picked` holds; picked (sf5, sf4) speakers
  keep the 0.5 floor against the picked person. Why: the model sees a crop of one person chosen by code, so a 0.5
  similarity is wording, not an echo, and wording varies between runs: the same char-06 text passed one run and was
  flagged the next because char-07 came out more generic.
- **Everyone else is unchanged.** A speaker with no geometry candidate (a movie scene, an actor never in frame, no
  `--evt-dir`, or `--no-frames`) gets the sf5 (or sf4) call as before.
- **Crops are footage.** Same discipline as frames: a temporary directory, removed on success and failure, bytes only in
  memory, never stored, uploaded or committed.
- **Image budget.** `bundle.IMAGE_TOKENS` is the measured 1500 per image; sf6 uses `num_ctx` 24576, as sf5 (12 crops
  about 18k, a short text, a 1k answer).

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Code picks the speaker from camera and actor data; the model describes a crop | The model picks among pass 1's people (sf2-sf5) | A wrong guessed height or a walking actor gives a wrong crop (someone else, a body part, empty floor), and the model is never shown the mistake | Gold scores (0073) show geometry crops on the wrong person often enough to matter |
| Event scenes only | Boxes for movie scenes too | Movie scenes and speakers never in frame keep sf5 and its protagonist bias | Pass 1 gives boxes, or the movies' camera data is understood |
| The model cannot answer "not here" for a geometry candidate | Let the model veto a crop | A line spoken off-screen while the camera happens to show the actor is described as seen there | Reviews show off-screen lines among geometry shots |
| Actor position as the camera command found it, width guessed at 0.3 of the height | Interpolating `MSD_` moves or reading skeletons | A box on a walking actor is where they started the shot | Walking speakers are common in the chapters |
| One crop per geometry candidate, 30% margin | Tight box, or the full frame | A wide margin may include a neighbour at the crop's edge (the prompt says to ignore sides) | Descriptions mention the neighbour |
