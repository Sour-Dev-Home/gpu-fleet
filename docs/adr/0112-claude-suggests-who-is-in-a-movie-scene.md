# 0112. Claude suggests which of the cast are on screen in a movie scene

**Status:** Accepted (by the maintainer, 2026-12-16)
**Date:** 2026-12-16
**Amends:** [0097](0097-bible-appearances-spoken-and-seen.md) (movie scenes got no suggestions),
[0106](0106-pass2-written-by-sonnet-through-claude-code.md) (derived text went to Anthropic in pass 2 only) and
[0110](0110-a-chapter-runs-from-fleet-review-one-step-at-a-time.md) (the Cast step runs a second command).

## Context
Pass 2 names a person only when the confirmed cast says they are in the scene. For a silent person that comes from the
game's event files (ADR 0097), which movies do not have. So in chapter 1's movies the texts said "blue-haired youth" (s001)
and "a youth and a fairy" (s006) for the two main characters, although both names were allowed there. The maintainer found it
while reviewing.

## Decision
1. **One Claude call per movie scene** (`seen-v1`, Sonnet through Claude Code, as ADR 0106) gets the cast's ids, labels and
   looks, and each shot's description. It answers with the shots that show each person, and whether it is sure.
2. **Same file, same question.** Answers become suggestions in `bible.seen.json` (`likely` when sure, else `possible`), so
   the cast page asks "On screen | Not here" as for in-engine scenes. Nothing reaches pass 2 without the reviewer's yes.
3. **The reviewed looks are used** when `bible.json` was confirmed from this draft; else the draft's.
4. **What is sent:** no speaker names and no script line; a sentence of a description holding a script run is dropped first.
   A label can itself hold a name the reviewer wrote there. Ids and shots that were not sent are ignored.
5. **`fleet-pass2 bible --seen --movies`** does it. Plain `--seen` still calls no model and keeps the movie answers of the same
   draft. Each scene keeps a hash of its descriptions and of each person's look, so a re-run asks only about what changed:
   a new look asks about that person, new descriptions ask about everyone. The file is written after every scene. A scene this run has no data for
   (no event file, lost descriptions, a failed call) keeps the suggestions it had.
6. **The Cast step runs it after the draft** and never fails because of it. The Cast row names the movies the file has no
   answer for. A call gets 4 minutes; a timeout or the usage limit stops the rest.

## Consequences
- Trial on chapter 1's four movies, writing nothing: 25 s, about 84,000 tokens. It found the protagonist in s001 (43 to 45
  shots) and both in s006. It also found Gallica in s001, in the satchel, where the cast had no appearance for her.
- It was wrong once while "sure": a grey-haired man with cat ears in s001 is not the cast's man with grey cat ears. A
  stricter prompt did not change that.
- A new first appearance moves where a person is introduced, so pass 2 rewrites the scene that introduced them before.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Match words with words | Send frames and the cast's pictures | Two people worded alike are confused | Wrong "likely" matches cost real review time |
| The reviewer answers per scene | Accept "likely" by itself, or ask per shot | A click per person and scene; one wrong shot cannot be taken out | A wrong shot reaches a text |
| Claude on the subscription | The local 8B model | About 84,000 tokens a chapter, not in the Pipeline page's token rings | Usage limits bite |
| A failed scene does not stop the cast | Block the review | Asking again means running the command by hand | It happens in practice |

## Alternatives considered
- **Let pass 2 match people itself**, from the whole cast: no review step, and a wrong name would go straight into a text.
- **Mark movies by hand on the cast page:** no model call, but 106 shots to look through in s001 alone.
