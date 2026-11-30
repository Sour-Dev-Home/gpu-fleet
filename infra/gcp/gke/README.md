# infra/gcp/gke

A GKE Autopilot cluster for the KEDA-scaled workers ([ADR 0035](../../../docs/adr/0035-gke-autopilot-per-session.md)),
created for a session and destroyed after it. Its state is separate from the broker stack's, so destroying this one
cannot touch the broker.

```powershell
aws login --profile fleet                     # the state lives in the AWS state bucket
gcloud auth application-default login         # Terraform's Google credentials (once per machine)
./scripts/tf-gke.ps1 init
./scripts/tf-gke.ps1 plan -out tfplan         # reviewed (infra-reviewer and maintainer) before the apply
./scripts/tf-gke.ps1 apply tfplan             # several minutes
# ... the session ...
./scripts/tf-gke.ps1 destroy                  # Terraform's yes prompt; the API stays enabled
```

- **Autopilot on the Stable channel** (Kubernetes 1.35 at the time of writing), the range KEDA 2.21 is tested on.
- **The control plane only through its DNS endpoint.** Every request is checked against IAM, and there is no IP
  endpoint. Point kubectl at it with the `get_credentials` output.
- **Cost:** the cluster fee ($0.10 an hour) is covered by the free tier, one Autopilot cluster per billing account.
  KEDA's pods and the workers bill while the cluster exists, so destroy it after the session.
