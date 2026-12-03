# 0034. Kubernetes workers scaled by KEDA from the broker's queue; a read-only scaler token

**Status:** Accepted (maintainer, 2026-11-29, Q115-Q119, including the detail that the count uses the scaler
token's own clearance rather than a `clearance` query parameter).
**Date:** 2026-11-29
**Builds on:** [0002](0002-pull-based-broker.md), [0008](0008-short-polling-with-backoff.md),
[0029](0029-named-worker-tokens.md), [0033](0033-cloud-run-job-backend.md).

## Context
Phase 7 makes Kubernetes a backend. Pods are more pull workers, first in kind on the maintainer's PC, then on GKE
Autopilot. ADR 0008 deferred scaling on the backlog to this phase. KEDA polls a source for "how much work is
waiting" and starts workers when the number is above zero.

The worker refuses to send its token over plain HTTP to anything but loopback or a single-label name, so kind pods
cannot use the Compose broker at `host.docker.internal`. The broker's job counts existed only as exported telemetry
(`fleet.jobs`), and KEDA had nothing it could ask directly.

## Decision
- **The pods use the cloud broker over HTTPS (Q115),** each with its own named token: `kind` (later one per cluster),
  cleared for `open`, running `echo`. A pod is like a volunteer's machine. A second broker inside the cluster would
  duplicate Compose, and the plain-HTTP guard stays as it is.
- **`GET /queue` (Q116, Q119)** returns `{"claimable": N}`: the jobs a worker with the given prompt versions
  (`capability`) and `model`s could lease now.
  - It uses the same "available" SQL as the claim, so N means N leases would succeed: queued, or with an expired
    lease and attempts left.
  - The clearance is the **scaler token's own**, so a scaler cannot ask how much footage is waiting.
- **A `scaler` token** is a registry entry with `"role": "scaler"`, made with `new-worker-token.ps1 -Role scaler`.
  - It can read `/queue` and nothing else. Worker routes refuse it with the same 401 as an unknown token, `/queue`
    refuses worker and admin tokens, and the broker does not accept its trace context.
  - It has its own rate bucket (1 a second, burst 10), so a leaked scaler token cannot spend the workers' allowance.
  - It is revoked like any registry token: a new version, then a roll.
- **KEDA ScaledJob, not a ScaledObject (Q117).** KEDA starts Kubernetes Jobs while the count is above zero, at most
  3. Each worker drains the queue and exits on its own idle exit, as `fleet-job` does (ADR 0033), so no pod is ever
  killed mid-job by a scale-down.
- **GKE Autopilot (Q118)** is in Terraform, created for a session and destroyed afterwards: Spot pods, CPU only,
  `echo` only. Whether to keep a cluster running is decided with the welcome credit's expiry (2026-12-25).

## Consequences
- KEDA polls every 30 s, which is 2,880 broker requests a day. That is well under the flood alert, and free under
  request-based billing. It also keeps a broker instance warm.
- The registry schema grows by one optional key. Existing entries are unchanged, so no migration is needed.
- `fleet.jobs` (telemetry) and `/queue` (scaling) both read the jobs table. They answer different questions: all
  jobs by state and data class, versus what one kind of worker could take now.
- kind 0.33 defaults to Kubernetes 1.37, while KEDA 2.21 is tested on 1.34-1.36: the kind cluster config pins 1.36.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| KEDA polls the broker's `/queue` with a read-only scaler token | KEDA's Prometheus scaler on Grafana Cloud (a read token in the cluster, 60 s or more of delay); its Postgres scaler (bypasses the broker) | 2,880 broker requests a day, which also keeps a broker instance warm | [NEEDS VERIFICATION] |
| A ScaledJob | A ScaledObject on a Deployment | A Deployment would restart a worker that exits when idle, and a scale-down kills a pod mid-job | [NEEDS VERIFICATION] |
| The scaler token lives in the registry | A separate scaler secret; a `?clearance=` parameter | The registry schema grows by one optional key | [NEEDS VERIFICATION] |

## Alternatives considered
- **KEDA's Prometheus scaler on Grafana Cloud:** it needs a Grafana read token in the cluster, adds 60 s or more of
  delay, and puts a third party in the scaling path.
- **KEDA's Postgres scaler:** it gives the cluster database access and bypasses the broker.
- **A `?clearance=` query parameter (Q119 as first worded):** it lets a scaler probe other data classes. The token's
  clearance gives the same answer for the only caller there is.
- **A ScaledObject on a Deployment:** a Deployment restarts a worker that exits when idle, and a scale-down kills a
  pod mid-job.
- **A separate scaler secret, outside the registry:** a new environment variable and a second revocation procedure,
  for no gain.
