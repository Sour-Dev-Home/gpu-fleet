# 0131. Laptop agent jobs may read the local game install

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (what an agent job may read), and the maintainer's
2026-12-19 decision that game data stays out of the derived-only agent worker

## Context
Most of the Metaphor mod's queued work needs game data: extraction tools read the install through `METAPHOR_GAME_EXE`
and unpack into a git-ignored `extracted/` folder per worktree. Laptop agent jobs could only take work that needs no
game files, so that work stayed on the memory-short desktop.

On 2026-12-19 the maintainer decided that footage jobs run in a separate worker with a footage-cleared token, never in
the derived-only agent worker. That rule was about footage (video copied to the laptop), but it also kept every game
file out of agent jobs.

The laptop already has the game through Steam (app 2679460, about 86 GB). Checked read-only on 2026-12-20:
- `METAPHOR.exe` sha256 `548ddc955c17...09504`, the build the tools pin (Steam build 18330018).
- Steam's auto-update was set to "always keep updated".
- C: has 106 GB free, and the agent worktrees are on the same drive.

## Decision
1. **Metaphor agent jobs on the laptop may read the local Steam install.**
   - The worker's metaphor profile sets `METAPHOR_GAME_EXE` in the job environment. Briefs and agent commands never
     name the path.
   - Only the metaphor profile gets it.
2. **Game-derived output stays where today's agent output stays.**
   - Extraction goes into the worktree's git-ignored `extracted/`. It is `derived` data: it never reaches the broker,
     cloud storage or a commit. The hand-back carries what it carries today.
   - Worktree cleanup (0117) removes `extracted/` with the worktree.
   - Jobs still never launch the game. The profile's existing hooks keep blocking it.
3. **The build is held.**
   - Steam's setting for the game becomes "only update when I launch". Agent jobs never launch it, so the build stays
     at 18330018 until the maintainer updates it on purpose.
   - The tools' hash check refuses any other build, so a patch makes jobs fail loudly instead of reading the wrong
     build's data.
   - A preflight entry checks the appmanifest's `buildid` against the pinned build, and that `METAPHOR_GAME_EXE`
     exists. This is cheaper than hashing the exe at every job.
4. **The agent worker's token stays `derived`-only.** Reading a local install moves no game data through the fleet.
   Footage (video) still runs only in a separate footage-cleared worker, as decided on 2026-12-19.
5. **Ghidra's project (`out/ghidra`, 6.5 GB) is not copied** until disassembly jobs become common.

## Consequences
- Most of the Metaphor queue can run on the laptop, and the desktop keeps its memory.
- Each worktree that extracts uses disk for `extracted/`. With about 2 jobs at once and 106 GB free, a full extraction
  per job is affordable; cleanup bounds it.
- A game update needs a coordinated step: update the laptop's game, the desktop's, and the pinned hash together.
  Until then, laptop jobs that need game data fail at preflight or at the hash check.
- The game's files on the laptop are readable by agent jobs. The guarantee that they never leave rests on the same
  hooks and data-class rules as all derived work: the private-info and secret hooks on commit, and no broker path for
  derived content.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The Steam install already on the laptop | Copying the desktop's install over the tailnet | Steam could still update the game if the maintainer launches it on the laptop | A launch on the laptop breaks the build |
| Hold updates with "only update when I launch" | Leave auto-update on and rely on the hash check | A manual update step | Steam changes how that setting behaves |
| Read in place, extract per worktree | One shared `extracted/` for all jobs | Disk per worktree | Extraction is slow enough to need a cache |
| Agent worker stays derived-only | A footage-cleared agent worker | Footage jobs still need the separate worker | Footage work moves into agent briefs |

## Alternatives considered
- **Copy the install over the tailnet at the pinned build:** the exact bytes, with no Steam drift, but 86 GB of
  transfer for something already installed at the right build.
- **Keep game work on the desktop:** the desktop is the memory-short machine that ADR 0117 moved work away from.
