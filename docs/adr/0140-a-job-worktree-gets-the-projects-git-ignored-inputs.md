# 0140. A job's worktree gets the project's git-ignored inputs

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md)

## Context
A job runs in a fresh `git worktree add` of the project (ADR 0117). A fresh worktree has only tracked files, but
the Metaphor mod's check needs two git-ignored files from the main checkout:

- `extracted/game-build.txt`: the game build the extracted data came from. Missing in jobs 14, 15 and 16
  (2026-12-21). Job 16's first full check failed on it. Each job then wrote its own copy from the exe hash, so
  each run cost a failed check, and the file was made three different ways.
- The private patterns file: the private-information check's private list. With it missing, job 16's check ran
  on the general patterns only, and passed without saying so. A job's PR could carry something only the private
  list catches.

## Decision
1. **A project profile may list `seed_files`.** These are repo-relative paths, copied byte for byte from the
   profile's `repo` (the main checkout) into each new job worktree, right after `git worktree add` and before
   Claude starts.
2. **Each seed must be git-ignored in the new worktree** (`git check-ignore`). Otherwise the job fails before
   Claude runs. This keeps a seed, above all the private list, out of every commit a job makes.
3. **A missing seed fails the job before Claude runs** (`bad_input`, not retried), naming the path, so no tokens
   are spent on a check that can't pass or would pass on less than it should.
4. **Paths are checked when the profile loads:** relative, no `..`, no drive or leading slash, at most 20 entries.
5. **Contents are never read, logged or sent.** The worker copies the files; ids and paths only in logs.
6. Metaphor's profile on the laptop lists the two files above.
7. **At hand-back the worker scans every commit of the job for a seed path** (`git log --name-only` over
   `base..HEAD`, so a seed added in one commit and removed in the next is still found), and again after its own
   "work so far" commit for a decision. A hit fails the job `bad_input` (not retried), as a failed hand-back, not a
   `/fail`. The worker pushes nothing. If the agent already opened a PR, the worker turns its auto-merge off and
   closes it with a comment naming the path (never contents), and the hand-back records the PR. These steps are
   best effort: a `gh` failure is logged by type name and never hides the `bad_input`. A step's exit code proves
   nothing, so the worker reads the branch's PRs again and reports what `gh` then says in the hand-back field
   `pr_stopped`: `true` (no PR of the branch is open, merged or set to auto-merge), `false` (one still is) or `null`
   (`gh` could not tell, so one may be open). Only `true` is safe to trust. A follow-up whose registry entry has no
   recorded base cannot be scanned and fails `bad_input` the same way; a scan that cannot run (a git failure or
   timeout) fails with its own reason, not retried. Both stop the PR too, with a comment that names no path: the
   seed-file check could not run, and its contents must not merge until a person checks the branch.

Separately, with no code change: the Metaphor session adds one line to its brief template, telling jobs to run
`dotnet` through `scripts/heavy` from the start. Four direct runs in three jobs were refused by the memory gate
and repeated, each a wasted round-trip.

## Consequences
- Jobs check against the same build file and the full private list as the main checkout.
- A copied file can go stale if the main checkout's copy changes mid-job. That's acceptable: jobs are at most
  2 hours long, and both files change rarely.
- A machine without the files can no longer run that project's jobs until they exist. This is intended: it fails
  loudly instead of checking less.
- **A residual the worker cannot close.** The agent pushes its own branch before the scan, so a seed it commits
  can reach GitHub (as a branch, and as a closed PR's commits) before the worker looks. The scan stops a merge that
  has not happened yet, not the exposure: a PR the agent set to auto-merge can merge during the check-settling
  resumes, before the final scan. The project's CI must therefore also refuse a tracked file that matches
  `.gitignore`. For Metaphor that is a change in the Metaphor repo, not here.
- **Recovery.** A worker commit that swept a seed in stays in the kept worktree, so follow-ups fail `bad_input`
  until a person removes that commit.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The list lives in the profile's `seed_files` (per machine) | A list in worker code | A profile edit on each machine | A seed is needed by every project |
| Copy each seed | A symlink or hardlink to the main checkout | A job sees a snapshot, not live edits | A seed gets large (copying costs time) |
| A missing seed fails the job before Claude runs | Warn and run anyway | A job can't start on a half-set-up machine | Never, for the private list |
| A seed that isn't git-ignored fails the job | Copy it anyway | A misconfigured profile stops jobs | A project needs a tracked seed (it shouldn't) |
| Scan at hand-back and close the PR | A worker pre-push hook chained to `hooks_path` (bypassable with `--no-verify`; needs pass-through for every hook name) | A seed can reach GitHub before the scan; the project's CI is the backstop | A hook that cannot be skipped with `--no-verify` and passes every hook name through is cheap to keep |
| The `scripts/heavy` line goes in the brief template | A line in the worker's preamble | It depends on the Metaphor session's template | A second project needs the same rule |

## Alternatives considered
- **Let each job make the files itself** (today's behaviour). It costs a failed check per job, makes the build
  file three different ways, and the private list can't be made by a job at all.
- **Commit an encrypted private list** (sops + age, as in `docs/secrets.md`). It adds a key on every worker for a
  file that only needs to be present, not shared, and puts the private list in git history, even encrypted.
