# 0137. Admission holds only the part of a running job's peak that free memory does not already show

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0130](0130-agent-workers-take-as-many-jobs-as-memory-and-dependencies-allow.md) (the unreached-peak rule)

## Context
ADR 0130 admits another agent job while
`free - reserve - held >= next peak`. Here `held` is the full predicted peak of every running job whose hand-back checks
have not run yet. But a running job already uses memory: its Claude tree, and any builds or tests it has started.
That use is already missing from `free`, so the rule counts it twice: once in `free` and again in `held`.

The laptop's three-job trial (2026-12-21, 00:51-03:29Z, gpu-fleet 1d84dc8, 311 samples every 30 s) measured it.
Its settings were a reserve of 4,096 MB and a predicted peak of 4,250 MB per job.

- **Baseline:** 19,813 MB free with no jobs.
- **First hold, 01:00:07Z:** 16,594 MB free with two jobs running, 8,500 MB held.
  - The check was 16,594 - 4,096 - 8,500 = 3,998 MB, which is 252 MB short of 4,250.
  - Those two jobs were already using about 3,200 MB (19,813 - 16,594), and the check counted that memory twice.
  - The worker was admitted 10 s later, at 16,874 MB free.
- **Second hold, 01:00:36Z:** 15,585 MB free, with the same two jobs held.
- **Lowest free memory:** 13,525 MB, with two jobs and one gate holder. That is 9.4 GB above the reserve.
  - With three jobs, free memory stayed at about 17.5 GB or more.
  - The pagefile grew from 176 MB to 191 MB.
- **Throughput:** 2 jobs done and 1 failed in 2 h 36 min, about 1.15 jobs per hour.
  - Three jobs ran at once only once, for about 5 minutes.
  - After that, slots stayed free because nothing was queued. Admission was not the limit.

So the double-count is real, but in this trial it cost seconds. It will cost more when the queue is full: with two
jobs before their checks, a third is held as soon as those two use more than about 2.7 GB between them, even though
the worst measured moment left 9.4 GB spare.

## Decision
1. **Hold only what free memory does not yet show.** For each running job that has not reached its peak, hold
   `max(0, predicted peak - the job's process tree now)`, not the full predicted peak.
   - The tree is every process the job started (Claude, the hand-back checks, local builds) and all their
     descendants.
   - Parent links can't find them: Git Bash starts native programs through a short-lived process, so a job's pytest
     or dotnet has a dead parent (ADR 0133). Membership is tracked at launch instead.
     - **On Windows:** each job gets its own Job Object, nested in the worker's. Descendants join it whatever
       happens to their parent.
     - **On Linux:** each launch already starts a new session. The job records each session id with its leader's
       start time, and counts a session only while that leader is alive with the same start time. A pid number
       reused by a later process then never matches. A session whose leader is gone is forgotten.
   - Free memory is read before and after the job readings, and the lower value is used, so a process exiting
     between the reads can't make admission looser.
   - Each process counts its private resident memory: `PrivateWorkingSetSize` on Windows, `RssAnon` on Linux.
     Shared pages are left out, so the same page is never subtracted twice.
   - The memory is read at each `admit()`. The module stays stdlib only, like the rest of `admission.py`.
2. **When the tree can't be read, hold the full peak.** If reading the tree fails, or the process is gone, the job
   holds its full predicted peak, as today. An error makes the worker more careful, never less.
3. **Everything else in 0130 stays.**
   - A job is still "reached" once its checks have run.
   - The ceiling (3), the reserve, and `unreach` on a resumed session are unchanged.
   - The gate (`scripts/heavy`) is still the second check, so a wrong prediction still makes a step wait. It never
     runs the laptop out of memory.
4. **The hold line names the trees.** The hold line adds the measured tree total, so the next trial shows the two
   counts directly, for example: `holding: ... 8500 MB peak, 3100 MB already in use, 5400 MB held for 2 running jobs`.

## Consequences
- With two jobs mid-run, a third is admitted whenever the true headroom covers it. In the 01:00:07Z case, the hold
  would have been about 5,300 MB, and the check would have passed with about 3 GB to spare.
- **Build servers count on Windows.** A detached build server (VBCSCompiler, an MSBuild node) stays in the job's Job
  Object, so its memory counts.
  - On Linux, a process that starts its own session leaves the job's count, and so do the processes a session's
    leader leaves behind when it exits (such as build servers outliving `dotnet`). The rule then holds more than it needs,
    which is safe. It never holds less.
  - A child started in the instant before its parent joins the Job Object is missed the same way, on the safe side.
- One more measurement on each poll: a process snapshot every 5 s while holding.
  - That is cheap next to a lease poll, but it is new code that touches the OS.
- The trial numbers can't be repeated exactly. The next trial needs a queue that stays full, because this one ran out
  of jobs.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Subtract each job's measured process tree | Keep 0130 as is (hold the full peak) | New ctypes code and a snapshot per poll | A full-queue trial shows holds still cost minutes, or never cost any |
| Subtract the tree only | Subtract the whole drop in free memory since the job began | Build servers outside the tree stay double-counted (safe side) | Detached build servers turn out to hold most of a job's memory |
| Full peak when the tree can't be read | Treat an unreadable tree as zero | A read error can hold a job back | Reads fail often enough to matter |
| A per-job number | Lower the per-job cost in step-costs.json instead | Nothing lies about what a step costs | Never: the cost is measured; the double-count is the bug |

## Alternatives considered
- **Keep 0130 unchanged.** That is honest for this trial, which lost about 10 s. It is the right call if the laptop
  rarely has a full queue. The cost grows with the queue, though, and a full queue is the point of the agent fleet.
- **Subtract the drop in free memory since each job began.** With several jobs starting at different times, the drop
  can't be split between them, and other programs on the laptop move it too.
- **Raise the ceiling or lower the reserve.** Neither changes the double-count. Each only moves where it bites.
