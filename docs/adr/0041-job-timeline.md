# 0041. The broker records when a lease starts, and serves a per-batch timeline

**Status:** Accepted (maintainer, 2026-12-01; decision Q165)
**Date:** 2026-12-01
**Builds on:** [0018](0018-observability-opentelemetry.md) (enqueue time and the turnaround SLO),
[0038](0038-batches-and-progress-view.md)
(batches, `leased_by`/`done_by`, the viewer token).

## Context
The broker measures turnaround, enqueue to done, labelled by the token that finished the job. That mixes two things:
time waiting in the queue and time a worker spent on the job. The question the trial has to answer ("how many seconds
per shot does the RX 9070 take, and a Colab T4?") needs the second one alone. Nothing stores it: a lease's start can
only be guessed as `lease_expires_at - ttl`, and every heartbeat moves the expiry forward, so that is the last
heartbeat, not the start.

Worker-side telemetry cannot fill the gap: `pip install fleet-worker` without the telemetry extra sends nothing
(Q35), which is how the Colab notebook installs it. The broker sees every worker, so the measurement belongs there.

A per-batch picture of which worker ran which shot, and when, is also the clearest way to show the fleet working.
Grafana Cloud Free keeps data for about 14 days, so the rows have to be readable from the broker, not only from metrics.

## Decision
- **`leased_at`**, a nullable column (expand-only, ADR 0012): the broker's clock when the latest lease was granted.
  Heartbeats do not move it; a re-lease overwrites it.
- **`fleet.job.service_time`**, a histogram of latest lease to first accepted completion, with turnaround's labels
  (model, prompt version, data class, token), recorded once per job at its first accepted completion. A completion
  needs the current lease token, so the completing worker is always the latest lessee; the broker still records the
  sample only when the completing name equals `leased_by` and `leased_at` is set, so a lease granted before this
  change, or any future mismatch, never records another lease's duration.
- **`GET /batches/{batch}/timeline`**, viewer token: one row per job the viewer is cleared for, in scene and shot
  order, with state, attempts, model, prompt version, data class, the enqueue, lease and done times with the token
  names, and the lease expiry (while leased, an expiry in the past is a stalled lease waiting to be re-offered). Names and times only, like `/batches/{batch}`: no input, URL, hash, result key or error text. At most
  2000 rows, with a `truncated` flag; the same 404 for a missing batch and one the viewer is not cleared for.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Measure service time in the broker (`leased_at`, a histogram, a timeline endpoint) | Worker-side telemetry (the Colab install sends none, Q35); inferring the start from `lease_expires_at - ttl` (it is the last heartbeat) | Only the latest lease is kept: an earlier attempt shows only as `attempts > 1`; needs a broker deploy before the trial | A batch shows retries worth studying (a lease history table) |
| Rows readable from the broker | Grafana alone (about 14 days of retention) | A swimlane chart is limited to 2000 rows with a `truncated` flag | [NEEDS VERIFICATION] |

## Consequences
- Seconds per shot by worker becomes a Grafana panel without any worker change, Colab included.
- A swimlane chart (one row per worker, one bar per job; a job re-leased after a lapse shows on its latest lessee's
  row only) can be drawn from the timeline endpoint and kept after Grafana's retention drops the metrics.
- Only the latest lease is kept, not every attempt. An attempt that ran out and was re-leased shows only as
  `attempts > 1` and the `fleet.leases.reissued` counter. A lease history table would record every attempt; it is
  not worth a new table until a batch shows retries worth studying.
- Rows from before this change have `leased_at` NULL; they draw with no bar start. During the deploy itself, an old
  revision could re-lease a job without writing `leased_at`, leaving the previous start next to a new `leased_by`;
  deploying with no batch running avoids it.
- Needs a broker deploy (new image digest; plan reviewed before apply) before the pass 1 trial, or the trial has no
  lease starts.
