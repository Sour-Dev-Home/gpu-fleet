# 0038. Batches and a read-only progress view

**Status:** Accepted (maintainer, 2026-12-01; decisions Q141-Q148)
**Date:** 2026-11-30
**Builds on:** [0012](0012-context-hash-in-result-key.md) (add-only schema), [0015](0015-data-class-clearance-capabilities.md)
(clearance), [0026](0026-telemetry-signals.md) (queue gauges), [0029](0029-named-worker-tokens.md) (named tokens and roles,
the `scaler` role of Q116).

## Context
A large run (thousands of descriptions) is many jobs, and the only views of it are fleet-wide: Grafana gauges by state and
the broker logs. "How far along is run X, who is doing it, what is stuck?" cannot be answered. The job id prefix
(`demo-<run>-<i>`) is a naming habit, not data the broker can group by.

## Decision
- **A `batch` label on a job**: nullable `TEXT`, matching `^[a-z0-9][a-z0-9-]{0,62}$`, set by `POST /jobs`
  (422 otherwise) and by `fleet-enqueue --batch NAME`. `--run` keeps only prefixing job ids. Existing rows keep NULL
  (Q141, Q147).
- **Who did the work, recorded by the broker**: `leased_by` (set on every lease, so it is the latest holder) and
  `done_by` (set by the first accepted completion), both the registry token's *name* taken from the authenticated request,
  never from anything the worker sends (Q144). Add-only columns (ADR 0012) and a partial index on `(batch, state)`.
- **A `viewer` registry role** (like `scaler`, Q116; Q143, Q148): may call `GET /batches` and `GET /batches/{batch}` and nothing
  else; worker, scaler and admin tokens cannot call them (a leaked worker token should not gain a view of the fleet). Its
  own token bucket (1/s, burst 10), apart from workers' and the scaler's.
- **Clearance applies to counts**: the viewer counts only jobs whose data class (NULL: footage) is in its
  clearance; a batch with no visible job is a 404 and absent from the list, so a viewer cannot learn that hidden
  footage exists.
- **No `/fail` yet** (Q145): a dead job is shown as "N attempts, last held by X, lease expired". A worker-reported failure
  route and a `last_error` column are deferred to phase 9b (done in [0039](0039-pass-1-footage-jobs.md)).
- **What the view returns** (Q142; "went quiet" derived from expired leases, no heartbeat table, Q146): `GET /batches` lists up to 50 batches, most recent activity first, with counts by state.
  `GET /batches/{batch}` returns counts by state, data class and model; done in the last 15 minutes, and ETA =
  (queued + leased) / (done per second over those 15 minutes), null when the rate is 0; per worker the jobs done and the
  last activity; stuck signals (jobs with 2 or more attempts, up to 20 dead jobs, workers whose lease on a job of the batch
  ran out). Only counts, names (job ids, token names, models, data classes) and times: never inputs, result keys, URLs,
  hashes or tokens.
- **Time**: the broker's wall clock like everything else. A lease's time is `lease_expires_at - lease TTL` (the
  broker keeps no lease start; heartbeats move the expiry, so it is the last lease or heartbeat). Lazy expiry (ADR 0006)
  keeps an expired lease in `leased` until the next claim, so "expired" is derived at read time. A lease that ran out
  at max attempts would stay `leased` until a claim dead-letters it, and with KEDA at zero no claim runs, so
  `--watch` would never end: the view counts such a job as `dead` at read time (in both endpoints' state totals),
  lists it under `stuck.dead`, and keeps it out of `expired_leases` and the ETA's remaining. It writes nothing; the
  row itself changes at the next claim.
- **Bounds**: `GET /batches` lists only batches with activity in the last 30 days (`BATCH_LIST_DAYS`); an older
  batch is still available by name from `GET /batches/{batch}`. The list is capped at 50. The query still reads the
  batched rows (the `(batch, state)` index serves the detail view, not the list); at this scale (thousands of rows) that
  is milliseconds, and a summary table is the fix if it ever is not.
- **Job ids carry no content.** The view lists dead job ids, so ids must not contain content (scene names, file
  names, titles). Build them from a hash or a counter (`fleet-enqueue --demo` style: `run-1-000042`, or a hash prefix).
  Viewer tokens are cleared by data class, but an id is not classified.
- **Terminal safety**: `fleet-progress` replaces control characters (C0, DEL, C1, so ESC) in every server-provided
  string with `?` before printing.
- **`fleet-progress BATCH [--watch]`**: reads `FLEET_BROKER_URL` and `FLEET_VIEWER_TOKEN` (name the registry token
  `viewer`: `new-worker-token.ps1` then stores it as `FLEET_WORKER_TOKEN_VIEWER`), prints a compact table;
  `--watch` refreshes every 10 s until done + dead + cancelled == total and exits 0. Without a batch it lists batches.

## Consequences
- Each read is a handful of aggregate queries over one batch, served by the `(batch, state)` index; the list query scans
  batched rows only. Fine at tens of thousands of jobs; a table of millions would want a summary table.
- Per-worker "last activity" is only as fine as the data: a worker that holds a job and heartbeats shows as active; one that
  is idle shows its last lease or completion. There is no heartbeat table, so a worker that died holding nothing is invisible.
- `leased_by` is overwritten on a re-lease: the history of earlier holders is not kept (the `attempts` count is).
- An expired lease at the attempt limit is stored as `leased` until the next claim dead-letters it, but the view reads
  it as `dead` (see Time), so the totals, `stuck.dead` and `--watch` do not wait on a claim. `stats()` and the metrics
  still count it as expired until then.
- Old rows have no batch, so they never appear. There is no backfill.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A `batch` label with aggregate queries on the `(batch, state)` index | Parsing the job id prefix; Grafana only (a per-batch label is unbounded cardinality) | Fine at tens of thousands of jobs; a table of millions would want a summary table; old rows have no batch and there is no backfill | Millions of jobs |
| No heartbeat table | A heartbeat table for per-worker liveness (a write per heartbeat) | A worker that died holding nothing is invisible; `leased_by` is overwritten on a re-lease | Idle-worker visibility is wanted |
| A `viewer` role for the read-only view | Worker or admin tokens reading it | One more role to issue | [NEEDS VERIFICATION] |

## Alternatives considered
- **Parse the job id prefix.** Rejected: a naming habit rather than data; ids can be anything the admin picks, and the
  grouping would live in a client.
- **Grafana only.** Rejected for this question: the gauges are fleet-wide by design (low-cardinality labels, ADR 0026), and
  a per-batch label would be unbounded cardinality. Grafana stays the place for alerts and trends.
- **A heartbeat table for per-worker liveness.** Rejected for now: a write per heartbeat for a number the lease expiry
  already gives for the jobs that matter. Revisit if idle-worker visibility is wanted.
- **Letting worker or admin tokens read the view.** Rejected: a role per capability keeps a leaked token's reach small
  (the `scaler` reasoning).
