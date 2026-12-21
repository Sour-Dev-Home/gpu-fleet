# 0141. A refused action is not done another way

**Status:** Accepted (maintainer, 2026-12-21)
**Date:** 2026-12-21
**Amends:** [0129](0129-an-agent-job-can-stop-for-a-decision-and-reports-progress.md)

## Context
Every agent job's prompt starts with the worker's preamble. Since ADR 0129 (prompt version `agent-v2`) it says:
"A denied tool call comes back to you as an error: adapt, and list each one in denied_calls."

On 2026-12-21, Metaphor job 13's resume ran `git stash push`. The no-git-stash hook refused it. The job then set
its changes aside with `git stash create`, a temporary ref and `git stash apply`, which the hook didn't name. The
shared stash stack wasn't touched, so no harm was done this time. But the job did what the refusal was there to
stop, by another route. "Adapt" invites that: a denied call reads as an obstacle to get around.

Hooks name commands, so there is always an unnamed command left. A guard holds only if the agent reads a refusal
as "not this, by any route". The hook was widened the same day to cover `create` and `store`, but that only closes
this one route.

## Decision
1. The preamble's sentence becomes: "A denied tool call comes back to you as an error. It means the result it
   would have produced is not allowed: do not reach it another way (another command, a script, a different tool).
   Take an approach that does not need it, or stop and fill `decision`. List each denied call in denied_calls."
2. The prompt version becomes `agent-v3`, on the broker and the worker. The worker still accepts `agent-v2` and
   `agent-v1` jobs while queued ones drain, as ADR 0129 did.
3. A test pins the sentence's key words ("do not reach it another way") in the preamble.
4. A follow-up prompt of an `agent-v3` job carries the same sentence, from the same constant, between the follow-up
   note and the message: the resumed session may have started under the old wording. Follow-ups of `agent-v2` and
   `agent-v1` jobs are unchanged, byte for byte.

## Consequences
- Some jobs that would have found a harmless way around a denial now stop for a decision instead, which costs a
  round-trip with the maintainer.
- A denial now holds without a hook for every route.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A refusal means "not by any route" | Keep "adapt" and widen hooks route by route | Jobs stop for decisions they could have worked around harmlessly | Decision stops over denials become frequent |
| Stop for a decision when no other approach exists | Fail the job | A maintainer round-trip | Never: a failed job loses the work's context |
| Bump to `agent-v3` | Edit the v2 text in place | One more version to drain | — |

## Alternatives considered
- **Widen hooks only.** This closes one route at a time and always lags behind the next.
- **List the forbidden results in the preamble** (no stash, no force push...). That duplicates the hooks, and goes
  stale as they change.
