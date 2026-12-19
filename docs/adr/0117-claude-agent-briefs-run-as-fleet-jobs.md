# 0117. Claude agent briefs run as fleet jobs on the maintainer's other machines

**Status:** Proposed
**Date:** 2026-12-19
**Design:** [2026-12-19-agent-jobs-design.md](../superpowers/specs/2026-12-19-agent-jobs-design.md)

## Context
The Metaphor mod's main session runs its worktree agents on the desktop, beside the game, the review app and the
browser. On 2026-12-18 free memory fell to about 4 GB of 31 GB and Claude Code killed background jobs twice. Another
session on the same machine relieves nothing. 13 of the last 16 agents read the game's 85.8 GB base.cpk in place, about
2 or 3 query a Ghidra project built from the exe, and every one ends with the full check and a PR.

## Decision
A new job type, `agent-brief`, leased by the broker like any job. Its input is a brief, a repo, a base commit, a model,
its requirements and an optional serial group; its data class is `derived`. The cloud broker cannot move `derived`
data and still cannot: it holds only hashes, and the brief and the hand-back move over the tailnet by SSH between the
submitting desktop and the worker. A worker on the maintainer's laptop runs it
as headless Claude Code in auto mode, in a named worktree with the project's own Claude config, so it behaves like a
subagent the main session launched. The worker adds what a top-level session lacks: the stamp check at the end, the git
hooks path, the laptop's folder denies and a block on launching the game. Workers report the local builds they hold
(game build, Ghidra), keyed by their inputs, and rebuild them from git when stale; nothing built from game files moves.
Project profiles let a second project use the same worker.

## Consequences
- Builds, tests and checks for most agent work leave the desktop; Claude usage does not, as all machines share one
  subscription.
- `derived` text never reaches the cloud; the desktop must be on to hand a job over or receive its hand-back.
- A merge conflict goes back to the same session on the same worker, so worktrees outlive their job until the PR closes.
- The lease logic has a stateful property test (Hypothesis, a broker test dependency) that checks its invariants after
  every generated step.
- The Ghidra key also exposes a stale project; the desktop's was built 2026-11-17, before 25 signature commits.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Jobs through the broker | A Claude session on the laptop taking briefs by message | Day-one simplicity; we build a job type and a worker loop | Never for the core; messages could bridge while it is built |
| Auto mode, project config, worker-added checks | An allowlist (`dontAsk`) or bypass in a locked-down user | A fixed list of what an agent may run | An agent does harm auto mode allowed |
| Each machine rebuilds Ghidra from git | Copying one machine's project; a Ghidra Server | A ~10-minute rebuild per machine after a build-script change | Agents start writing into Ghidra itself |
| Brief and hand-back over the tailnet by SSH; hashes in the broker | Letting the cloud broker carry `derived`; the worker holding the maintainer's AWS login | Handing over a job while the desktop is off | A worker submits from a machine without SSH to the worker |
| One job at a time on the laptop | Several at once | Throughput | Its memory is measured under a real job |
| Serial groups in the broker | Leaving conflicts to merge-time | Some parallelism on hot files | Conflicts stay rare without them |

## Alternatives considered
- **SSH from the Metaphor session into the laptop:** no queue or retry, and inbound SSH to the laptop is not set up.
- **Homelab VMs or Google Cloud machines first:** the mod's game data may sit only on the maintainer's own machines and
  its checks are unproven on Linux; the cloud would also hold a Claude login and the credits end 2026-12-25.
- **Code-only jobs on the laptop:** 3 of 16 recent agents, too little relief.
