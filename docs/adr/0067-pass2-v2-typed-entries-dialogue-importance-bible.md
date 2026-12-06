# 0067. Pass 2 v2: typed entries per moment, dialogue as input, an importance tag, a chapter story bible, the model chosen by a spike

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04
**Supersedes (when accepted):** parts of [0053](0053-pass2-scene-summary-and-line-descriptions.md): the output
shape (`{summary, lines[]}`), "shots before line 1 feed the summary", the prompt `pass2-v1` and its "never includes
the script text", the fixed model choice, and "runs locally on the PC". Also the hand-described movies of
[0046](0046-local-review-app-and-corrections-log.md) (0046:9): movies go through pass 2.
**Builds on:** [0042](0042-pass-1-instruct-model.md), [0046](0046-local-review-app-and-corrections-log.md),
[0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md), [0052](0052-chapter-to-pass1-shots-enqueue-results.md),
[0063](0063-pc-worker-on-demand.md); 0055 (branch feat/listening-room), 0065 (branch docs/box-detector), 0066 (branch
docs/ideal-player-experience).
**Spec:** [docs/superpowers/specs/2026-12-04-pass2-v2-design.md](../superpowers/specs/2026-12-04-pass2-v2-design.md)

## Context
ADR 0066 fixes a release bar that pass 2 v1 cannot meet: v1 never sees the dialogue, so it can't skip what is heard
or say what "that" is; its entries carry no importance, so nothing can play automatically or be filtered; shots before
line 1 collapse into one summary, so silent stretches aren't paced; and it has no orientation, choice context, movie
card or recap, and no memory across scenes. No v1 runner is merged, so changing the design now costs only the
listening room's hand drafts and shared rules. On 2026-12-04 the maintainer settled Q2-Q6 ("yes to all").

## Decision
- **One output, typed entries:** `orientation`, `box`, `silent`, `choice` (in-engine); `card`, `silent`, `recap`
  (movies). Each has its own anchor, brief and full caps, and a stable `id` and play order `seq`. Code builds the
  skeleton (ids, anchors, times, shots); the model fills `brief`, `full` and, on `box`/`silent`, `importance`.
- **Dialogue as input:** the scene's script lines, with the speaker as the box shows it, go into the bundle. The text
  is never copied (the 6-word check stays) and stays on the maintainer's backends (`derived`).
- **Importance:** `essential | detail`. The model proposes; the maintainer confirms on the reference scenes. The
  model's tag is trusted alone only after at least 60 confirmed entries give essential recall >= 0.95 and Cohen's
  kappa >= 0.6, per model and prompt version.
- **Story bible (`bible-v1`):** a rolling per-scene step before pass 2 proposes characters and places with a label and
  a full description, linked to `names.json` speakers, never naming anyone in its text; the maintainer confirms it in
  fleet-review (`bible.json`). Pass 2 gives the full description at an entity's first appearance and the label (or
  the revealed name) after. Prompt `bible-v2` (2026-12-04) supersedes `bible-v1`: v1 stated no limit and qwen3-vl 8b
  overshot the caps (labels about 49 characters against 40, full about 250 against 200, even after a retry note);
  v2 states them in words and characters, and a test pins its numbers to `bible_label_cap` and `bible_full_cap`.
- **Validation in code:** exact ids and fields, importance present, caps, the copy check, a scaffolding/ID guard, and
  names only after their reveal per entry type. One repair retry; flags (`silent-unsure`, `pause-needed`,
  `gap-overflow`, `choice-unknown`, `join-low`) rank, never block.
- **Box times optional:** `boxes.json` (ADR 0065) is used when present; without it, silent stretches in in-engine
  scenes are `estimated` and flagged.
- **Model by results:** a blind spike compares the pinned `qwen3-vl:8b-instruct` (text only) with
  `qwen3:30b-a3b-instruct-2507` on 2-3 reference scenes, never the PC: the 8B arm (and the bible)
  on the maintainer's laptop (8 GB GPU, a maintainer backend, so `derived` data may go there), the 30B arm on the
  maintainer's Colab or Google Cloud credits (maintainer, 2026-12-04). Afterwards pass 2 runs on the laptop when the
  chosen model fits it, else on Colab. Fewer wrong descriptions wins; on a tie the larger model must score 15% higher. The winner gets its own ADR.
