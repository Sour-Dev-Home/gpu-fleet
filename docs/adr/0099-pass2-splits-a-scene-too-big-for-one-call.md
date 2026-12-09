# 0099. Pass 2 splits a scene too big for one call into windows, then writes the card and recap from them

**Status:** Proposed (approach chosen by the maintainer, 2026-12-09; window details still open, see below)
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

## Decision (so far)
- A scene whose prompt fits keeps today's single call and its cache key: no re-run.
- A scene that does not fit is cut **between** shot-tied entries into consecutive windows that each fit. A window
  gets its own shots, the scene's whole dialogue, the bible slice and only its own entries.
- After the windows, one **summary call** writes `card` and `recap` from the windows' entries and the dialogue, with no
  shots. The results join into one `pass2.json`, validated by the same checks as a single-call scene.

## Open (decided before the spec is written)
Window size (by token budget or by shot count), overlap between windows, what a window is told about its
neighbours, consistency of how windows describe the same person, caching and repair per window.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Windows plus a summary call for `card`/`recap` | `card` in the first window, `recap` in the last | One extra model call per split scene; the card and recap are written from pass 2's own condensed entries, not pass 1's per-shot detail, so a detail the windows left out cannot reach them | The summary's card or recap misses things reviewers expect |
| Split only scenes that do not fit | Split every scene the same way | Two code paths to test | Splitting proves as good as one call (then one path) |
| Cut between entries | Cut by time or shot count regardless of entries | Windows of uneven size; one huge entry (many shots) could still not fit | An entry alone exceeds a window |
| Whole dialogue in every window | Only the window's own lines | ~1,500 tokens per window | Dialogue alone grows past a few thousand tokens |
| Split the prompt | Summarise every shot first, then one call | Nothing in quality for small scenes; a new code path | Never for small scenes; a lossy summary would cost every entry its detail |
| Split the prompt | Trim the shots (dedupe, compact format) | Trimming alone cannot fit s001 (measured above) | Compact format may still come later for speed, as its own change |
