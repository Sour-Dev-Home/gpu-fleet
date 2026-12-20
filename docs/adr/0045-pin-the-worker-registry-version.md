# 0045. Pin the worker registry's version in Terraform

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-02
**Amended by:** [0126](0126-pin-the-broker-secret-versions.md): the admin, legacy worker and Grafana tokens are
pinned the same way.
**Supersedes:** the amendment to [0029](0029-named-worker-tokens.md) ("how a revocation reaches the running broker"):
the out-of-band `gcloud ... --update-env-vars ROLLED_AT=...` roll.

## Context
The broker reads its worker-token registry (`FLEET_WORKER_TOKENS`, the secret `fleet-worker-tokens`) when an instance
starts. With the reference at `version = "latest"`, a new version reaches the broker only through a new revision, so
ADR 0029's amendment made each invite or revocation a `gcloud run services update --update-env-vars ROLLED_AT=...`,
then a reviewed plan to remove the variable. That amendment rejected pinning the version "for now" and said to
revisit it when volunteers make registry changes routine.

They now are (contributor mode, [0044](0044-contributor-mode.md)). The Windows Sandbox drill of 2026-12-02 alone made
three registry changes: each roll left `REGISTRY_ROLLED_AT` and gcloud's `client` fields as drift, a plan to clear,
and in between a live service that differed from Terraform. The infra-reviewer flagged it as recurring.

## Decision
- `infra/gcp/fleet` takes `var.worker_registry_version` (default `"latest"`, so a fresh clone and the tests plan as
  before; validated as `"latest"` or a version number) for the registry's `secret_key_ref`.
- The live stack pins a number in `scripts/tf-fleet.ps1` (`$LiveVars`, the one place the live flags are written down,
  [0032](0032-live-stack-flags-in-one-wrapper.md)). Adding or revoking a contributor: add a secret version, set the
  pin to its number, plan (reviewed by the infra-reviewer), apply, and ship the one-line pin change as a PR. The git
  history of that line is the record of which registry served when.
- Urgent revocation (a leaked token): plan with `-var worker_registry_version=<n>` before the PR exists; the
  wrapper puts the operator's arguments after its own, and Terraform takes the last `-var` for a name. Right after
  that apply, disable every older version: until the pin's PR merges, any plan from `main` still says the old
  number, and with the old version disabled its revision fails to start instead of trusting the leaked token
  again. The pin's PR merges before any other plan. Break glass,
  only if a plan cannot run: `gcloud run services update fleet-broker --region us-central1 --update-secrets
  FLEET_WORKER_TOKENS=fleet-worker-tokens:<n>`, then pin the same number and plan: only gcloud's `client` fields remain to remove.
- Old versions are disabled, then destroyed, after the pin moves on, never the pinned one: a pin set back to a
  version that still lists a revoked token would trust it again.

## Consequences
- No drift from registry changes: every revision Terraform starts names its registry, and `terraform plan` after a
  registry change shows exactly one change, the `version` on `fleet-broker`.
- A revocation takes a plan, a review and an apply (minutes), not one gcloud call (about a minute). Measured in
  ADR 0029's drill: 16 s from the new revision serving to the 401; the plan and review add to that. Accepted at
  trusted-circle scale; the break-glass path covers the rare case where minutes matter.
- An invite or a revocation is now also a PR (one line). Cheap, and it makes the change reviewable after the fact.
- This change itself starts one revision when first applied (`"latest"` to `12`), reading the same registry.
- Only the worker registry changes here. The broker's Grafana token (`FLEET_GRAFANA_TOKEN`) is still read at
  `latest` and rotated by the 0029-style roll, so a rotation of it still leaves drift for a plan to clear: known,
  and rare (a token rotation, not an invite).
- A bare `terraform` run without the wrapper would plan the default `"latest"`, unpinning the live broker; the
  wrapper is already mandatory for the live stack ([0032](0032-live-stack-flags-in-one-wrapper.md)).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Pin the registry's Secret Manager version in Terraform; invites and revocations are a reviewed plan | The broker re-reading the registry every 60 s (about $0.15/month, new code); `ignore_changes` on the env; keeping 0029's gcloud roll | A revocation takes a plan, a review and an apply (minutes) instead of one gcloud call (about a minute); each invite or revocation is also a PR | Revocations ever need to land in seconds |

## Alternatives considered
- **The broker re-reads the registry at runtime** (every ~60 s from Secret Manager, keeping the last good copy on
  error): the fastest revocation and no revision at all, but new broker code, a runtime dependency on Secret Manager
  (about $0.15/month at 60 s), and the served registry no longer visible in Terraform or the revision. Rejected for
  now; reconsider if revocations ever need to land in seconds.
- **`ignore_changes` on the container's env** (keep the gcloud roll): no new work, but Terraform cannot ignore one
  env var, so it would hide every env change from every future plan. Rejected.
- **Keep the 0029 amendment's roll:** drift on every invite and revocation. Rejected; this ADR is the revisit it
  asked for.
