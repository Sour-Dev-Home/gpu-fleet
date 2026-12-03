# 0035. GKE Autopilot per session: Stable channel, DNS-only control plane, its own state

**Status:** Accepted (maintainer, 2026-11-29, Q120-Q121)
**Date:** 2026-11-29
**Builds on:** [0034](0034-kubernetes-workers-scaled-by-keda.md) (Q118: GKE Autopilot in Terraform, created per session),
[0017](0017-terraform-aws-layout-and-state.md) and [0019](0019-public-broker-on-cloud-run.md) (Q41: the Google Cloud
state in the S3 state bucket).

## Context
The KEDA-scaled workers run in kind (ADR 0034). The cloud step is the same workers on GKE Autopilot. The console
walkthrough on 2026-11-29 found:
- **Version:** new Autopilot clusters on the Regular channel get Kubernetes 1.37, outside KEDA 2.21's tested range
  (1.34-1.36). Stable gives 1.35.8, which drops the 1.37-only "default compute class" mode but keeps classic Autopilot.
- **Control plane access:** the create form recommends DNS-based access, where each request is checked against IAM,
  over IP-based access with authorized networks.
- **Cost:** the cluster fee is $0.10 an hour ($73 a month). Google's free tier covers one Autopilot cluster per
  billing account, and only the cluster fee. Pods, KEDA's own pods and networking bill as used.

## Decision
- **Its own stack and state** (`infra/gcp/gke`, state key `gcp/gke/terraform.tfstate`).
  - It is created at the start of a session and destroyed at the end. A destroy here can never reach the broker
    stack's state.
  - `deletion_protection = false`, because the provider defaults to true and would block every destroy.
  - The Kubernetes Engine API is enabled by this stack and kept on when it is destroyed.
- **Classic Autopilot on the Stable channel (Q120).** KEDA's tested range decides the channel. When KEDA supports
  1.37, the channel is a one-line change.
- **The control plane only through its DNS endpoint (Q121).** The IP endpoint is off, so there are no authorized
  networks to keep current. `kubectl` reaches it with `gcloud container clusters get-credentials --dns-endpoint`,
  using the maintainer's own Google identity.
  Kubernetes tokens and client certificates are refused there too, so access is IAM only.
- **The nodes run as their own service account,** `fleet-gke-nodes`, with only
  `roles/container.defaultNodeServiceAccount`. Without it, Autopilot uses the Compute Engine default service
  account, which usually holds project Editor. Pods never see the node's identity, so this guards against a
  container escape. The account is created and destroyed with the cluster. That role holds no Artifact Registry
  permission, so the account also gets `roles/artifactregistry.reader` on the one `fleet` repository, never on the
  project (found before the first GKE run: the pods would otherwise sit in ImagePullBackOff).
- **The workers stay keyless.** They hold a broker token and presigned S3 URLs, never a Google or AWS credential,
  so Workload Identity is not needed for them.
- **Wrapper:** `scripts/tf-gke.ps1` reads the project ID from the vault and refuses `destroy -auto-approve`, like
  `tf-fleet.ps1`.

## Consequences
- A session costs about the cluster's lifetime in KEDA's pods plus a few pod-minutes of workers. The fee is free
  under the free tier. The real figure goes into the learning log after the first run; per-pod prices were not
  confirmed before the decision.
- Creating a cluster takes several minutes (Google's guides say five to ten). The session script waits for it.
- Google upgrades a cluster within its channel over time. A cluster that lives for one session never sees that.
- **Who can connect:** anyone with `container.clusters.connect` in the project, meaning Owner, Editor and the
  `container.*` roles. The project's IAM policy is checked once before the first apply.
- **Public nodes on the default network.** The nodes have external IPs, which is how the workers reach the broker
  and S3. Private nodes would need Cloud NAT (about $0.0014 per VM-hour plus $0.045 per GB) for no gain while
  nothing listens on the nodes. Autopilot blocks SSH to its nodes.
- **A forgotten cluster keeps billing,** and the kill switch does not stop it: it removes the broker's public
  invoker, but KEDA's own pods keep running: three pods at 100m and 100Mi each, about $0.015 an hour (about
  $0.36 a day, $11 a month). `scripts/gke-up.ps1` ends with the destroy, and says the cluster still bills when it
  stops before it.
- **Logs and metrics are Autopilot's defaults.** A session's worker logs are megabytes, inside Cloud Logging's free
  50 GiB a month, and Managed Prometheus collects nothing billable without PodMonitoring resources.
- **The session (`k8s/gke`, `scripts/gke-up.ps1`):** the cluster's own tokens, `gke` and `gke-scaler` (Q122), so it
  is revoked without touching kind; Spot pods; the worker image fleet-job runs, pinned by digest (there is no Binary
  Authorization); KEDA's chart and images pinned by digest.
- **What KEDA can still read (accepted).** KEDA is installed with `permissions.operator.restrict.secret=true`, and the
  scaler token is in its own namespace, read through a ClusterTriggerAuthentication. That stops KEDA's code reading
  any other Secret and removes its list and watch on Secrets. Its RBAC still allows a GET on any object by name,
  cluster-wide, and it can create Jobs, so a compromised KEDA could still reach the workers' token. Accepted: the
  cluster has one tenant, lives for a session, and that token is open-clearance only.
- **The ClusterTriggerAuthentication is usable from any namespace (accepted).** Anyone who can create a ScaledJob
  could point it at their own URL and receive the scaler token. Only the maintainer can create anything here, and
  the token reads `GET /queue` and nothing else.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| GKE Autopilot, created per session | GKE Standard (node pools to size and patch; nodes bill with no pod running) | A forgotten cluster keeps billing (KEDA's three pods, about $0.36 a day) and the kill switch does not stop it; creating a cluster takes several minutes | [NEEDS VERIFICATION] |
| DNS-only control plane, public nodes on the default network | Public IP with authorized networks or open to all; private nodes with Cloud NAT | Anyone with `container.clusters.connect` can connect; nodes have external IPs | [NEEDS VERIFICATION] |
| Stable channel | Regular channel (1.37), outside KEDA's tested range | Newer features (the default compute class, scale-to-zero) | [NEEDS VERIFICATION] |
| Its own stack and state | The cluster inside the broker stack | A second stack to run | [NEEDS VERIFICATION] |

## Alternatives considered
- **Regular channel (1.37):** newer features (the default compute class, scale-to-zero), but outside KEDA's tested
  range, which adds an unknown to the first run.
- **Public IP with authorized networks:** the classic setup. It breaks when the maintainer's home IP changes, and it
  puts an API server on the internet behind an IP allowlist.
- **A public IP open to all, with IAM only:** the simplest, but the API server is reachable by the whole internet.
- **The cluster inside the broker stack:** one state, but every per-session destroy would have to be targeted, and a
  mistake would reach the broker, Cloud SQL and the secrets.
- **GKE Standard:** node pools to size and patch, and the nodes bill even when no pod runs.
