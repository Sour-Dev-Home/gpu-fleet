# 0058. One command for registry changes: `scripts/registry.ps1`

**Status:** Accepted (maintainer, 2026-12-04, PR #120)
**Date:** 2026-12-03
**Amended by** [0118](0118-a-worker-token-is-made-on-its-own-machine.md) (2026-12-19): a worker token is made on its own machine.

## Context
Adding or revoking a worker token took five hand steps (runbook "Revoking a worker token", ADR 0045): edit the
registry JSON, add a Secret Manager version, set the pin in `scripts/tf-fleet.ps1`, plan, apply. On 2026-12-03 doing it
by hand went wrong twice before anything was applied:
- The procedure builds the new registry from the vault copy `FLEET_WORKER_TOKENS`. That copy was stale: it listed `pc`,
  while the live registry had seven entries. Applying it would have revoked six workers.
- `tf-fleet.ps1 plan` without `TF_VAR_broker_image`, `TF_VAR_killswitch_image` and `TF_VAR_job_image` planned to destroy
  the broker, the kill switch and `fleet-job` (each is `count = var.x == null ? 0 : 1`). The digests come from
  `gcloud run services describe` (runbook "Reading live image digests before an apply").
Both were caught by reading the plan. A rule that depends on reading carefully at the end of a long procedure will
eventually fail.

## Decision
`scripts/registry.ps1 add <name>[,...] -Clearance ...` and `remove <name>[,...]` (logic in `scripts/registry-lib.ps1`,
tested in `scripts/tests/test_registry.py`):
- The source of truth is the registry the broker serves: the number pinned in `tf-fleet.ps1`, read with
  `gcloud secrets versions access`. The vault copy is never read. It refuses an unparseable pin (`latest`, none, two).
- It refuses to add a name or a token hash already present, to remove an unknown name, and to remove the last entry.
  Existing entries are copied as they are (`role`, `max_leases` untouched). A new entry takes its hash from the token
  in the vault (made by `new-worker-token.ps1`, read in memory) and its clearance, role and `max_leases` from
  parameters, validated as the script and the broker validate them.
- It prints names, clearance and role only (never tokens or hashes) and asks to confirm; `-Yes` skips the prompt,
  `-DryRun` stops after the printout.
- The registry reaches `gcloud` through stdin only. The pin is edited by a one-line rewrite; the three image variables
  are read from the live services and set for the plan's child process only.
- It runs `tf-fleet.ps1 plan "-out=tfplan"` and reads `terraform show -json`: unless the only change is an in-place
  update of `google_cloud_run_v2_service.broker[0]` whose diff is the `FLEET_WORKER_TOKENS` secret version (fields
  Terraform marks unknown are ignored), it exits non-zero, deletes `tfplan` and restores the pin.
- It never applies and never commits. The review (infra-reviewer, the maintainer) and the pin's PR stay manual.

## Consequences
- The vault's `FLEET_WORKER_TOKENS` is no longer read anywhere; docs say it may be stale.
- A refused plan leaves a Secret Manager version that nothing serves; it is disabled with the other old versions.
- The urgent-revoke path is the same command followed by an immediate apply and disabling the old versions.
- Before it adds anything it asks the live broker which `fleet-worker-tokens` version it serves and Secret Manager for
  the newest enabled version, and refuses unless the first equals the pin and the second is not above it. An unapplied
  pin, another clone, a concurrent run or the leftover of a killed run is caught before a version is added on top of it.
- A refused plan prints the exact commands to disable and destroy the unserved version; the runbook covers a run killed
  between the pin rewrite and the plan check ("If a run is refused or interrupted").
- The plan check also refuses a changed output (`output_changes` other than no-op) and any import.
- Every `tf-fleet.ps1 plan`, not only registry runs, reads the three live image digests through
  `scripts/live-images.ps1` and refuses when one cannot be read or is empty, unless `TF_VAR_*_image` (or a `-var`) is
  already set (Q16, 2026-12-04). `registry.ps1` reads them through the same helper. `fleet-job` now has
  `deletion_protection = true`, so a plan that would remove it needs a deliberate two-step change.

Trade-offs of the served-version check: it costs two read-only `gcloud` calls and needs the maintainer's login to have
`run.services.get` and `secretmanager.versions.list` (already held; no new permission), and it blocks a run in a
legitimate transient state (another operator's change applied but not yet pulled) until the clone is current. We accept
that: a false refusal costs a `git pull`, a false accept costs a lost token entry or an unreviewed revocation. It cannot
see a change applied between the check and the apply; `terraform apply tfplan` still refuses a stale plan. It does not
replace the lock a shared state would give. Revisit when more than one person runs it.
The digest read on every plan costs three `gcloud` calls (about 2-3 s) and makes `plan` need a gcloud login; the
alternative, a default of "keep what runs" inside Terraform (`lifecycle`/data source), was rejected because it changes
the stack's semantics for a CI that has no live services.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Start from the pinned live version, read with `gcloud` | Rebuilding from the vault copy (the old procedure) | A working `gcloud` login is needed to prepare any change; the vault copy can no longer be an offline record | The registry moves to a store the broker reads at runtime |
| Refuse on a plan whose only change is not the broker's registry version | Print the plan and trust the reader | A legitimate, unrelated change in the same plan (an image bump) needs a separate apply first | Plans routinely carry intended extras |
| Plan only; apply stays a reviewed manual step | `-Apply` flag, one command end to end | Two commands and a PR per change; slower in an emergency | More than a handful of registry changes a week |
| Pure logic in a PowerShell lib with injected commands, tested under pwsh and 5.1 | One script tested only by hand against the live project | Two files; stand-ins can drift from the real gcloud and terraform output shapes | The first real run shows a shape the stand-ins missed |
| Same clearance, role and `max_leases` for every name in one `add` | Per-name flags | Mixed clearances need separate runs | Batches of mixed tokens become common |

## Alternatives considered
- **Keep the registry in the vault as the source and sync it up.** Rejected: it is what went stale.
- **A Python tool.** Rejected: the vault (SecretManagement) and `tf-fleet.ps1` are PowerShell; a second language adds a
  bridge for the token read.
- **Check the plan with `terraform plan -detailed-exitcode` and a grep.** Rejected: it cannot tell a registry version
  from any other change to the broker.
