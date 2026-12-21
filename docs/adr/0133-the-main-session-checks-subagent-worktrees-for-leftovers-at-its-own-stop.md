# 0133. The main session checks subagent worktrees for leftover processes at its own stop

**Status:** Accepted (maintainer, 2026-12-20)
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
`.claude/worktrees` (from the hook's cwd, or the repo of the worktree the cwd is inside). With none on disk, it lists no
processes. Otherwise a process whose executable or command line is inside one of them is a leftover when it does
**not** descend from Claude Code (the nearest `claude`/`node` ancestor of the hook): a running subagent's tools and
background tasks are the harness's children, while a leaked `nohup … &` or a server whose shell exited is not. A
leftover blocks the main session's stop once, naming the processes and their `Stop-Process` ids. A second stop
passes with a warning. Without the harness among the hook's ancestors, nothing is judged (fail open). The
SubagentStop entry stays, at 0.6 s a stop, in case a later Claude Code acts on it.

## Consequences
- Leftovers are caught when the main session next ends a turn: minutes after the subagent, not at its stop. The main
  session stops them by id (they are its subagents' processes, so the "stop only what you started" rule allows it)
  and tells the user.
- Each main-session stop costs a directory listing, plus a process listing (~0.5 s) only while subagent worktrees
  exist.
- The user-level settings gain a `Stop` entry running the same script.

## Trade-offs
- Ancestry stands in for ownership. A leftover whose parent pid was reused by a process under Claude Code passes as
  owned (rare, and only a miss). A tool that deliberately detaches a long job and expects it to outlive the call is
  flagged; the block's text lets the session say why one must keep running.
- Only `agent-*` worktrees are checked, so a leak from the main session's own named worktrees is not. Those processes
  are the main session's own, and a check over every worktree would also flag the maintainer's own running servers.
- A process that has a worktree only as its working directory, with no path in its command line, is still not seen
  (the CIM limit 0132 records).

## Alternatives considered
- **A systemMessage from SubagentStop** shows the leak to the user, but not to the session that can stop it, and
  depends on the same unenforced event.
- **Killing the process tree when a subagent ends** (in the hook itself) would stop things without anyone deciding
  which ones are safe to stop, against the rule to stop only what was knowingly started.
- **Every process under `.claude/worktrees`**, without the ancestry test, blocks every turn while a builder's tests
  run.
