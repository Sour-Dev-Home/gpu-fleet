# 0138. The main session adopts a subagent worktree it runs work in

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0133](0133-the-main-session-checks-subagent-worktrees-for-leftovers-at-its-own-stop.md)

## Context
ADR 0133's Stop hook flags every process inside an `agent-*` worktree that no running subagent owns. A subagent
owns its worktree while the worktree's git lock names a live Claude Code.

On 2026-12-21 the main session ran the full `check.sh` for PR #280 inside that PR's finished subagent worktree
(`agent-ad982c65dfe10bbf5`). This is a normal step: a held PR gets its local check before merge. At every stop, the
hook blocked on the check's own processes (uv, python, pytest and its workers) and asked for them to be stopped.

The hook can't tell the main session's processes from a subagent's by ancestry:

- Subagents run inside the main session's Claude Code process.
- A subagent worktree's lock names the same pid as the main session (16272, measured: the parent chain from both Git
  Bash and PowerShell reaches that one `claude.exe`).

## Decision
1. **Adopting a worktree.** `python scripts/hooks/leftover_guard.py adopt <worktree>` finds the nearest `claude*`
   process above it and locks the worktree with the reason `claude main session (pid <that pid>)`. That is the form
   Claude Code writes for a running subagent.
   - The hook's existing rule then counts the worktree as owned while that Claude Code is alive.
   - Once that Claude Code exits, the stale lock no longer protects anything, so leftovers are flagged again.
2. **What adopt refuses.**
   - A worktree whose name isn't `agent-*`.
   - A command with no Claude Code above it.
   - A worktree locked by a different Claude Code that is still running, because its subagent may still be working.
   - A lock naming a dead pid is replaced. A lock that already names this session is left as it is.
3. **The block names the command.** When the hook blocks, it names `adopt` for each worktree that has leftovers, next
   to the `Stop-Process` ids. The session can then do the right thing for each case: stop what its subagents leaked,
   or adopt what it started itself.

## Consequences
- The main session can run checks, a dev server or a demo in a subagent's worktree without a block at every stop.
- `git worktree remove` refuses a locked worktree, so an adopted one needs `git worktree unlock` first. adopt says so
  when it succeeds. That refusal is also a small safety catch.
- An adopted worktree's processes aren't checked while the session lives. A real leak left there before adoption goes
  unflagged until the session ends. Adoption is a deliberate, named step, so this is the session's call.
- The hook's detection logic is unchanged; only its message and a new command are added.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| An explicit adopt step | The hook guesses ownership from the parent chain | One command per worktree taken over | Claude Code tells hooks which agent started a process |
| Reuse git's worktree lock | A marker file in the worktree | A locked worktree needs unlocking before removal | The lock blocks a cleanup that should run unattended |
| Ownership ends when the Claude Code exits | An adoption that lasts until undone | Nothing carries over to the next session | A long-running server must outlive its session |

## Alternatives considered
- **Run the check from a fresh worktree of the PR branch.** This works, but it costs a second checkout and a second
  venv sync for each check. It also only moves the problem: the next demo or server in a subagent worktree hits the
  same block.
- **Skip processes whose parent chain reaches this session's Claude Code.** Subagents share that process, so this
  would hide every subagent leak as well. That is the case 0133 exists to catch.
