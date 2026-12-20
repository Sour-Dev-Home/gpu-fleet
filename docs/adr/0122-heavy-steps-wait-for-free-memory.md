# 0122. Heavy steps wait for free memory, and a C# build is capped at 4 nodes

**Status:** Accepted (maintainer, 2026-12-19)
**Date:** 2026-12-19
**Builds on:** [0120](0120-agent-concurrency-follows-measured-memory.md) (phase 2, the gate)

## Context
ADR 0120 measured what a heavy step costs the PC, as the drop in free physical memory from its start to its lowest
point (`scripts/measure-step.ps1`, 2 s samples):

| Step | Machine | Cost | Time |
|---|---|---|---|
| `scripts/check.sh` full | desktop | 2.5 GB | 26 min 28 s |
| C# build + tests, clean, default nodes | laptop | 3.8 GB | 1 min 40 s |
| C# build + tests, clean, 4 nodes, no shared compiler | laptop | 3.2 GB | 4 min 11 s |
| C# build + tests, clean, 4 nodes, shared compiler on | desktop | 3.0 GB | 2 min 09 s |
| C# build + tests, incremental, 4 nodes, no shared compiler | desktop | 2.4 GB | 1 min 02 s |
| C# build, default nodes (16 on the desktop) | desktop | ran the PC out of memory | killed |

The desktop has 31 GB, of which about 7-9 GB is free with a normal desktop open. Keeping 4 GB free for the desktop
itself leaves room for one clean build, or two checks. Nothing stops a third agent from starting one today; that is
how the uncapped build ran the PC out of memory.

Turning off the shared compiler (`-p:UseSharedCompilation=false`) more than doubled the build time for about 0.2-0.6 GB.
Capping the nodes (`-m:4`) is what keeps a build from spawning one 130 MB node per core.

## Decision
1. **A gate command**, `scripts/heavy` (Bash) and `scripts/heavy.ps1` (PowerShell), runs one heavy step:
   `scripts/heavy dotnet-build -- dotnet build Metaphor.slnx`. It admits the step when
   `free memory - reserve - warming steps' costs >= this step's cost`; otherwise it waits and says why, once a minute.
   - **Free memory** is read locally (`Win32_OperatingSystem.FreePhysicalMemory`), never from Grafana (a minute late,
     needs a read token).
   - **Reserve:** 4 GB, an environment override (`FLEET_GATE_RESERVE_GB`).
   - **Costs** live in one file, `observability/step-costs.json`: each step's measured cost plus 20%, and the CSV it came
     from. An unknown step name is refused, so a new heavy step is measured before it is gated.
   - **Warm-up:** an admitted step's memory climbs over its first minutes, so its full cost is still subtracted for 3
     minutes after admission; after that, free memory already shows it. This is CloudWatch's instance warm-up.
   - **Who is running** is a small ledger (`%LOCALAPPDATA%\fleet\gate\admitted.json`, written under a file lock):
     process id, step, cost, admitted at. Entries whose process has exited are dropped on every read.
2. **No admission after 20 minutes** exits with code 75 (temporary failure) and prints the command to send the step to
   the laptop as an agent job (ADR 0117). The overflow is suggested, not automatic: an agent job needs a brief and
   its own branch, which the caller has and the gate does not.
3. **A C# build is capped by default.** For `dotnet build`/`test`/`restore`, the gate adds `-m:4 -nodeReuse:false` when
   the command names no `-m`; the shared compiler stays on, and `dotnet build-server shutdown` runs after the step so
   nothing stays resident.
4. **A guard, so a missed wrapper is caught:** a user-level Claude Code `PreToolUse` hook on Bash and PowerShell denies
   `dotnet build|test`, `scripts/check.sh` and `ghidra` commands that do not go through the gate, and says how to wrap
   them. It applies to every project on the desktop (the Metaphor sessions run the builds).
5. **The laptop uses the same gate** for an agent job's hand-back checks (its profile wraps them in the gate), with its own costs
   once measured; until then it uses the desktop's.

## Consequences
- A third heavy step waits instead of running the PC out of memory; the wait is visible ("waiting: 5.1 GB free,
  4 GB reserve, needs 3.6 GB").
- A C# build gets a bit slower than uncapped on a quiet machine (the cap was 2 min 09 s against 1 min 40 s, measured on
  different machines) and much safer on a busy one.
- Every new heavy step needs a measurement before it can run gated.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Admit by free memory minus reserve minus warming costs | A fixed count of heavy steps | A step can still be refused on a day the desktop has more open; a count would let it run | A gated step is held back while the PC clearly has room |
| Local counter read | Grafana query | No history in the decision; the dashboard still shows it | Never for the decision; Grafana stays for the trend |
| Full cost subtracted for a 3-minute warm-up, then trust free memory | Reserve the full cost for the whole run | A step whose peak comes late (tests after a build) can push into the reserve | A run's lowest free memory falls below 2 GB |
| Suggest laptop overflow, exit 75 | Submit the agent job automatically | The caller does one more step | The gate refuses steps more than once a day |
| Hook that denies unwrapped heavy commands | Rely on agents remembering | One more hook to maintain; a false match blocks a harmless command | The hook blocks a command that is not heavy |
| `-m:4`, shared compiler on | Uncapped; `-m:4` with the shared compiler off | Some build speed on an idle PC | A machine has much more RAM per core |

## Alternatives considered
- **A Windows Job Object memory limit per step:** a hard cap kills the step at the limit instead of waiting before it
  starts, and the measured costs vary by up to 20%.
- **Gate inside the fleet worker only:** the desktop's heavy steps run from Claude Code sessions, not the worker.

## Implementation notes (2026-12-19)
- The step is named `dotnet`, not `dotnet-build`: it covers `dotnet build|test|restore`.
- Free memory is AvailPhys from `GlobalMemoryStatusEx`, the same counter as measure-step's Available MBytes. It is not
  `FreePhysicalMemory`, which leaves out standby memory and would under-report what a step can use.
- Ghidra is not gated yet: it has not been measured (a follow-up).
- The build-server shutdown runs only when no other gated `dotnet` step is in the ledger, under the ledger lock and
  capped at 30 s. It can also stop an ungated build's shared compiler, which restarts on its next build.
- `mod-check-full` added from a laptop measurement (4,130 MB in 919 s, mod commit 45ae27d8; cost 5000). It shares
  `check.sh`'s command text with `check-full`, so the guard picks the step by `repo_marker` in the repo found from the
  hook's `cwd`, and suggests the dearer step when it cannot tell.
- A bare `bash`/`sh` is Git Bash too (System32's bash is WSL).
