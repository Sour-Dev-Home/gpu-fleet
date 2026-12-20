# 0123. The preflight also runs once at worker start

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0119](0119-a-job-is-done-only-when-it-delivered-and-a-preflight-checks-the-machine.md) (the preflight ran only per job)

## Context
On 2026-12-20 the laptop worker was restarted from a PowerShell window opened before Node was installed, so it
inherited a PATH without npm. The profile's new preflight check (`npm.cmd --version`) would have caught that, but
only when the first job arrived, possibly hours later. The maintainer wants environment problems visible in the
worker's start-up output, while he is still at the keyboard.

## Decision
1. At agent-worker start, after the profiles load and before the first lease, every profile's `preflight` commands
   run once, in that profile's `repo` directory (there is no job worktree yet). They use the same command runner
   and the same 60 s limit as the per-job check. Each profile logs one INFO line (name, version fingerprint,
   "N of M checks passed"); each failing command logs one WARNING with its argv, the exit code, "timed out" or "did
   not start". Only a non-zero exit adds output: the last non-empty line, at most 200 characters (never for "did not
   start" or "timed out"). Only "did not start" adds "and the worker restarted", because a missing program usually
   means a stale PATH. One INFO line before the loop says how many profiles run and the 60 s limit, so a slow start
   does not look like a hang. A profile whose `repo` directory is missing logs one WARNING, "repo directory not
   found: <path>", with no restart hint, and its commands are skipped.
   Preflight commands must be version or probe commands, never ones that print project content (derived text stays
   out of logs); the one-line tail goes to local logs only, never to a report or the broker.
2. A failure only reports. The worker keeps leasing; the per-job preflight (0119) still fails those jobs with
   `failed: setup`, and the other profiles keep working. A bad profile file at start still stops the worker (0121).
3. When a reload (0121) loads a new profile version, the reloaded profiles' preflight runs once the same way. That
   happens where the reload is detected, at the start of a job before its snapshot is used; jobs run one at a time on
   that thread, so it never overlaps another job. An unchanged version does not run it again.

## Consequences
- A stale PATH or a missing tool shows in the start-up log within seconds.
- A reload that changes the version delays that one job's start by up to 60 s per preflight command.
- The start-up run uses the repo checkout, not a fresh worktree, so a check that depends on files in the worktree
  at the base commit (a `global.json` pin) can differ; the per-job run stays the authority.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Report at start and on a version reload; keep running | Exit the worker on a preflight failure | A broken profile does not stop the worker at once, so a profile that never works still holds its lease slot until its first job fails at setup; in exchange one broken profile cannot take the healthy ones down, and a restart (which costs the vault password) is not forced by a check that may be flaky | Jobs for a broken profile are being leased and failed repeatedly, or several profiles share one worker and the noise matters |
| Log only the last output line (200 characters) of a non-zero exit | A longer tail, or none | Less context for diagnosing a failure from the log alone (run the command by hand); in exchange a command that prints project content leaks at most one line, to local logs | A preflight command needs more output to be diagnosed, and it is known to print nothing private |
| Report at start and on a version reload; keep running | Do nothing (per job only) | A few seconds of start-up time and a repo-directory run that may differ from the worktree run | The preflight commands become slow or have side effects |
