# 0148. An agent job can be report-only

**Status:** Proposed
**Date:** 2026-12-25
**Amends:** [0119](0119-a-job-is-done-only-when-it-delivered-and-a-preflight-checks-the-machine.md) (the outcome rule, for a job submitted as report-only)

## Context

ADR 0119 makes a job `done` only with a PR and a passed check. It names the gap itself: a brief that means to deliver
no PR reads as failed. On 2026-12-25 a measuring job on the laptop ran 4297.6 s, returned a full report and was marked
`failed: not_delivered` (reported by the session that submitted it).

## Decision

The submitter says up front that a job delivers a report and no PR. The agent cannot say it for itself.

- **Submit.** `fleet-agent submit ... --report-only`, or `"report_only": true` in a relay submit request (a strict
  boolean). The brief carries `report_only` only when set. The broker's job does not change.
- **Prompt.** A report-only job gets its own preamble: deliver a report, push nothing, open no PR, and `check.passed`
  means everything the brief asked for was done. It keeps the refusal rule (ADR 0141) and the decision policy, which
  says the work stays in the worktree. A normal job's preambles are byte-identical, so there is no new prompt version.
- **Outcome.** `done` needs a non-blank report, a passed check and a confirmed "no PR". Otherwise `failed`, the first
  of: `unexpected_pr` (a PR of the branch exists, in any state; the hand-back carries it), `pr_unknown` (`gh` could not
  say), `no_report`, `check_failed`. What may have been published comes first. The report comes back in every case.
  A failure that ends the job earlier (`setup`, `timeout`, `model_error`, `bad_output`, `bad_input`) keeps its reason.
- **Follow-ups** stay report-only. The worker reads this from its own record of the first job, not from the follow-up
  request. A record written before this change is a normal job.
- **The worker pushes nothing** for a report-only job: not at a decision stop (ADR 0129) and not at a time limit
  (ADR 0142). It makes no commit for it either. The seed check (ADR 0140) still runs.
- **Hand-back checks** run as for any job. A check that still fails after two resumes is `bad_output`.
- **Worktree.** A `done` report-only job has no PR to merge, so its worktree goes like a failed attempt's: 7 days
  after its newest attempt, at a worker start. The branch and its commits stay.

## Consequences

- A job `--after` a report-only job with `--base after` is blocked (`blocked_by_predecessor`), because the predecessor
  has no PR. A 40-hex `--base` only waits for it to be done (ADR 0130).
- "Push nothing" is an instruction to the agent. The worker does not check the remote, so a push without a PR, or a PR
  from another branch, is not seen.
- Uncommitted files in the worktree are lost when the worktree is removed. Anything to keep goes in the report.
- **An un-updated worker ignores the field.** It gives the normal preamble, so the agent is told to open a PR, the
  worker may push at a decision stop or a time limit, and a job with no PR reads `not_delivered` as today. So update
  the worker first, then the relay. An old relay refuses the key.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| The submitter marks a job report-only | The agent decides by itself that no PR was needed: a job that delivered nothing could excuse itself, the fault ADR 0119 fixed | A forgotten flag still reads `not_delivered`; a job cannot turn out to need no PR | Briefs often turn out to need no PR only once the work is under way |
| Add the mode | Leave it as is | More paths in the worker: a second preamble, outcome rule and follow-up note to keep in step | Report-only jobs are not used |
| Remove a done report-only worktree after 7 days | Keep it until a person removes it | Uncommitted files after 7 days | A report names a file that was gone when someone went to read it |

## Alternatives considered

- Skipping the hand-back checks for report-only jobs: a second special case, and a job that changed files and claims a
  passed check would go unchecked.
- A new prompt version: the normal prompt does not change, so it would only force every worker to update first.
