# 0099. Pass 2 splits a scene too big for one call into windows, the card in window 1 and the recap in its own last call

**Status:** Accepted (maintainer, 2026-12-09); amended by the maintainer 2026-12-09 (see Amendment)
**Date:** 2026-12-09
**Builds on:** [0098](0098-pass2-larger-context-tier-for-big-scenes.md) (its "revisit when a scene estimates over
28,672 tokens" has happened).

## Context
ch1-s001, a 106-shot movie, estimates ~46,980 tokens against 28,672 of room at `MAX_NUM_CTX` 32768 (ADR 0098), so it is
skipped. Measured 2026-12-09:

| Part of s001's prompt | Estimated tokens |
|---|---|
| Shots (pass 1's per-shot descriptions) | ~43,800, of which `people` ~23,400 |
| Entries to write (30) | ~2,200 |
| Dialogue (26 lines) | ~1,500 |

Trimming cannot reach 28,672: only ~7,000 of 131,245 shot characters repeat word for word (pass 1 rewords each shot),
the JSON packaging is 20%, and even text alone without `appearance` leaves the scene at the limit. Later chapters have
longer movies.

28 of s001's 30 entries are tied to a closed list of shots (`silent:*`, and `box:*` in other scenes); `card` and
`recap` cover the whole scene. Pass 2 sends no images: the model reads pass 1's text.

## Decision
- A scene whose prompt fits keeps today's single call and its cache key: no re-run.
- A scene that does not fit is cut **between** shot-tied entries into consecutive windows of at most ~10,000
  estimated tokens (a config value; measured below). A window gets its own shots, the dialogue up to its end (see
  Amendment), the bible slice, its own entries, and the previous window's finished entries marked as context, not to
  be answered.
- The entries that play at the scene's start (`card`, `orientation`) get their own **opening call** before window 1
  (see Amendment; this replaced "in window 1, with the opening shots").
- `recap` gets its **own call after the last window**, reading every window's entries and the dialogue, no shots;
  by the scene's end every name those entries use is revealed.
- The results join into one `pass2.json`, validated by the same checks as a single-call scene; the whole-scene
  structure check runs on the joined result, not on a window.

## Window size test (2026-12-09, throwaway script, ch1-s001, each window given the previous window's entries)
The maintainer asked for the best output at any cost in passes or time.

| Budget | Windows | Windows passing hard rules | Summary (card, recap) | Joined | Model time |
|---|---|---|---|---|---|
| 10,000 | 8 (1-8 entries, 3-17 shots) | 7 of 8; w6 failed `extra` after repair | failed `name` | 25/30 entries | 121 s |
| 20,000 | 3 (5-13 entries, 28-38 shots) | 2 of 3; w2 returned no valid JSON twice (131 s) | written | 20/30 entries | 203 s |

Every call was over a length cap on its first try (`cap`, soft per ADR 0096), as single-call scenes are. Findings:
- Smaller windows did better: more entries written, less time, and the one 20k failure was the model's output
  breaking down on a 38-shot window. Window budget 10,000.
- A window is part of a scene: the whole-scene structure check (a movie holds exactly one `card`) has to be skipped
  for a window and run on the joined result.
- The summary failed `name` at 10k: it reads entries from late in the scene, which name people revealed mid-scene,
  but the card plays at the scene's start. The summary must only see names known where each of its entries plays.
- w6's `extra` most likely came from the model re-answering an id from the previous window's entries; the earlier
  entries must be marked as context, not to be answered.

## Window budget
The budget is by estimated tokens and lives in code as `config.WINDOW_BUDGET` (10,000), a module constant beside
`MAX_NUM_CTX`, not a key in `pass2-config.json`. Overlap is replaced by the previous window's entries as context
(see Trade-offs).

## Consequences
- A split scene's calls use the prompt `pass2-v4w`, and its `pass2.json` records that version and its window count.
  Single-call scenes are unchanged: `pass2-v4`, same cache key, no `windows` field.
- `<scene>/pass2.windows/` holds one cache file per call (`open.json`, each window, then the recap), so a rerun
  resumes at the first call without one.
- `pass2-runs.jsonl` gains `windows` (the shot-window count, `null` for a single-call scene; the opening and recap
  calls are not counted) and `failed_call` (`open`, `w3`, `recap` or `joined` when a split scene failed, else
  `null`); its `prompt_version` is the version the scene ran with.
- `WINDOW_BUDGET` is not in the joined cache key, so changing it does not re-run an already cached split scene
  (delete its `pass2.json` to re-run it).

## Amendment (2026-12-09, maintainer)
**Why.** The first real run (ch1-s001, 8 windows) failed window 1 on `name`: its card named Bandit Leader, Warrior
Escort, Bandit Blade and Hulkenberg, speakers of lines later in the scene. Every window had the whole scene's dialogue,
so window 1 could read names the game shows only later, and the repair note did not say which names to drop.

**Decided.**
1. **Opening call.** The start entries (`card`, `orientation`) leave window 1 and get their own call, `open` (cache
   file `pass2.windows/open.json`), run before window 1. It gets only the shots that start before the scene's first
   placed dialogue line (always at least the first shot, also when that line is at 0:00 or no line is placed), no
   dialogue and no earlier entries. Window 1 still starts at the first shot (the opening shots are in both), gets no
   earlier entries from the opening call, and the old "window 1 never closes while it holds only start entries" rule
   is gone. The recap's earlier entries include the opening call's. A skeleton without start entries has no opening
   call. The size check before any call covers it. `windows` counts the shot windows only.
2. **No future dialogue.** A shot window gets every placed line before its end (the start of the shot after its last
   shot; the scene's end for the last window) and every unplaced line that comes before the last line kept, in
   dialogue order. The window cost estimates use the cut dialogue. The recap keeps the whole dialogue.

Alongside (same day, not window-only): a `name` problem's message now names the names ("names Bram, Ilse, who the game
has not shown yet"; character names may be shown, ADR 0081), and a role speaker's own forms are no longer guarded.

## Amendment 2 (2026-12-09, maintainer)
**Why.** Pass 1 transcribes burned-in subtitles into each shot's `on_screen_text`. Pass 2 sent that to the model, the
model copied the line, and the `script-run` rule refused it. ch1-s001's opening call copied a dialogue line from shot
3's on-screen text three times out of three; ch1-s003 and ch1-s005 fail `script-run` the same way (dozens of shots carry
whole lines).

**Decided.** When pass 2 builds a scene's bundle (single-call and split scenes alike), it drops every `on_screen_text`
item that holds a `script_run_words`-word run of the scene's script: the same test as the rule (`words` and
`script_runs`), so "is a subtitle" means exactly "would trip `script-run`". Signs, title cards, UI text and items
shorter than the run length stay. The observation files and pass 1 are untouched; this is a pass 2 view only. The
bundle is in the cache key, so affected scenes re-run; the window cost estimates use the filtered bundle.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| An opening call for `card` and `orientation` (amendment) | The start entries in window 1 with the whole dialogue (s001's card named four speakers of later lines) | One extra small call per split scene; the card sees only the opening shots, not how the scene goes on | Cards of split scenes read thinner than single-call ones |
| `card` in window 1 (superseded by the row above); `recap` in its own call at the end | One summary call for both (the first test: it failed `name`, since the card plays before names revealed mid-scene); `recap` in the last window (sees only that window's shots) | One extra model call per split scene; the recap is written from pass 2's own condensed entries, not pass 1's per-shot detail, so a detail the windows left out cannot reach it | Reviewers find recaps of split scenes thinner than single-call ones |
| 10,000-token windows | 20,000 (measured: fewer entries written, slower, a 38-shot window broke its JSON twice) | More calls per scene; each window sees less of the scene at once | Window seams show (repeated or contradicting descriptions across windows) |
| The previous window's entries as context | Overlapping shots between windows | Only one window back is visible | A window needs to know about something two windows earlier |
| Split only scenes that do not fit | Split every scene the same way | Two code paths to test | Splitting proves as good as one call (then one path) |
| Cut between entries | Cut by time or shot count regardless of entries | Windows of uneven size; one huge entry (many shots) could still not fit | An entry alone exceeds a window |
| Dialogue up to the window's end (amendment) | The whole dialogue in every window (the first choice: it let s001's window 1 name speakers of later lines); only the window's own lines | A window cannot use later lines to explain what it sees | Entries misread a moment that later dialogue explains |
| Drop on-screen items that hold a script run (amendment 2) | Change pass 1's prompt so it skips subtitles (a new prompt version and pass 1 re-run on every scene: hours of GPU, and the model may still transcribe subtitles) | On-screen text that quotes dialogue is not seen: a letter or a sign that repeats a spoken line is dropped too | A dropped item turns out to be a real sign |
| Split the prompt | Summarise every shot first, then one call | Nothing in quality for small scenes; a new code path | Never for small scenes; a lossy summary would cost every entry its detail |
| Split the prompt | Trim the shots (dedupe, compact format) | Trimming alone cannot fit s001 (measured above) | Compact format may still come later for speed, as its own change |
