# infra/gcp

- [`fleet/`](fleet/README.md): the broker, kill switch, Cloud SQL, the Cloud Run job and monitoring. Long-lived;
  applied through `scripts/tf-fleet.ps1`.
- [`gke/`](gke/README.md): a GKE Autopilot cluster for KEDA-scaled workers (ADR 0035). Created per session and
  destroyed after it, through `scripts/tf-gke.ps1`. It has its own state, so a destroy can't reach `fleet/`.

Built in their phases: see docs/phases.md.