- **Game data only (maintainer, 2026-12-04):** the bible and pass 2 read the game's own data (script table,
  `names.json`, event data, pass 1 observations), never an external plot reference such as a fan wiki: wiki text
  carries spoilers that would break the reveal rule, is secondhand, and may carry licence terms. A wiki may serve
  only as the maintainer's own lookup while confirming the bible, or as an offline check of the bible's cast list.

## Consequences
- Every ADR 0066 bar item that is data has a field to carry it; the mod and the listening room read one shape.
- The room's shared rules and golden files (ADR 0055) change shape; its hand drafts migrate by a converter that keeps
  the v1 file.
- The maintainer gains review work: a bible per chapter, importance on the reference set, and accuracy samples.
- 0053's join (snap forward, T, the movie gap anchors), `names.json` and the corrections log are unchanged.
- 0053's status line is left as is while this ADR is Proposed: the README's convention updates the old ADR's status
  when the superseding one is accepted (as 0059 was by 0063).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Dialogue as input, code copy check | Keep the model blind to dialogue (v1) | The script reaches the model, so its runtime must be one of the maintainer's backends | A copy slips past the 6-word check in review |
| Typed entries in one output | A summary plus line entries (v1); separate files per type | A larger schema and more validation | A type proves unused by the mod |
| Model proposes importance, maintainer confirms until measured | Reviewer marks all; a fixed rule; trust the model at once | Review time on the reference set | Agreement passes the threshold, or fails twice |
| Recall-first threshold (recall >= 0.95, kappa >= 0.6, n >= 60) | Accuracy alone | Slower trust; a small set makes the bar strict | After the first chapter's confirmations |
| A rolling bible confirmed by the maintainer | One chapter-wide call; no bible; a per-scene card only | One call per scene more and a review page | A model's context holds a whole chapter |
| Names attach to bible entities only through `names.json` speakers | Names in bible text | The bible can't name non-speaking characters | A game reveals names off the dialogue |
| Silent entries without box times, flagged | Wait for ADR 0065 | Some entries for waits, dropped by hand | `boxes.json` exists for the chapter |
| Model chosen by a blind spike off the PC | Keep the 8B by default; run on the PC | Spike time and GPU credits | The winner reads badly in the room |
| Movies through pass 2 | Hand-described movies (0046) | Movie text is machine-first, reviewed after | A movie's review costs more than writing it |

**Amendment, 2026-12-04 (maintainer): the hero's name.** A description that names the protagonist carries the exact token
`<HERO_NAME>`, and the mod replaces it at playback with the player's typed name; `<chapter>/names.json` may hold the
token as a speaker's `box` and in `forms`. The scaffolding guard allows exactly that token and still refuses every
other bracket: `scaffolding.json` (both copies, identical) lists it under `allowed_tokens`, and each reader (the
Python validators, the room's JS guard) strips those exact strings before applying the patterns, so `<hero_name>`,
`<HERO_NAME >`, `<HERO>` and `{HERO_NAME}` are still refused. The listening room speaks the fallback word, never the
raw token, in descriptions and as a speaker's name.

Mod contract (maintainer, 2026-12-04): the mod replaces the token through its text cleaner. With a typed name it says
the name; with none it says "the protagonist" and never drops the token ("The protagonist" at the start of a text or
after `.`, `!` or `?` and whitespace; the possessive reads "the protagonist's"). Any other `<...>` never reaches the mod:
it is refused upstream by the guard. The word is data, not code: `scaffolding.json` (both copies) holds
`"token_fallbacks": {"<HERO_NAME>": "the protagonist"}` beside `allowed_tokens`, and the room's JS and Python read it
from there, so the room and the mod say the same thing. Trade-off: a player who has not named the hero hears a generic
noun ("the protagonist") where a name would be, which reads more distant than a name but never leaves a gap or the raw
token. That the mod substitutes the token is still being checked in the mod repo.

## Alternatives considered
- **One call per line group:** smaller prompts, but no view of the scene to judge importance or resolve references.
  Rejected; one call per scene stays.
- **The model picks anchors or entry types:** fewer code paths, but anchors would drift with the model. Rejected:
  code owns ids, times and boundaries (0053, mod ADR 0027).
- **Importance by rule** (e.g. first appearance is essential): cheap and deterministic, but plot importance isn't
  visible to a rule. Rejected as the source; kept as a review hint.
- **Several candidates per entry, reviewer picks** (Shot-by-Shot, arXiv 2504.01020): better text, three times the
  model time. Deferred to the reference-scene review after the spike.
