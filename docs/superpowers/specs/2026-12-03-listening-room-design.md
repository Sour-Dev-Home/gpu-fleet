# Listening room: hear a scene the way the player would (design)

**Status:** approved by the maintainer 2026-12-03; ADR 0054 (Accepted).
**Builds on:** ADR 0046/0047 (fleet-review, the demo and the browser check), 0051 (`lines.json`, the chapter view),
0053 (pass 2: the summary, line entries, `at`/`gap`, caps, T, the speech rate).
**Mod side:** metaphor-accessibility ADR 0027 (cutscene descriptions), ADR 0031 (in-engine descriptions on a key,
Proposed: none of the playback is built yet), the speech policy (#1326), #809 (movie pause), #1408 (speaker name once
per scene). The decisions below come from a grilling round (Q1-Q20, 2026-12-03) with facts checked by the Metaphor
session.

## Why

Pass 2 writes text that must fit around voices and text boxes. The rules for when the mod speaks are still proposals
(ADR 0031). Today the only way to hear a description is to build it into the mod and play the game, and the
maintainer has no save for each cutscene. The listening room plays a scene's recording in fleet-review and speaks what
the mod would say, at the moment it would say it. The maintainer can then:
- tune the provisional numbers by ear (the caps, T, the gap margin, the speech rate) before pass 2 runs at scale;
- review and edit pass 2's text while hearing it;
- try the mod's undecided choices and send the preferred ones to the Metaphor session.

It does **not** replace testing in the game: one by-ear check per chapter in the game stays (Q1).

## Decisions (maintainer, 2026-12-03)

| # | Decision |
|---|---|
| Q1 | Purpose: a tuning bench and the everyday pass 2 review surface; never a replacement for in-game tests |
| Q2 | The mod's behaviour lives in `review/src/fleet_review/player-model.json`; each value cites its mod ADR or issue; undecided items are switches |
| Q3 | Speech: the browser's speech API (the Windows OneCore voices NVDA can use) at the maintainer's rate; "speak through NVDA" is later |
| Q4 | Built before pass 2, as its own spec and plan; pass 2's plan reuses its panel |
| Q5 | In: side-by-side texts after a re-run, a gamepad (R3, A), "run pass 2 again" (enabled once pass 2 exists). Out: rendered preview videos, full A/B prompt comparison |
| Q6, Q7 | Two pacing modes: "as recorded", and "wait at boxes" (pause at each line's voice end; A jumps to the next line's start minus 0.3 s) |
| Q8 | Lines with no time are listed under the video, speakable by click, with a count; not on the timeline |
| Q9 | Cue: a browser tone by default (pitch and length as settings); optionally a local folder of the mod's own cues regenerated with its `tools/Metaphor.NavSounds` (GPL-3.0), never committed here |
| Q10 | Hand-written text goes in `<scene>/pass2-draft.json` (same shape as `pass2.json`, `producer: "hand"`), with the same validation |
| Q11 | The room measures the speech rate and writes `<data>/review/speech-rate.json`; pass 2's `gap-overflow` reads it (15 characters per second when missing) |
| Q12 | A T slider previews which entries move to another line; "save T" writes it to the pass 2 config |
| Q13 | The room mirrors the mod's line reading (below) |
| Q14 | The mod's undecided choices are switches, for the maintainer to try by ear |
| Q15-Q17 | A cuts speech; the window-close rule; movies (below, as corrected by the Metaphor session) |
| Q18 | A new page, `/scene/{id}/listen`, linked from the scene page and the chapter view's side panel |
| Q19 | A demo scene with tones for voices, a browser check that stubs speech, unit tests |
| Q20 | A "copy settings" button; the maintainer pastes the summary, and Claude sends it to the Metaphor session |

## The player model (`player-model.json`)

One file, read by the page. Each entry is `{value, source, decided}`. `source` names the mod ADR, issue or file;
`decided: false` makes it a switch on the page with the value as its default. The values, as checked with the
Metaphor session on 2026-12-03:

**Line reading (decided, ADR 0031 and by ear):**
- A voiced English line says the speaker's name when its box opens, on every box. A switch for #1408 says the name
  once per scene.
- An unvoiced line says the speaker and the full line, from the script table (local only).

**Descriptions in in-engine scenes:**
- Decided:
  - F (R3 on a pad) reads the description in effect at the open box, and a second press repeats it;
  - nothing automatic is spoken over a voiced line.
- Undecided (switches, with these defaults):
  - which text F reads first: brief;
  - whether the summary queues or interrupts: queues;
  - when the summary plays: after line 1's voice (pass 2's `summary_before_line1` switch moves it);
  - the cue's order: before the name, as the box opens;
  - the cue itself: the browser tone.
- The cue plays only on a box where a new description starts.

