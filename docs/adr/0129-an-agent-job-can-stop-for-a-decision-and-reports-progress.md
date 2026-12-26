# 0129. An agent job can stop for a decision, and reports its progress

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md), [0119](0119-a-job-is-done-only-when-it-delivered-and-a-preflight-checks-the-machine.md)
(the ways a job ends, and what the desktop sees while it runs)

**Amended by** [0148](0148-a-job-can-be-report-only.md) (2026-12-25): a report-only job's decision stop commits and pushes nothing.

## Context
An agent job runs headless in auto mode on the laptop. While it runs, the desktop sees only the broker state (queued,
leased, done). Afterwards it sees the hand-back: done (a PR and a passed check, ADR 0119), or failed with a reason
code. A question that needs the maintainer has no way out. The agent either decides alone, or it runs until the time
limit and fails. That matters most for research briefs, where the right next step can depend on what was found.
`fleet-agent follow-up` already resumes the same Claude session in the same worktree (0117).

## Decision
1. **A third ending, `needs_decision`.**
   - The agent's structured answer (`ANSWER_SCHEMA` in `worker/src/fleet_worker/agent/runner.py`) gains an
     optional `decision` field: `{"question", "options": [...], "recommendation", "context"}`.
   - When the field is present, the worker commits and pushes the work so far to the job's branch without opening a
     PR, and hands back `"outcome": "needs_decision"` with the decision.
   - The worker skips the "a PR and a passed check" rule and the resume-until-checks-pass loop for this ending. It's
     neither done nor failed.
   - The broker sees the job as done, as with a failed hand-back (0117), so nothing reruns it.
2. **The answer is a follow-up.** `fleet-agent follow-up <id> "<the decision>"` (or a relay follow-up, ADR 0128)
   resumes the session with its full context. The laptop holds nothing while waiting, and the worktree is kept as it
   is for a failed attempt.
3. **Who sees it.** The hand-back lands in the desktop inbox, as now.
   - The session that submitted the job reads it, asks the maintainer in its chat and sends a phone notification.
   - While the relay runs, it prints `<id>: needs a decision` in its window.
   - `fleet-agent list` shows the outcome.
4. **Briefs carry a decision policy.** The agent preamble gains one standard line: decide within the brief's stated
   bounds, and stop with `needs_decision` for anything outside them, or when two options differ in cost, data class,
   scope or a hard-to-undo step. A brief may widen or narrow the bounds.
5. **Progress while it runs.**
   - Every 5 minutes the worker copies `<id>.progress.json` to the desktop's inbox over the same SSH path as
     hand-backs. It holds:
     - elapsed time;
     - the attempt number;
     - the count of tool calls and the last tool's name;
     - the agent's current to-do item;
     - commits on the branch so far;
     - `git diff --stat` file names and counts.
   - It's read from the session's local transcript and the worktree. It never includes file contents, the brief, tool
     inputs or outputs, or model text other than the to-do title.
   - A failed copy is logged and skipped; it never affects the job.
   - `fleet-agent list` shows the latest progress, and a new `fleet-agent watch <id>` refreshes it in the terminal.

## Consequences
- A research job can ask instead of guessing, at the cost of a round trip through the maintainer.
- The "already has a PR" check fails closed (2026-12-20). `gh pr view` answers nothing both for "no PR" and for a gh
  error, so an empty answer is confirmed by the job's PR list, which tells them apart. When gh cannot say, the
  question still goes out and nothing is pushed, because a work-in-progress commit on a branch whose PR has
  auto-merge on could merge half-done work. Both lookups go by the attempt's recorded branch (2026-12-20), which a
  follow-up shares with the job it follows: `gh pr view <branch>` (not gh's guess of the current branch, which missed
  a merged PR on a branch with no upstream) and the PR list by that branch's id, so reruns (`agent/<id>-N`) and
  follow-ups are covered. Left: the list skips its exact-branch query when the search returns rows for other
  branches, so a brand-new PR can still be missed there while the index lags if `gh pr view` also misses it.
- Briefs and the preamble change, so the prompt version moves to `agent-v2`; the worker accepts both versions while
  old jobs drain.
- A `needs_decision` branch has no PR, so the worktree cleanup rule (0117: worktrees whose PR merged or closed, or
  failed attempts after 7 days) treats it like a failed attempt.
- The progress file is `derived`-adjacent metadata on the maintainer's machines only. Like the hand-back, it never
  reaches the broker.
- The agent may overuse the stop. Counting `needs_decision` endings per profile in the runbook shows whether the
  policy line needs tightening.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| End the job and resume by follow-up | Pause the agent and wait for an answer | A resume costs a new session start and some context re-reading | Resumes lose the context needed to continue |
| A structured `decision` field | Free text in the report | The agent must fill a schema | Never: the inbox and the relay need to recognise it |
| Progress from the transcript and git, metadata only | Streaming the agent's output | You see what it's doing, not what it's thinking | A job needs live debugging (then watch on the laptop) |
| Every 5 minutes over SSH | Live push | Up to 5 minutes of lag | The lag hides a stuck job too long |

## Alternatives considered
- **Let the agent use AskUserQuestion:** headless auto mode has no one to answer it, so the question would time out.
- **Hold the job open on the laptop until an answer:** it blocks the worker, the worktree and a usage slot for hours.
- **A broker-side "paused" state:** the broker must not hold `derived` text, and the question is derived.
