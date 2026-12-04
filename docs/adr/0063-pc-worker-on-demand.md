# 0063. The PC worker runs on demand, not at logon

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04
**Supersedes:** [0059](0059-pc-worker-at-logon.md)

## Context
ADR 0059 started the PC worker at every Windows logon so a batch never waits for someone to start it. The PC is
also the maintainer's everyday machine, and its CPU and GPU are needed for other work: on 2026-12-04 the
maintainer decided the worker should not run by default ("I don't really want the pc worker running ... the compute
is important"), only when a test or a batch needs it.

## Decision
- The logon task stays installed but **disabled** (`Disable-ScheduledTask -TaskName 'Fleet PC worker'`), so turning it
  on is one command and nothing has to be reinstalled.
- Run it for a test or a batch: `Enable-ScheduledTask` + `Start-ScheduledTask`, then stop and disable it again when the
  batch is done (runbook "PC worker on demand").
- The launcher, the task definition and their tests from ADR 0059 are unchanged; only when it runs changes.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Worker off by default, on for a test or batch | Start at every logon (ADR 0059) | Batches wait for the maintainer again (the failure 0059 fixed: 0 of 21 jobs ran on the PC on 2026-12-03); footage batches run slower on the other cleared backends | Batches keep waiting on the PC, or the PC gets a quiet window (overnight) worth scheduling |
| Disable the installed task | Uninstall it (`-Uninstall`) | Nothing much: an inactive task sits in Task Scheduler | Never needed for months |
| Turn on by hand | Run only when the PC is idle (Task Scheduler idle conditions) | Automatic use of idle time | Idle detection proves reliable with games and other GPU-heavy use |

Stopping the worker mid-job releases nothing: the lease expires and another worker takes the job again (jobs are
leased and idempotent), at the cost of the work already done on it.
