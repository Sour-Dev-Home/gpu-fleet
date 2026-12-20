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
      footage jobs (ADR 0039) are deployed. Chapter 1 has been through pass 1, pass 2 and the export (8 of 8 scenes;
      learning-log 2026-12-16 and 2026-12-18), with pass 2 now at v8 (ADR 0115; the v8 re-run waits for review and a new export) and its descriptions written by Sonnet
      through Claude Code (ADR 0104, 0106, 0112). The scene editor (ADR 0100), the chapter pipeline page (ADR 0110) and
      an export the mod can read (ADR 0113) are merged. Chapter 2 is being prepared (ADR 0109). 9c, the full run, is
      still open
  Work beside the phases (decided later, in the ADR index): Blender render jobs (ADR 0094, merged); workers that update
  from a broker-announced release (ADR 0095, still Proposed); the review app as the place the work is done (ADRs
  0046-0113)
  Phase 9 close-out drills (procedures and "Last drilled" lines are in [runbook.md](runbook.md); decided 2026-12-04):
  - [ ] Kill switch re-drill after 2026-12-25 (last drilled 2026-11-26, before the image and registry changes)
  - [ ] Cloud SQL point-in-time restore into a scratch instance (never drilled)
  - [ ] Admin token rotation, with the admin token pinned to a Secret Manager version like the registry (the pin
        variable and procedure are written, ADR 0126; the live number is set in `scripts/tf-fleet.ps1` and the drill
        is still open)
  - [ ] Cloud Run rollback with `gcloud run services update-traffic` (never drilled)
  - [ ] Terraform state backup: first run, and a restore into a scratch backend (never drilled; ADR 0062)
- [ ] 10. Contributor mode: tokens, trust rules, docs; close the "before phase 10" items in docs/security.md
