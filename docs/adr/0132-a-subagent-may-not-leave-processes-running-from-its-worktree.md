# 0132. A subagent may not leave processes running from its worktree

**Status:** Accepted (maintainer, 2026-12-20); amended by [0133](0133-the-main-session-checks-subagent-worktrees-for-leftovers-at-its-own-stop.md): Claude Code does not act on this block when a subagent hands back, so the main session's Stop runs the check
**Date:** 2026-12-20

## Context
On 2026-12-20 a `fleet-review demo` server was found still running 34 hours after a builder started it for a
screenshot, from a worktree that was then being cleaned up. Nothing noticed: the server held the worktree's files
open, and the folder could not be deleted until it was stopped. The project's rule is to leave no processes running,
and the agent-job worker already cleans up after each job (ADR 0124). Subagents in this session had no such check.

Measured with a logging hook the same day:
- A SubagentStop hook receives `cwd` and `agent_id`. For a subagent launched with worktree isolation, `cwd` is its
  own worktree, named `agent-<agent_id>`.
- A subagent without isolation gets the parent's folder as `cwd`, which may be a worktree where the parent itself
  runs things.
- `background_tasks` lists the whole session's tasks, not one agent's, so it cannot attribute a process.

## Decision
- A user-level SubagentStop hook, `scripts/hooks/leftover_guard.py`, lists the processes whose executable or command
  line is inside the subagent's own worktree, apart from the hook and its parent shells.
- It checks only when the worktree is named `agent-<agent_id>`, the one case where ownership is certain.
- When it finds any, it blocks the stop once, naming each process and its id with the `Stop-Process` command. The
  next stop gets through with a warning, so a process the agent cannot stop never traps it.
- It fails open. A missed leftover costs one idle process, and a broken guard would stall every subagent.

## Consequences
- Builders launched with isolation, the default in the delegation rules, cannot hand back with a server, watcher or
  background test still running from their worktree.
- Every subagent stop in an isolated worktree costs one process listing, about a second on Windows.
- A process started from the worktree but meant to outlive the agent has to be named in the hand-back. The second
  stop lets it through with a warning.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Only `agent-<agent_id>` worktrees | Every worktree under `.claude/worktrees` | Subagents working in a hand-made worktree, or without isolation, are not checked | A leftover comes from a non-isolated subagent |
| Match by path in the exe or command line | Track the process tree the agent spawned, or read each process's working directory | A process that only has the worktree as its working directory (`npm run dev` run there) is missed: Windows' process API (CIM) does not expose it. So are protected processes whose command line CIM hides | A leftover slips through this way |
| Block once, then warn | Block until clean | A stubborn process survives with a warning | Warnings are ignored |
| Fail open | Fail closed | A broken guard checks nothing, silently apart from stderr | The guard breaks unnoticed |

## Alternatives considered
- **A Stop hook for the main session:** the main session legitimately keeps background work running across turns
  (PR shipping, a relay the maintainer asked for), so it would block constantly.
- **Kill the leftovers automatically:** the hook cannot know whether a process is the agent's own or should keep
  running. Naming it and asking the agent keeps the one who started it responsible for stopping it.