**Cutting speech:**
- **A (wait-at-boxes mode).** It stops everything the mod is saying: the line reading, a description, the summary.
  The next box's speech **replaces** it rather than leaving silence, because the mod's `PressWait` lets the new line
  interrupt in its place (#1336, #1413). LT, RT and the shoulder buttons don't stop speech.
- **Window close (switch, on).** When a box closes, the line reading and its repeat stop (`windowCloseStop`, #676).
  Descriptions and the summary are a separate source and are **not** cut on close (switch: off). The recording
  doesn't mark when a box closes, so the room uses the next line's start as the close time. That's the latest the
  close can be, and the overlap strip says it's an estimate.

**Movies:**
- Gap text plays automatically at `at`: our pass 2 proposal, a switch defaulting to on.
- The summary plays at the movie's start. ADR 0027 says it's heard before the movie at the player's pace; holding the
  movie (#1356) is unverified.
- "Pause for overflow (#809)": a switch, off.
- "F during a movie reads the current gap text": a switch, off.
- The mod sees no movie subtitles, so nothing but a pad press cuts gap text.

## The page (`/scene/{id}/listen`)

- **Video:** the scene's existing preview clip (`/media/{scene}/preview`, H.264 and AAC with the game audio, a
  keyframe every 0.5 s).
- **Speech:** the browser's speech API at the chosen voice and rate. One queue with the mod's cut rules above. The
  tone comes from Web Audio, or a file from the local cue folder.
- **Pacing:**
  - "As recorded" plays straight through.
  - "Wait at boxes" pauses at each line's voice end until A (or Enter). A cuts speech as above and jumps to the next
    line's start minus 0.3 s.
- **Keys:** F (detail), A or Enter (next box), Space (play or pause), and R3 and A on a gamepad through the
  browser's Gamepad API. There are no frame-step keys here; those stay on the scene page.
- **Overlap strip** under the video:
  - voice spans (`t` to `end` from `lines.json`);
  - the mod's speech spans, measured after the first play and estimated from the speech rate before that;
  - speech that was cut off, or that overlaps a voice, in the warning colour;
  - for movies, the gap edges, with any brief that overruns its gap marked.
- **Entries panel:**
  - the summary and each line entry, with brief and full text, editable;
  - a line's entry is highlighted while its box is open;
  - an edit is checked against the caps, the name check and the script-run check (shared with pass 2) and saved to
    the draft file or the corrections log, as Q10 sets out;
  - an entry can be played on its own.
- **Unplaced lines:** listed under the video with "N lines unplaced", and speakable by click.
- **Switches:** every `decided: false` value, plus the speech voice and rate.
- **T slider (in-engine):**
  - it re-runs pass 2's join in the browser (code only, no model) and highlights which entries move to another line;
  - "save T" writes the value to the pass 2 config;
  - texts stay attached to their shots until pass 2 runs again.
- **Copy settings:** copies a one-paragraph summary of the switch values and the measured speech rate.
- **Accessibility of the page:** keyboard only, visible focus, and an `aria-live` region repeating what's spoken,
  as on the other fleet-review pages.

## Files

| File | Written by | Notes |
|---|---|---|
| `review/src/fleet_review/player-model.json` | the repo | the mod's behaviour, values with sources |
| `<scene>/pass2-draft.json` | the room | hand text; the shape of `pass2.json` with `producer: "hand"` |
| `<data>/review/speech-rate.json` | the room | `{voice, rate_setting, chars_per_s, samples}` |
| `<scene>/pass2.json` | pass 2 (ADR 0053) | read only; edits go to the corrections log |

When both a draft and a `pass2.json` exist, the panel shows them side by side, and the maintainer picks per entry.
The same side-by-side view shows old and new text after "run pass 2 again".

## Checks

- **Unit tests:**
  - draft validation: caps, the name check, the script-run check, exactly the right groups;
  - the speech-rate file: written, then read by pass 2 with the 15 cps fallback;
  - `player-model.json`: every entry has a source; every undecided entry has a default;
  - the routes refuse a scene that doesn't exist and a draft with unknown keys.
- **Demo:**
  - a generated test-pattern video with tones at the invented lines' voice times, one evt scene and one movie;
  - invented draft text, including one brief that overruns its gap and one line with no time.
- **Browser check (headless Edge):** it stubs the speech API and asserts what is said and when:
  - both pacing modes;
  - F's first and second press;
  - A replacing speech;
  - the window-close rule;
  - the movie switches;
  - an edit refused over its cap;
  - the T slider moving an entry.
- **Captures:** a light and a dark screenshot of the demo room, for the portfolio (invented content only).

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Browser speech, measured | NVDA through its controller DLL; server-rendered WAVs | Exact voice fidelity | A sample disagrees with the game by ear |
| Mod behaviour in one cited file | Hard-coding it; reading the mod repo's file | A copy that can drift (made visible by sources) | The mod's rules change often |
| The next line's start as the close time | Marking box closes by hand | Window-close cuts are a worst-case estimate | Close times are needed precisely |
| A draft file for hand text | Writing `pass2.json`; the corrections log only | One more file type | Never; drafts and machine text stay apart |
| Undecided mod choices as switches | Fixing them to the walkthrough's proposals | A few more controls | ADR 0031 is decided |
| A separate page | More controls on the scene page | One more route | - |
| Tones for voices in the demo | No demo audio | The demo sounds artificial | - |

## Out of scope

Rendered preview videos. Full A/B prompt comparison. Speaking through NVDA. Setting times for unplaced lines.
Building any of the mod's playback (that's the mod's ADR 0031).
