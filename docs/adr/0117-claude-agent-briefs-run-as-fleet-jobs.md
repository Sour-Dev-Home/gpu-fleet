# 0117. Claude agent briefs run as fleet jobs on the maintainer's other machines

**Status:** Accepted (maintainer, 2026-12-19)
**Date:** 2026-12-19
**Amended by** [0119](0119-a-job-is-done-only-when-it-delivered-and-a-preflight-checks-the-machine.md) (2026-12-19): a hand-back is done only with a PR and a passed check; a profile preflight.
**Amended by** [0121](0121-agent-profile-edits-apply-from-the-next-job.md) (2026-12-19): the profile file is re-read when it changes, from the next job.
**Amended by** [0124](0124-agent-profiles-clean-up-after-each-job.md) (2026-12-20): a profile's `after_job` commands run after each job.
**Amended by** [0127](0127-tailnet-jobs-must-name-a-profile.md) (2026-12-20): a tailnet job's `requires` must include a `profile:` item.
**Amended by** [0128](0128-a-local-relay-submits-agent-jobs.md) (2026-12-20): sessions submit through a local relay the maintainer starts.
**Amended by** [0129](0129-an-agent-job-can-stop-for-a-decision-and-reports-progress.md) (2026-12-20): a job can stop for a decision; progress reports reach the desktop.
**Amended by** [0131](0131-laptop-agent-jobs-read-the-local-game-install.md) (2026-12-20): metaphor jobs on the laptop may read the local game install.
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

Once claude has run in the job's worktree, a failure (the hand-back checks after two resumes, the time limit, a claude
error) completes the job with a failed hand-back (`"outcome": "failed"` and a reason code) instead of a broker
failure. Q161 stays as it is: a `derived`-only token cannot end a job at the broker, so every broker failure would
rerun the agent on a new branch, up to three attempts, each able to open an auto-merge PR. The broker still fails the
job for what comes before the agent runs (a bad brief, an unknown profile, the SSH copy, a local build, claude that
never started) and for the usage limit past its longest wait. The worker records each attempt of a job separately.

## Consequences
- Builds, tests and checks for most agent work leave the desktop; Claude usage does not, as all machines share one
  subscription.
- `derived` text never reaches the cloud; the desktop must be on to hand a job over or receive its hand-back.
- A merge conflict goes back to the same session on the same worker, so worktrees outlive their job until the PR closes.
  A failed attempt without a PR keeps its worktree 7 days for a human, then cleanup removes it (branches stay).
- A failed agent job is `done` at the broker: dashboards count it as done, and only its hand-back (and
  `fleet-agent wait`, exit 4) says it failed. In return, a failure is never rerun into duplicate branches and PRs, and
  a follow-up can resume its session.
- `worktree.py` sets `extensions.worktreeConfig=true` in the profile repo's shared git config, so each agent worktree
  can set its own `core.hooksPath` with `git config --worktree` while the main checkout keeps its hooks.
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
| A failure after the agent ran completes the job with a failed hand-back | `/fail` with the broker's retries; a flag letting a `derived` token end a job (changing Q161) | The broker's own view of the failure: the job reads `done` there | A failed agent should be retried automatically |
| Serial groups in the broker | Leaving conflicts to merge-time | Some parallelism on hot files | Conflicts stay rare without them |

## Alternatives considered
- **SSH from the Metaphor session into the laptop:** no queue or retry, and inbound SSH to the laptop is not set up.
- **Homelab VMs or Google Cloud machines first:** the mod's game data may sit only on the maintainer's own machines and
  its checks are unproven on Linux; the cloud would also hold a Claude login and the credits end 2026-12-25.
- **Code-only jobs on the laptop:** 3 of 16 recent agents, too little relief.
