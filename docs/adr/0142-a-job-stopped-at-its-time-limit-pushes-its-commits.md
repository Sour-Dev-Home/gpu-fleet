# 0142. A job stopped at its time limit pushes its commits

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0129](0129-an-agent-job-can-stop-for-a-decision-and-reports-progress.md)

**Amended by** [0148](0148-a-job-can-be-report-only.md) (2026-12-25): a report-only job's commits are not pushed at the time limit.

## Context
A job that stops for a decision gets its work committed and pushed to its branch, without a PR (ADR 0129,
`worktree.save_and_push`). A job that reaches its time limit ends as a failed hand-back with reason `timeout`
(ADR 0117: after the agent ran, a failure completes the job so a follow-up can resume the session; it isn't rerun.
Only a timeout before Claude starts is a retryable `/fail`). Nothing is pushed, and its commits exist only in the
worktree on that machine until a follow-up runs there.

On 2026-12-21, Metaphor job 13's follow-up hit its 120-minute limit with 9 local commits, of which only the 5 the
agent had pushed itself were on GitHub. The other 4 were safe only because the laptop and its worktree survived.
The resume then finished in 8 minutes.

## Decision
1. When the worker stops a job at its time limit, it pushes the job branch's **existing commits** to origin, with
   no PR. It doesn't commit uncommitted edits: a commit made for the agent mid-step could capture a half-finished
   change. Those edits stay in the worktree for the follow-up, as today.
2. The push runs after Claude's process tree is stopped. It's bounded by the git timeout, which now kills git's whole
   process tree (a hook's child included) and bounds the wait for its pipes, and never raises. Git runs without the
   worker's `FLEET_*` variables and with `GIT_TERMINAL_PROMPT=0`. The hand-back records `pushed: true|false`; a
   failed push changes nothing else.
3. The job still ends as a failed hand-back with reason `timeout`. It isn't rerun; a follow-up resumes it. Only the
   push is new.
4. The seed check of ADR 0140 runs first, on HEAD and on the branch's tip. A seed ends the job as `bad_input`; a
   check that can't run ends it with the check's own reason (ADR 0140). Neither is pushed.
5. If the branch has a PR (in any state: the lookup doesn't filter), or gh can't tell, nothing is pushed and the hand-back says `pushed: false`: the
   decision stop refuses the same case (ADR 0129, Consequences), because a PR with auto-merge on could merge
   half-done commits. The commits stay in the worktree for the follow-up. The check is the same code as the decision
   stop's.
6. One commit: the worker resolves `refs/heads/<branch>` to a full SHA once, scans `base..<sha>` and pushes
   `<sha>:refs/heads/<branch>`. A commit made after that (by a process that survived) is in neither. A branch ref that
   can't be resolved is not pushed. The decision stop's own push uses the same rule on the HEAD it committed.

## Consequences
- A long job's finished work is on GitHub even if the machine is lost, and the maintainer can see it before any
  follow-up runs.
- A branch can carry commits that never get a PR, if no follow-up is sent. Those branches are visible, and cleanup
  stays manual, as with decision stops.
- The profile's pre-push hooks still run on the push, without the worker's token in their environment.
- A job that times out with a PR on its branch leaves its commits local, as before this ADR. The follow-up resumes them.
- A limit reached inside the last run of the hand-back checks is a `timeout` too, not `bad_output`.
- Every git call made through `worktree.py` is now bounded the same way, not only this push. The progress reader's
  own git call keeps its separate 60-second timeout.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Push existing commits only | Commit everything, as a decision stop does | Uncommitted edits stay on the machine | Jobs often time out with large uncommitted work |
| Push at the time limit | Leave the work local, as today | A branch may hold commits with no PR | Unused branches pile up |
| No push when the branch has a PR or gh can't tell | Push anyway | The commits of a PR'd job stay local until the follow-up, and a gh outage hides them | A timed-out job with a PR is often lost with its worktree |
| Keep the outcome `timeout` | A new outcome such as `timed_out_pushed` | The outcome alone doesn't say what was pushed (the `pushed` field does) | Something downstream needs to branch on it |

## Alternatives considered
- **Tell agents to push as they go** (the Metaphor brief line of 2026-12-21). That helps, but it depends on the
  agent remembering, the same weakness ADR 0140 removed for seed files.
- **A longer time limit.** It moves the edge without protecting the work at it.
