# 0133. The main session checks subagent worktrees for leftover processes at its own stop

**Status:** Accepted (maintainer, 2026-12-20, the lock mechanism)
**Date:** 2026-12-20
**Amends:** [0132](0132-a-subagent-may-not-leave-processes-running-from-its-worktree.md)

## Context
ADR 0132's SubagentStop hook was installed and probed on 2026-12-20 with throwaway subagents, each isolated in its
own worktree:

- A Bash `run_in_background` task is not a leak: the harness keeps the subagent alive until the task ends, so
  SubagentStop does not fire while it runs (a 90 s `sleep` probe stopped after 96 s).
- A PowerShell `Start-Process` child died when its tool call ended: the harness cleans up that tool's process tree.
- A Bash `nohup … &` child survived its tool call. That is the real leak, the same shape as the orphaned
  `fleet-review demo` server ADR 0132 was written for.
- For that leak the hook ran in 0.6 s and printed a correct `{"decision": "block"}` naming both processes (logged
  through a wrapper). The subagent was never shown it and finished anyway: Claude Code does not act on a
  SubagentStop block when a subagent ends by handing back its report, which is how every background subagent here
  ends.

So 0132 detects correctly but protects nothing.

## Decision
The same hook also runs on the main session's **Stop**. It lists the `agent-*` folders under the repo's
`.claude/worktrees` (found from the hook's cwd: the repo, any folder below it, or inside one of its worktrees). With
none on disk, it lists no processes. A subagent is **running** while its worktree is locked by a live Claude Code:
Claude Code writes `claude agent agent-<id> (pid <its pid>)` into the worktree's git lock and drops it when the
subagent ends (measured 2026-12-20: a running builder's worktree locked by pid 16272, finished ones unlocked). A
process whose executable or command line is inside a worktree that no running subagent owns (unlocked, locked by a
dead pid, or no longer a git worktree at all) is a leftover. A leftover blocks the main session's stop once, naming
the processes and their `Stop-Process` ids. A second stop passes with a warning. Any error fails open. The
SubagentStop entry stays, at 0.6 s a stop, in case a later Claude Code acts on it.

## Consequences
- Leftovers are caught when the main session next ends a turn: minutes after the subagent, not at its stop. The main
  session stops the ones its own subagents started, by id, and tells the user. It reports the rest instead.
- A running subagent of any session (the lock names that session's Claude Code) is never flagged, so concurrent
  sessions in one repo do not block each other.
- Each main-session stop costs a directory listing, plus a process listing (~0.35 s for ~400 processes) while any
  `agent-*` folder exists, stale ones included, until they are removed.
- The user-level settings gain a `Stop` entry running the same script.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The worktree's git lock says whether its subagent runs | Process ancestry; tracking each subagent's process tree | Relies on Claude Code's lock format and on its dropping the lock at the end (pinned by a parser test, not by Claude Code); a change flags a running builder's tests or misses a leak | A block names a running builder's own processes |
| A lock pid is live only if its process is named `claude*` | Also accepting `node` | An npm or native Linux install would make every running subagent look unowned; installed only on this Windows machine | The hook is installed elsewhere |
| Caught at the main session's next stop | At the subagent's own stop (0132, not enforced on hand-back) | Leftovers live for minutes, until the session's turn ends | Claude Code acts on SubagentStop blocks on hand-back |
| Only `agent-*` worktrees | Every worktree | A leak from the main session's own named worktrees is not caught; checking them would flag the maintainer's own servers | Such a leak is found |
| Match by path in exe or command line | Read each process's working directory | A process with the worktree only as its cwd is missed (the CIM limit 0132 records); a deliberately detached long job is flagged, and the session says why it keeps running | A leftover slips through this way |

## Alternatives considered
- **A systemMessage from SubagentStop** shows the leak to the user, but not to the session that can stop it, and
  depends on the same unenforced event.
- **Killing the process tree when a subagent ends** (in the hook itself) would stop things without anyone deciding
  which ones are safe to stop, against the rule to stop only what was knowingly started.
- **Every process under `.claude/worktrees`**, without telling running subagents apart, blocks every turn while a
  builder's tests run.
- **Process ancestry** (a leftover is a process that no longer descends from this session's Claude Code) was built
  first and failed review with a live counter-example: Git Bash starts native programs from a short-lived process, so
  a running builder's `pytest` had a dead parent and was flagged, exactly like a leaked `nohup`. It also flagged other
  sessions' running subagents, which descend from a different Claude Code.
