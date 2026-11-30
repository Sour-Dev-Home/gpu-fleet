# k8s

Kubernetes as a worker backend (phase 7, [ADR 0034](../docs/adr/0034-kubernetes-workers-scaled-by-keda.md)). The
broker stays on Cloud Run: pods are pull workers, like a volunteer's machine, each cluster with its own named token.

```
KEDA --GET /queue (scaler token, every 30 s)--> broker <--lease/heartbeat/complete (worker token)-- worker pods
  \--creates up to 3 Jobs while claimable > 0 --------------------------------------------------------^
```

- `kind/cluster.yaml`: the local cluster, pinned to Kubernetes 1.36 by digest (KEDA 2.21 is tested on 1.34-1.36).
- `worker/`: a kustomization with the `fleet` namespace (restricted Pod Security), the TriggerAuthentication and the
  ScaledJob. Render it with `kubectl kustomize k8s/worker`.

## Run it
```powershell
aws login --profile fleet          # only if enqueuing (the default: 12 echo jobs)
./scripts/kind-up.ps1              # reuse the cluster; -Recreate rebuilds it; -Jobs 0 -WatchSeconds 0 sets up only
kind delete cluster --name fleet   # when done: nothing in the cluster is needed again
```

## What is not in git
The broker URL is live, so the ScaledJob holds `${FLEET_BROKER_URL}` and `${FLEET_WORKER_IMAGE}`, and
`scripts/kind-up.ps1` fills them in before `kubectl apply -f -`. It also makes these from the vault, passing the
tokens through stdin, never on a command line:
- the Secret `fleet-worker-token`: the cluster's worker token (`kind`, cleared for `open`)
- the Secret `fleet-scaler-token`: its scaler token (`kind-scaler`, role `scaler`), read by KEDA only
- the ConfigMap `fleet-worker`: `FLEET_BROKER_URL` and `FLEET_RESULTS_HOST`

Its order matters, and its tests (`scripts/tests/test_kind_up.py`) hold it: the namespace, then the Secrets and the
ConfigMap, then the ScaledJob. A pod without its Secret waits in CreateContainerConfigError, and KEDA counts it as
running.

## Behaviour
- **Scaling:** every 30 s, with the `accurate` strategy, KEDA starts about `ceil(claimable / 5)` Jobs, never more
  than 3 running. `claimable` counts only jobs a worker running `echo-v1` / `echo` could lease now, within the
  scaler token's clearance. It already leaves out leased jobs, so the default strategy, which also subtracts the
  running Jobs, would count the busy workers twice.
- **Changes:** `rollout: gradual`. Re-applying the ScaledJob, for example with a new image, keeps running Jobs. The
  default would delete them mid-job.
- **Network:** a NetworkPolicy allows only DNS and TCP 443 out (the broker and S3), and nothing in.
- **No writable `/results`:** the root filesystem is read-only on purpose. A worker that got a lease without
  presigned URLs (a broker misconfiguration) fails loudly instead of writing results into a pod that vanishes.
- **Exits:** a worker exits 60 s after its last lease (plus one poll back-off). It stops claiming after 50 minutes,
  and Kubernetes kills it at 60 (`activeDeadlineSeconds`), the bound for a hung worker. `backoffLimit: 0`: retries
  belong to the broker's lease and attempt limit, not to Kubernetes.
- **Revoking the cluster:** remove its two registry entries and roll the broker (docs/secrets.md). Its workers then
  get 401 and exit, and KEDA's polls fail, so no new pods start.

## GKE Autopilot (`k8s/gke`, `scripts/gke-up.ps1`)
The overlay is `k8s/worker` with three changes, and `gke-up.ps1` runs a session end to end and destroys the
cluster at the end (`-KeepCluster` to keep it; it bills while it exists). The cluster has its own tokens, `gke` and
`gke-scaler` (Q122), so it can be revoked without touching kind.
- **Least privilege for KEDA:** the chart's operator otherwise lists and reads Secrets in every namespace, including
  `fleet-worker-token`. KEDA is installed with `permissions.operator.restrict.secret=true`, and the scaler token is
  read through a ClusterTriggerAuthentication whose Secret lives in the `keda` namespace. KEDA's code then reads
  no other Secret and cannot list them; its RBAC still allows a GET by name (accepted in ADR 0035).
- **Spot:** the nodeSelector `cloud.google.com/gke-spot: "true"` (ADR 0034), with a 25 s grace period inside Spot's
  reclaim notice. A reclaimed worker's lease expires and the job goes to the next one.
- **Image:** the one `fleet-job` runs, pinned by digest; the script refuses anything else.

Notes kept from the review before GKE (2026-11-29):
- **Size:** 100m / 128Mi is above Autopilot's minimums. Without bursting, Autopilot sets limits equal to requests, so
  measure the worker's memory on kind first. Three pods for an hour cost about 1.5 cents.
- **Always-on cost:** KEDA's own pods bill while the cluster exists (about $0.015 an hour, $11 a month; ADR 0035), which is one more reason
  to create the cluster per session and destroy it afterwards.
