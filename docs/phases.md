# Phases

- [x] 0a. Secrets walkthrough (docs/secrets.md): set up Bitwarden (master passphrase on paper, two-factor with a
      printed recovery code), back up the age key as a Secure Note, store a test token in the vault, run a command
      with it, encrypt and decrypt a sops file
- [x] 0. Repo, worker skeleton, the job protocol, tests (Python packaging, protocol design); Dependabot uv entry
- [x] 1. Broker API locally: leases, heartbeats, retries (at-least-once delivery, idempotency)
- [x] 2. Docker images for worker and broker; compose locally; Dependabot docker entry
- [x] 3. Data class, clearance and capabilities in the claim first (ADR 0015, the docs/security.md gate); then
      Terraform for AWS: state and results buckets, remote state, adopted budget; Dependabot terraform entry
      (ADR 0017; the broker's IAM role moved to phase 4, its first user)
- [x] 3b. Observability (ADR 0018): OpenTelemetry metrics, logs and traces; local Grafana LGTM stack as a
      Compose override (compose.obs.yaml); dashboard, two alerts and an SLO as code
- [x] 4. Terraform for Google Cloud: Cloud Run broker, budget alert, presigned URLs; close the "before phase 4"
      items in docs/security.md and re-run the security review first
- [x] 5. Notebook workers (Colab only; Kaggle dropped, it needs photo ID) with the pip package (ADR 0030); named
      worker tokens (ADR 0029), revocation drilled on the live broker
- [x] 6. Cloud Run job backend (ADR 0033), CPU first: Google refused L4 quota; federation to AWS was done in phase 4.
      6b (later, once quota is granted): the model in the job (the weights: image, volume or pulled at start), then GPU
- [x] 7. Kubernetes: KEDA-scaled workers on kind, then on GKE Autopilot created per session (ADR 0034, ADR 0035)
- [x] 8. Ansible roles deploying workers to homelab VMs (from WSL): two Proxmox VMs by Terraform, configured by
      Ansible (ADR 0036)
- [ ] 9. Progress view, then Metaphor #1013's real run through the fleet. 9a progress view (ADR 0038) and 9b pass 1
      footage jobs (ADR 0039) are deployed; next the chapter 1 trial, then 9c, the full run
- [ ] 10. Contributor mode: tokens, trust rules, docs; close the "before phase 10" items in docs/security.md
