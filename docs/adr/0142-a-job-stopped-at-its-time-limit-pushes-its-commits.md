# 0142. A job stopped at its time limit pushes its commits

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0129](0129-an-agent-job-can-stop-for-a-decision-and-reports-progress.md)

## Context
A job that stops for a decision gets its work committed and pushed to its branch, without a PR (ADR 0129,
`worktree.save_and_push`). A job that reaches its time limit only fails as `timeout`, retryable. Nothing is
pushed, and its commits exist only in the worktree on that machine until a follow-up runs there.

On 2026-12-21, Metaphor job 13's follow-up hit its 120-minute limit with 9 local commits, of which only the 5 the
agent had pushed itself were on GitHub. The other 4 were safe only because the laptop and its worktree survived.
The resume then finished in 8 minutes.

## Decision
1. When the worker stops a job at its time limit, it pushes the job branch's **existing commits** to origin, with
   no PR. It doesn't commit uncommitted edits: a commit made for the agent mid-step could capture a half-finished
   change. Those edits stay in the worktree for the follow-up, as today.
2. The push runs after Claude's process tree is stopped. It's bounded by the existing git timeout and never raises.
   The hand-back records `pushed: true|false`; a failed push changes nothing else.
3. The job still fails as `timeout`, retryable. Only the push is new.

## Consequences
- A long job's finished work is on GitHub even if the machine is lost, and the maintainer can see it before any
  follow-up runs.
- A branch can carry commits that never get a PR, if no follow-up is sent. Those branches are visible, and cleanup
  stays manual, as with decision stops.
- The profile's pre-push hooks still run on the push.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Push existing commits only | Commit everything, as a decision stop does | Uncommitted edits stay on the machine | Jobs often time out with large uncommitted work |
| Push at the time limit | Leave the work local, as today | A branch may hold commits with no PR | Unused branches pile up |
| Keep the outcome `timeout` | A new outcome such as `timed_out_pushed` | The outcome alone doesn't say what was pushed (the `pushed` field does) | Something downstream needs to branch on it |

## Alternatives considered
- **Tell agents to push as they go** (the Metaphor brief line of 2026-12-21). That helps, but it depends on the
  agent remembering, the same weakness ADR 0140 removed for seed files.
- **A longer time limit.** It moves the edge without protecting the work at it.
