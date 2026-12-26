# 0119. An agent job is done only when it delivered; a profile preflight checks the machine first

**Status:** Accepted (maintainer, 2026-12-19)
**Date:** 2026-12-19
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (the hand-back's `outcome` rule, and a new profile field)

**Amended by** [0123](0123-preflight-also-runs-at-worker-start.md) (2026-12-20): the preflight also runs once at worker start and on a profile reload.
**Amended by** [0129](0129-an-agent-job-can-stop-for-a-decision-and-reports-progress.md) (2026-12-20): a third ending, `needs_decision`, with no PR.
**Amended by** [0148](0148-a-job-can-be-report-only.md) (2026-12-25): a job submitted as report-only is `done` with a report, a passed check and no PR.

## Context
The first real agent job (2026-12-19) ran 22 minutes on the laptop and delivered nothing: the .NET SDK the Metaphor
mod needs was missing, the check never finished, no commit and no PR were made. The hand-back still said
`"outcome": "done"`, because the worker called a job done whenever the hand-back stamp was present. So
`fleet-agent wait` exited 0 for a job that did nothing, and the 22 minutes were spent finding out what a one-second
command would have said.

## Decision
1. **Outcome rule.** The worker hands back `done` only when the PR lookup finds a PR for the worktree's branch and the
   agent's reported check passed (`check.passed` in its structured answer, the value the hand-back carries). Otherwise
   `failed`, with reason `not_delivered` (no PR) or `check_failed` (a PR, but the check did not pass). No PR wins
   when both hold. The PR is looked up once. `fleet-agent wait` is unchanged: 0 done, 4 failed, and it prints the code.
2. **Preflight.** A profile may list `"preflight": [[argv], ...]`, like `handback_checks`. Each runs in the new
   worktree (so repo files such as `global.json` apply) after it is made and before any build or claude, at most 60 s
   each. The first non-zero exit, timeout or missing executable ends the job with reason `setup`; claude never runs.
   The report names the command and its exit code, never its output. A preflight job's worktree and branch are
   removed (nothing of the agent's to keep), and the job completes with that hand-back rather than a `/fail`, so
   it is not retried on another machine by itself: the caller sees the cause and chooses.

## Consequences
- A job that opened no PR (a research brief, a refusal) now reads `failed`. Briefs that mean to deliver no PR are not
  supported yet; the hand-back's report is still returned.
- A fresh profile can name the tools its project needs (`dotnet --version` for Metaphor) and fail in seconds.
- Reason codes are not a closed list at the broker: `wait` accepts any `[a-z_]` code, so no broker change was needed.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| `done` needs a PR and a passed check; preflight commands in the profile, `setup` hand-back | Keep `done` on the stamp alone; or have the broker retry a setup failure on another worker | Jobs that legitimately end without a PR read as failed; a setup fault is not auto-retried elsewhere | Briefs that deliver no PR become common, or a second worker can take over a setup failure |
