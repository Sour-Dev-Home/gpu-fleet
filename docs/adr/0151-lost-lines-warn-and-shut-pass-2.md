# 0151. A border that loses a line warns, shuts Pass 2, and weak lines outside stay out

**Status:** Accepted (2026-12-30)
**Date:** 2026-12-30

## Context
A scene's border can be moved inside a spoken line, or over a neighbour's lines, with nothing said. Pass 2 then times
its cues around lines the scene no longer holds. Design:
[2026-12-30-gaps-and-missed-scenes-design.md](../superpowers/specs/2026-12-30-gaps-and-missed-scenes-design.md), Part 2.

## Decision
1. **Strong means matched at 0.8 or better.** A line on a border is inside (the app's 0.5 ms tolerance).
2. **While a border moves, the scene page states what the move does:** strong lines of this scene cut off, and strong
   lines of another scene taken in, with their times. Save then reads "Save anyway" and one click saves. "Looks right"
   is hidden meanwhile, since a confirm stores the borders shown and would ignore the move. With nothing moved, the page
   names this scene's strong lines already outside its borders, with their times, and "Looks right" stays. Lines of a
   dropped scene (0150) do not count.
3. **The Pass 2 step stays shut** while a scene it has yet to write has a strong line of its own outside its borders.
   Its reason line names the first such scene, linked, and the run is refused. An unreadable `lines.json` shuts it too.
   So does a `names.json` that differs from what the names log says, until it is rewritten on the Names page.
4. **Weak lines that are not wholly inside the borders are left out** of Pass 2's timing and its cue timing check, as
   are lines without a time.
5. **Nothing already written changes because of this.** A `pass2.json` whose key, or whose timing inputs, match the
   old rule (every line placed) counts as current and is not rewritten or re-timed. `lines.json` is not touched.
6. **A run from the app writes only what the gate checked.** It names each scene still to write with `--scene`, worked
   out when the writing starts, and checks the gate again then. Only those scenes are recorded as read with the inputs of
   that run; with none, no writing runs. Cue timing keeps its own list ([0145](0145-a-movie-cue-is-timed-by-what-is-on-screen.md)):
   movie scenes with no complete record of the current version and no saved review, written by this run or not.

## Consequences
- A missing `lines.json` warns about nothing.
- A scene already written is not held by the gate, so approved scenes are not blocked after the fact.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Accept the old key as current | Rewrite every scene with a weak line outside | Those scenes keep cues timed around that line until something else changes them | Prompt version changes, which rewrites them anyway |
| Gate only the scenes to be written | Gate every scene | "Write again" and `fleet-pass2` by hand rewrite without the gate; only the save warning covers them | A lost line reaches a card that way |
| Warn and let the save through | Refuse the save | A lost line can be saved by mistake; Pass 2's gate is the backstop | The warning is routinely clicked through |
| 0.8 as the bar | Block on any match | A real line matched poorly is dropped from timing without a word | A cue lands on speech that was matched under 0.8 |

## Not covered
- The "Write again" runs of single scenes and `fleet-pass2` run by hand are not gated.

## Alternatives considered
- **Filter `lines.json` on save:** it would change its hash, which the on-screen boxes are matched by.
