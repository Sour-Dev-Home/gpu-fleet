# 0124. Agent profiles clean up after each job

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (a job's worker-side steps ended at the hand-back)

## Context
On the laptop, a Metaphor job's build left a `VBCSCompiler` process (`dotnet.exe`) running after the job ended.
MSBuild's `-nodeReuse:false` stops the build nodes but not the shared compiler server, so each job can leave one
more, holding memory the next job (and the maintainer) needs. The maintainer's decision: "have the worker shut down
the .NET build servers after each agent job, so no compiler processes linger on the laptop".

## Decision
1. A profile gains an optional `after_job`: a list of argv lists, validated like `preflight` (a bad value is a
   `BadProfiles` error naming the profile and field). Default: empty. Metaphor's is
   `"after_job": [["dotnet", "build-server", "shutdown"]]`.
2. When a job ends, the worker runs that job's profile's `after_job` commands in order, in the job's worktree (the
   repo when a setup failure removed the worktree), after the hand-back is delivered (or delivery failed): the runner
   records what it needs per job and the loop calls its `after_delivery(job)` hook once `/complete` or `/fail` has
   returned, so the finished result is never held back by a clean-up. This holds for every outcome
   that reached a worktree: done, failed, setup failure, a usage-limit failure. A job rejected before it had a
   worktree (a bad brief) runs nothing. The commands come from the profile snapshot the job ran with (0121): an
   edit mid-job applies from the next job.
3. Each command gets 30 s. A failure (did not start, timeout, non-zero exit) logs one WARNING with the argv and
   the cause, never the output. It never raises and never changes the job's outcome or hand-back. One INFO line per
   job: `after-job: profile X: N of M commands ran ok`.
4. If another agent job is running on this worker when the clean-up starts, the commands are skipped and one INFO
   line says so. Skipped clean-ups are not replayed, and the last job to be delivered runs only its own profile's
   commands. The worker runs one job at a time today (the loop is single-threaded), so the guard never fires now; it
   exists so that raising concurrency (0120) cannot silently stop a running build's compiler server.
5. Nothing the clean-up raises reaches the job: the loop catches it and logs one WARNING.

## Consequences
- No compiler server outlives its job on the laptop, with no .NET knowledge in the worker.
- The commands run after the result is delivered, so a worker that dies mid-clean-up loses nothing. The next lease
  waits for the clean-up: up to 30 s per command.
- Runbook: when the worktree is gone (a setup failure), commands run in the main checkout, so use only commands whose
  meaning does not depend on the directory.
- A clean-up that always fails shows only as a WARNING per job, so check the log if `dotnet` processes linger.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A generic per-profile `after_job` field | Worker code that runs `dotnet build-server shutdown` itself | One more profile field to validate and document; each profile must name its own clean-up | A second profile needs the same step and the profile files drift |
| Skip when another agent job is running | Always run | A server may outlive a job until the last job ends | Concurrency above 1 is real and servers pile up between overlapping jobs |
| Run after the hand-back is delivered | Run before delivery (in the runner's `finally`) | Needs a loop hook, and the next lease waits for the clean-up | Never: before delivery, a worker that dies mid-clean-up loses a finished job of up to 2 hours and re-leases it, possibly opening a duplicate PR |
| A failure warns and the outcome stays | Fail the job when clean-up fails | A broken clean-up is easy to miss in the log | Lingering processes keep recurring unnoticed |

## Alternatives considered
- Kill `dotnet.exe` by name: would also kill the maintainer's own builds and IDE servers.
- Pass `-p:UseSharedCompilation=false` in the agent's build commands: lives in the project, not the worker, and the
  agent can run any build command it likes.
