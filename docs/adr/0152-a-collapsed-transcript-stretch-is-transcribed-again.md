# 0152. A collapsed stretch of the transcript is transcribed again in short pieces

**Status:** Accepted (2026-12-30)
**Date:** 2026-12-30
**Amends:** [0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md) (the transcript cache)
**Spec:** [docs/superpowers/specs/2026-12-30-gaps-and-missed-scenes-design.md](../superpowers/specs/2026-12-30-gaps-and-missed-scenes-design.md), Part 3

## Context
Whisper sometimes returns one segment of up to about 295 s holding about 6 words where people are talking. The 600 s
chunk is cached like that, so scenes in it are never found. 35 such stretches were seen, about 75 minutes of the
22-hour video. Transcribing a stretch again in 28 s pieces recovered the speech.

## Decision
1. **Collapsed** is a segment longer than 40 s with fewer than 0.2 words a second.
2. That stretch alone is transcribed again in pieces of 28 s, end to end, with no gap or overlap. A tail under 1 s
   joins the last piece. A stretch running past its chunk's end stops there: the next chunk has that audio.
3. **Better** means strictly more words, over all the pieces, than the old segment had. Then the new segments replace
   it, in its place, in the chunk file.
4. **Otherwise** the old segment is kept and its start and end are written to a `.quiet` file beside the chunk file,
   so it is not tried again. The chunk file keeps its shape: a plain list that older code reads as before.
5. A chunk is healed whenever it is read, fresh or cached, so caches already on disk heal without transcribing the
   whole chunk again. The files are saved after each stretch.
6. A second try that fails (ffmpeg, the model, or a missing `transcribe` extra) does not stop the run: the old text is
   still usable. The report's notes give the time and the error's name, nothing is marked quiet, and the next run
   tries that stretch again.
7. In the report, a redone stretch of a cached chunk counts as minutes transcribed, the rest of the chunk as cached.
   Second tries on a fresh chunk are not added to its minutes.
8. New segments are kept inside their own piece, and left out where a neighbour already holds that moment.

## Consequences
- A word that lies across a 28 s boundary can be cut, misheard or lost.
- A collapse split over two chunks is judged half by half, so a half of 40 s or less is not redone.
- Only chunks a run reads are healed; a run stops after the chapter's last scene.
- A healed cache gives the next run of that chapter different matches, so `borders.json`, `lines.json` and
  `heard.json` can change, and scenes whose borders moved are marked stale. The cache key does not change.
- A cached run that finds a collapsed stretch takes longer, and heals it only with the `transcribe` extra installed.
- A `.quiet` entry holds for the model in the file's name. Delete the file to try again.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Redo only the collapsed stretch | Transcribe the whole chunk again | A collapse that the rule misses stays | A missed scene sits in speech the rule passed over |
| 40 s and 0.2 words a second | Flag any long segment | Shorter or wordier failures are not caught | A known failure falls outside the rule |
| Fixed 28 s pieces | Cut at silences; overlapping pieces | A word at a boundary can be lost | Lost lines are traced to a boundary |
| Keep whichever has more words | Judge the text's quality | Made-up words could replace real silence | A redone stretch reads as invented text |
| A `.quiet` file beside the chunk | A field on the segment | Two files for one chunk | A second marker is needed |
| Note a failed second try and go on | Stop the run | A gap is easy to miss if nobody reads the notes | A scene is missed in a stretch the notes named |

## Alternatives considered
See the trade-offs above. Running every chunk in 28 s pieces was not tried: it would transcribe all cached video again.
