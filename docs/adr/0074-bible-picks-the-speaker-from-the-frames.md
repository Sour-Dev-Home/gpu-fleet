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
- **Image cost.** qwen3-vl reads one token per 32x32 px: pass 1 measured about 900 for a 1280x720 frame (ADR 0039: 8
  frames, about 8K). A 448x252 frame is therefore about 14 x 8 = 112 tokens, so 12 frames are about 1.4k, below this
  ADR's 3-6k guess. The estimate (`bundle.IMAGE_TOKENS`) counts **400 per image**, a ceiling in case the server
  enlarges small images (12 x 400 = 4.8k). No model was run while building this: the true figure comes from the first
  run's `prompt_tokens` lines. [NEEDS VERIFICATION]
- **`num_ctx` 24576** (`num_predict` 1024). 12 shots of text were about 7.6k tokens (sf1's measurement); with 12 x 400
  of images and the 1k answer that is about 13.4k, so the repair note and a longer shot list fit. 24576 is what
  `bible-v2` already ran on the 16 GB card (about 1.2 GB more KV cache than 16384 on the 8B).

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Grab with the ffmpeg command line, into a per-speaker temp directory | PyAV decoding in the worker (as pass 1) | A subprocess per frame (about 0.1-0.5 s each, a few seconds per speaker) and ffmpeg on PATH; `source` is a long file, where ffmpeg seeks fast | ffmpeg is missing on a target machine, or the grabs become the slow part |
| 400 estimated tokens per image | Counting pixels per image exactly | An estimate about 3x the likely cost, so a speaker with many shots is skipped `too_long` slightly early | The first run's `prompt_tokens` show the real cost, then lower `IMAGE_TOKENS` |
| `num_ctx` 24576 | 16384, as sf4 | About 1.2 GB more KV cache and slower prompt reading | Measured `prompt_tokens` stay under about 12k |
| `--no-frames` runs sf4 | `--no-frames` as sf5 with no images | The text-only path is one fixed older version, not a switch inside sf5 (a prompt that mentions images and has none misleads the model) | sf4 is retired |
| A 0.1 s inset from the shot's ends | The exact mid-point, unclamped inside the cut | A line heard mostly at a shot's edge is sampled 0.1 s in | Frames still show the neighbouring shot |
| Capability check from `/api/show`, unknown allowed with a note | Always require a known `vision` capability | An older Ollama gets no early refusal; its first answers show it | Ollama versions without `capabilities` are gone |
