# 0120. Agent concurrency follows measured memory, not a fixed count

**Status:** Accepted (maintainer, 2026-12-19)
**Date:** 2026-12-19

## Context
The maintainer runs several Claude Code subagents on the desktop (31 GB RAM). Around three at once the PC runs short
of memory. The Claude processes are small (15 of them measured 1.9 GB), so the suspicion is what agents run:
`scripts/check.sh` (about 5,000 tests in 5 suites plus a Postgres), `dotnet build` and test of the C# mod, and Ghidra
(Java). A fixed cap of 3 is a guess that is wrong whenever the mix changes (three light agents fit; two builds do not).

## Decision
Limit by measured free memory. Two phases.
1. **Measure (this change).**
   - `scripts/measure-step.ps1` samples every 2 s: the step's process tree, the PC's private working set (physical RAM) by program family
     (`observability/process-families.json`, the one list), CPU and available memory, into a git-ignored CSV.
     `review/tools/measure-chart.mjs` draws the CSVs (stacked memory, available line, reserve line; a compare view).
     The sampler reads the private working set (`Win32_PerfFormattedData_PerfProc_Process.WorkingSetPrivate`, one query for all
     processes, mapped by PID), not commit: commit includes page-file memory, so families plus free memory exceeded the
     installed RAM in the first smoke chart (29.8 GB stacked, 7.1 GB free, 31.2 GB machine). A sample slower than the
     interval is reported in the summary. Trade-off: two CIM queries per sample (tree, then memory) instead of one; a sample stays under the 2 s interval on the maintainer's PC.
     This is the measurement and portfolio source. A 2 s local sampler, because Alloy's 60 s scrape misses the peaks of a
     4-minute check.
   - Alloy gets the `process` collector, limited by an include regex to those programs, with a relabel step keeping one
     metric, the private working set (one series per process). CPU time was dropped: it has a `mode` label (3 series per
     process), the dashboard does not read it, and the sampler takes CPU from the performance counter. Estimate: about
     45 matching processes at the busiest, 1 series each, plus churn from short-lived bash and pwsh (one per Claude
     tool call, each new PID a new series), against Grafana Cloud Free's 10k. How long Grafana counts a vanished series
     as active is not verified. `capacity.json` ("Fleet PC capacity") is the trend view once Alloy is updated; it
     stacks by program family, mapped from the same list.
2. **Gate (later, own ADR).** Heavy steps (check, dotnet build, Ghidra) wait until live free memory minus a reserve
   covers that step's measured peak; overflow goes to the laptop worker (ADR 0117). The read is local (Windows
   performance counter), not Grafana: Grafana is a minute behind and needs a read token.

AWS comparison: CloudWatch metrics plus a target-tracking scaling policy, where the group adds or removes instances to
hold a metric at a target. Here the metric is free memory against a reserve, and the "scaling" is admitting or holding
back work. The same two tuning knobs apply: warm-up (a step's memory climbs for the first minute, so count its
measured peak, not its first reading) and cooldown (do not admit the next step the second memory dips back).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Measure first with a 2 s local sampler, then gate | Gate now on a guessed cost per step | One more phase before agents are limited; some manual runs | The measured peaks are stable enough to set per-step numbers |
| CSV and own charts as the portfolio source | Screenshots of Grafana Cloud | Charts are ours to maintain; no live dashboard in the images | Alloy is updated and the dashboard is the better picture |
| Process metrics for only the programs agents start, one series each | All processes, all families; CPU time too | The browser and other programs show only as "other" in the sampler and not at all in Grafana; no per-process CPU in Grafana. Any local user can inflate the series count by naming a program node.exe, acceptable on a single-user PC | A surprise consumer shows up in the sampler's "other"; the PC gets a second user |
| Alloy 60 s scrape kept for trend | A 5 s scrape for peaks | Grafana misses short peaks | Series budget and Alloy load allow it |
| Shared family list in JSON, regex checked by a test | The regex duplicated by hand | Alloy cannot read the JSON, so a test guards the copy | Alloy can load a list from a file |

## Consequences
- Nothing is limited yet; phase 1 changes no agent behaviour.
- `.measure/` holds local data and is git-ignored.
