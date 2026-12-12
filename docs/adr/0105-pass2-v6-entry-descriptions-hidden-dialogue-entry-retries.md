# 0105. Pass 2 v6: each entry carries its own shots' descriptions, dialogue words are hidden, and the repair retries single entries

**Status:** Proposed
**Date:** 2026-12-11
**Builds on:** ADR 0096 (soft caps, targeted repair) and its amendments, ADR 0099 (windows), ADR 0104 (shot
descriptions), ADR 0093 (the reviewer confirms every importance).

## Context
- **Pass 2 v5 attached the wrong shots to entries.** In chapter 1 (8 scenes, 83 shot-tied entries), a rough check
  that compares each entry with its own shots' descriptions found 52% describing another shot. Blind judges, reading
  the frame descriptions, found serious errors in about half the entries on both sides of a comparison. A window
  shows several shots and several entries, and the 8B often writes an entry from a neighbouring shot.
- **Dialogue words caused failures, not quality.** In s005 and s008 the 8B copied 6-word runs of the script, which
  the script-run rule refuses. Hiding the words (speakers and times kept) made no measurable quality difference
  (blind, 91 entries: 26 to 25, 40 ties) and let both scenes write.
- **Windows failed on one bad entry.** A window's repair was two whole-window tries with no targeted retry, so one
  entry missing, given twice, or without an importance failed the whole scene (s003, three ways).

## Decision
- **Each shot-tied entry gets `what_happens`:** the descriptions of exactly its own shots, after the script-run
  filter. The prompt tells the model to write the entry from it.
- **The bundle's dialogue keeps speakers and times, not words.** The script-run check still uses the real lines.
- **A window retries single entries.** After its two whole-window tries, when every remaining problem belongs to a
  known entry, it asks once for just those entries (the targeted retry a single-call scene already had). The
  whole-answer path of a single-call scene gets the same retry for ids it left out.
- **An answer that gives an id twice keeps the first copy.**
- **A missing or invalid importance is soft.** The scene is written; the entry has no importance and the scene
  carries a `no-importance` flag listing it. The reviewer sets every importance before export anyway (ADR 0093).
- New versions: bundle schema `pass2-bundle-v5`, prompts `pass2-v6` and `pass2-v6w`.

## Consequences
- **Measured on chapter 1** (8 scenes, the experiment's code path): all 8 scenes write (v5: 6 of 8). The alignment
  check falls from 52% to 4% misaligned. Blind judges preferred v6's texts 56 to 9 (8 ties) on 73 entries.
- **Bigger bundles.** The added descriptions make windows smaller and more numerous (s003: 4 windows to 7), so a
  chapter takes somewhat longer on the GPU.
- **More importance flags.** The 8B often leaves importance out when entries are long; the reviewer sets those.
- **The model loses what the dialogue says.** A line that refers to something visible can no longer anchor the
  description by its words; measured, this did not lower quality.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Descriptions inside each entry | Model looks shots up by id | Bigger prompts, more windows | A model follows ids reliably |
| Dialogue words hidden | Words shown | What a line says, as context | A model stops copying script runs |
| Retry single entries | Fail the window | One extra call per bad window | Never: it only runs on a failure |
| Missing importance is soft | Hard failure | Some entries arrive without a proposal | Never: the reviewer confirms each one |
| First copy of a duplicate | Hard failure | The second copy's text | The second copy is often better |

## Alternatives considered
- **No earlier entries in windows:** 40% misaligned (from 52%), much weaker than per-entry descriptions.
- **Capping each shot's description at two sentences:** the same alignment (5%) but no fix for the failures.
