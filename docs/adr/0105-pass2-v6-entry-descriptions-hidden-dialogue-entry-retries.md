# 0105. Pass 2 v6: each entry carries its own shots' descriptions, dialogue words are hidden, and the repair retries single entries

**Status:** Accepted (2026-12-15: the maintainer approved merging it after the key-event measurement)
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
- **Each text is trimmed to whole sentences within its cap.** Code keeps the leading whole sentences that fit the
  entry's `brief_max` or `full_max`, drops an unfinished last sentence (one cut at the answer schema's 800-character
  limit), and keeps a first sentence alone when even it is over the cap (the soft `cap` flag still marks it). It runs
  after the brief/full swap and before the checks.
- **A brief left longer than its trimmed full is repaired in code:** it is trimmed to the full's length, or the two are
  swapped when its first sentence cannot fit. Without this, trimming itself failed a scene (s007). The run log's
  `swapped` count leaves these out: trimming causes them, not the model (ADR 0096 uses that count to judge the prompt).
- **A window whose second whole try is not JSON gets one more whole try.** It runs even when the first try parsed, since
  the alternative is a failed scene. Before this, one window that answered not-JSON twice failed all of s001.
- New versions: bundle schema `pass2-bundle-v5`, prompts `pass2-v6` and `pass2-v6w`.

## Consequences
- **Measured on chapter 1** (8 scenes, the experiment's code path): all 8 scenes write (v5: 6 of 8). The alignment
  check falls from 52% to 4% misaligned. Blind judges preferred v6's texts 56 to 9 (8 ties) on 73 entries.
- **Long texts, trimmed.** With the descriptions in hand the 8B writes long: 97% of texts were over their cap and 46 of
  174 stopped mid-sentence at 800 characters. After trimming: 24% over (single long first sentences), none cut off,
  median 137 characters (v5: 200). Blind judges preferred v6 with trimming to v5 by 64 to 23 (4 ties, p < 0.001) on
  91 entries, winning in 7 of 8 scenes.
- **Key events, measured later (2026-12-15, 150 hand-checked events in s001, s006 and s007, blind).** Share stated in the
  final texts, v5 to v6: brief 10% to 21%, full 23% to 13%. v5's full texts run about twice as long as v6's; trimmed to
  the same caps by a second judge, v5 scores 14% and v6 15%. So v6 gains on brief texts and is level on full ones. The
  shot descriptions state 84%: pass 2 loses most events.
- **Openings (same scenes, 48 entries).** Texts that open with a key action, v5 to v6: brief 15% to 38%, full 12% to 19%.
- **Trimming keeps the opening.** When the model opens with the setting and the action comes later, the action is
  what gets cut. Judges saw this; a prompt that leads with the action is the next step.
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
| Trim to whole sentences within the cap | Leave long texts for the reviewer to shorten | Later sentences, sometimes the action | The model reliably writes within the cap |

## Alternatives considered
- **No earlier entries in windows:** 40% misaligned (from 52%), much weaker than per-entry descriptions.
- **Capping each shot's description at two sentences:** the same alignment (5%) but no fix for the failures, and still
  89% over cap with 26 texts cut at 800 characters.
- **A lower schema maxLength:** constrained decoding would cut more texts mid-sentence, not fewer.
