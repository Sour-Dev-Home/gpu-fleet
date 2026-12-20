# 0130. Agent workers take as many jobs as predicted memory and dependencies allow

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Builds on:** [0120](0120-agent-concurrency-follows-measured-memory.md), [0122](0122-heavy-steps-wait-for-free-memory.md)
**Amends:** [0117](0117-claude-agent-briefs-run-as-fleet-jobs.md) (one job per worker; how dependent jobs are queued)

## Context
ADR 0120 measured what heavy steps cost, and ADR 0122 used the numbers to gate single steps on the desktop
(`scripts/heavy`, costs in `observability/step-costs.json`). Nothing uses them to decide how many agent jobs a worker
takes. The laptop worker leases one job, runs it, then leases the next, whatever its free memory.

Measured on the laptop:
- `mod-check-full`: a 4.1 GB drop in free memory (cost 5.0 GB with the 20% margin).
- Job 3: a 2.9 GB drop.
- Job 5: free memory never fell below 15.8 GB, and was about 19.3 GB after the job.
- The Claude process tree of an agent: about 0.25 GB at its peak.

So the laptop idles memory that a second or third job could use.

Dependent jobs are queued by hand. Job 6 needed job 5's work, so the submitting session waited for job 5's PR to merge,
then submitted job 6 with the new main as its base. `serial_group` (0117) only stops two jobs running at once. It does
not order them, and it does not wait for a merge.

## Decision
1. **A worker admits jobs by predicted memory, like the gate admits steps.**
   - Before each lease, the worker checks `free memory - reserve - the unreached peaks of its running jobs >= the
     next job's predicted peak`. If the check fails, it doesn't lease, and checks again on the next poll.
   - A job's predicted peak is its profile's `peak_step` cost from `step-costs.json`, plus the agent tree (0.25 GB,
     measured). The metaphor profile's peak step is `mod-check-full`.
   - Costs are per machine: `step-costs.json` gains a `machines` map, and the laptop uses its own numbers where they
     were measured on the laptop. Until a step is measured on a machine, that machine uses the highest known number.
   - **Unreached peak:** a running job has not reached its peak until its hand-back checks have run, so its full cost
     is held back until then. After that, free memory already shows it. This is the gate's warm-up rule, stretched to a
     whole job.
   - The reserve is 4 GB, as on the desktop (`FLEET_GATE_RESERVE_GB`).
   - **A hard ceiling:** `--max-agent-jobs`, default 3. Memory isn't the only limit: every job spends the one Claude
     subscription, and the desktop must take each hand-back.
2. **The gate stays as a second check.** Each job's heavy steps still go through `scripts/heavy` on the laptop. A
   wrong prediction then makes a step wait, not run the laptop out of memory. The laptop profile wraps its hand-back
   checks in the gate, and the guard hook is installed in the laptop's Claude config.
3. **One worker process runs several jobs.** Each job runs on its own thread with its own lease and heartbeat, which
   the loop already keeps per job (0014). The after-job clean-up already skips while another job runs (0124).
4. **Dependencies are part of the job.**
   - A new optional field, `after`: a list of up to 10 job ids. The broker doesn't lease a job until every job in
     `after` is `done`. A cycle, or an id that doesn't exist, is refused when the job is posted.
   - `base` may be `"after"` instead of a commit. Then, when the job is leased, the worker checks that each
     predecessor's branch (`agent/<id>`) has a merged PR. Once they have, it takes the profile's current
     `origin/main` as the base. If any PR is still open, the worker hands the lease back and the job is re-queued, so
     it starts only on a base that holds its predecessors' work.
   - A predecessor that ended `failed`, `needs_decision` or without a merged PR blocks its dependents.
     `fleet-agent list` shows them as `blocked by <id>`. The maintainer or the session cancels or re-submits them.
   - `serial_group` stays as it is: mutual exclusion without ordering.
5. **Sessions queue the whole graph at once.** A session can post a chain (5, then 6 `after` 5) in one go through the
   relay. The relay's `--max-jobs` still counts every post.

## Consequences
- The laptop runs two or three jobs at a time when memory allows. The measured numbers say two most of the time.
- Sessions stop holding dependent jobs back by hand. A chain is queued once and runs in order.
- `step-costs.json` becomes per machine. Each new heavy step, and each new machine, needs one measurement.
- Usage of the one Claude subscription grows with concurrency. The ceiling (3) bounds it, and the usage-limit wait
  (0117) still applies per job.
- A blocked chain needs a human. Nothing is cancelled automatically, so nothing is lost silently.
- The release-and-requeue for an unmerged predecessor is bounded by the broker's lease rules. A predecessor whose PR
  never merges keeps its dependents queued, and `list` shows why.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Predict by measured step cost | Admit by free memory alone | A new step needs measuring first | Predictions are often far off |
| Hold a job's full cost until its checks run | Release it after a fixed warm-up | Some memory sits idle early in a job | Jobs spend most of their time before the checks |
| Threads in one worker | One worker process per slot | One crash can take down all of the worker's jobs | A crash in one job ever hits the others |
| `after` checked by the broker, merge checked by the worker | A broker that knows about PRs | A lease can be taken and handed back while a PR waits for CI | The hand-backs become frequent |
| A fixed ceiling of 3 | Memory only | A large machine can't use all its memory | Usage limits are measured per job |

## Implementation notes (2026-12-20)
- **An exception to Q161** (approved by the maintainer, 2026-12-20). A worker token cleared for `derived` or `footage`, holding the lease of a job that has an
  `after` list, may end that job at once, not retryable, by reporting the fail reason `blocked_by_predecessor`
  (Q161 otherwise lets only a footage token's `bad_input` end a job). The clearance check comes first: a token cleared
  for `open` only gets 422 whatever the lease, even a stale one. Past it, a job without `after` gets 422, and a stale
  lease gets the usual 409. The worker logs a 422 as an ERROR and lets the lease run out; it does not stop. The reason is narrow because the dependent job
  is dead for good once a predecessor will never merge, and retrying would only loop. An admin `requeue` undoes it.
- **Giving a lease back.** `POST /release` returns a lease to the queue without counting the attempt. The job is not
  offered again for 60 s (`not_before`), so a job waiting for a merge does not hold the head of the queue.
- **Unmeasured means one at a time.** If any profile has no `peak_step`, names a step the costs lack, or the costs
  file is missing, the worker runs one agent job at a time and warns once: the prediction would otherwise be the
  agent's 250 MB alone and admit the whole ceiling. `--max-agent-jobs` is at most 8.
- **A duplicate lease is given back, never run twice.** When the pool leases a job it already runs (the first lease
  was lost, say after the laptop slept), it releases the new lease. The older thread's next heartbeat gets
  `LeaseLost` and its work is discarded, by design.
- **Predecessors are looked up by branch.** Each predecessor's PRs are searched by their branch name
  (`agent/<id>`, `agent/<id>-N`), so an old predecessor is found however many PRs came after. "No PR" blocks only
  when the search and an exact `--head` query (the search index can lag a new PR) both worked and found nothing; a
  `gh` error on either gives the lease back.

## Alternatives considered
- **Ask the laptop before each submit:** it puts capacity knowledge in every session. A pull queue already gives
  back-pressure, because the worker takes only what fits.
- **Let the submitting session poll and submit the next job:** that's today's process. It holds a session open and
  depends on the session remembering.
- **Merge-queue tooling (GitHub merge queue):** it orders merges, not job starts, and the mod repo doesn't use it.
