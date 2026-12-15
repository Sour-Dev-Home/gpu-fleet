# 0106. Pass 2 is written by Sonnet through Claude Code, one call per scene

**Status:** Accepted (2026-12-15: the maintainer read the chapter 1 trial and approved sending derived text to Anthropic under this ADR)
**Date:** 2026-12-15
**Builds on:** ADR 0104 (shot descriptions by Sonnet), ADR 0105 (pass 2 v6).
**Amends:** ADR 0067 and the 2026-11-25 rule that `derived` text stays on the maintainer's backends, for this one step;
ADR 0068 (the pinned local model is now the fallback writer); ADR 0099 (the Sonnet writer uses no windows).

## Context
- **Pass 2 loses most of the story.** Of 150 hand-checked events in s001, s006 and s007, the shot descriptions state 84%.
  Pass 2 v6 on the local 8B states 22% in its brief texts and 15% in its full texts.
- **The same input with Sonnet keeps far more** (blind judges, one run, same prompt, schema, checks and trimming):

  | | 8B brief | Sonnet brief | 8B full | Sonnet full |
  |---|---|---|---|---|
  | Events stated | 22% | 32% | 15% | 56% |
  | Opens with a key action | 42% | 67% | 23% | 67% |
  | False claims | 3 | 1 | 1 | 1 |

- **The bar was set before the test:** 5 points more recall, or 15 more on openings, with no more false claims and no
  fewer scenes written. Sonnet passed both, and wrote three of three scenes on the first try.

## Decision
- **`fleet-pass2 run` writes with Sonnet by default:** one isolated `claude -p --model sonnet` call per scene on the
  maintainer's subscription, with no tools, no project or user settings, and the answer schema enforced.
- **`--writer local` keeps the pinned Ollama model and its windows.** Nothing falls back on its own, so one chapter never
  mixes two writers unnoticed; `pass2.json` and the run log name the model.
- **What may leave the maintainer's machines:** one scene's bundle, which is the shot descriptions, pass 1's notes, the
  confirmed bible's labels and descriptions, names, ids and times. It goes to Anthropic, in this step only.
- **The game's own lines are filtered out first.** Dialogue words are empty (ADR 0105). Sentences in the shot notes, the
  card and the bible that hold a 6-word script run are dropped. An on-screen text goes when it shares 3 words in a row
  with a line, is a 2-word piece of one, or holds a whole line. A repair note never quotes the copied words.
- **Only the subscription can be used:** the call runs without any `ANTHROPIC_*` or `CLAUDE_CODE_USE_*` variable.
- **`--out DIR`** writes a run to another folder, so it can be checked before it replaces the chapter's files.
- The prompt stays `pass2-v6`, the version that was measured.

## Consequences
- **Cost:** the three test scenes used about 377,000 subscription tokens, cache reads included. A usage limit stops the
  chapter, and a re-run continues at the first unwritten scene.
- **Chapter 1 with the built writer (2026-12-15):** 8 of 8 scenes written, 91 entries, 2m09s in all, about 562,000
  tokens. Three scenes used a repair. s001 alone takes 6m48s on the local GPU.
- **Runs are not byte-reproducible,** and `sonnet` is an alias. The run log records the model it resolved to. The cache key
  does not hold it, so a new Sonnet does not rewrite a finished scene.
- **A short quote can still get through.** A game line under 6 words inside a longer sentence is not detected. Frames with
  subtitles already go to Anthropic in the description step (ADR 0104), so this adds little that was not sent before.
- **The first runs sent some game text.** In the test, two pass 1 notes in s001 held a script run. In the first chapter
  run, 11 on-screen texts were pieces of a line; code review found them, and the filter above now drops them.
- **A real sign can be lost** when it shares words with a line. The shot descriptions usually mention it too.
- **Scenes with dialogue boxes:** on the five scenes with no event key, a blind judge preferred Sonnet to the 8B in 34 of
  35 entries (1 tie), with 0 serious errors against 3. The two styles are easy to tell apart, so the blinding was weak.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Sonnet on the subscription | The local 8B | Offline runs, derived text kept at home, a seed | A local model passes the same bar |
| One call per scene | Windows | A bound on call size | A scene is too big for one call |
| Sonnet | Opus | Possibly more events; not tested here | Recall stops improving with Sonnet |
| No automatic fallback | Falling back to the 8B at a limit | A chapter that always finishes | Limits often block a chapter |
| Filter by script run | Sending only the descriptions | Certainty that no short line is sent | A short line turns up in a check |

## Alternatives considered
- **Restructured shot descriptions** (events and looks apart): the descriptions already state 84%, so they are not the
  bottleneck. Not run.
- **The metered API:** ruled out by the maintainer.
