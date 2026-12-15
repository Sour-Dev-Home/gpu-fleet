# 0108. CI runs one named Terraform and only locked providers

**Status:** Proposed (the maintainer asked for the change on 2026-12-15; the PR waits for approval)
**Date:** 2026-12-15
**Extends:** ADR 0009 (tool versions in CI are pinned).

## Context
HashiCorp's build systems were attacked on 2026-12-05 (bulletin HCSEC-2026-64). On 2026-12-15 it said its published
releases are authentic and it found no evidence that its signing keys were stolen. It had also advised users to pin
providers with lock files and pause automated upgrades. We do not use HCP Terraform, the hosted service that was broken
into, and every version we have used was released before that date. The check still found three gaps in CI:
- `setup-terraform` had no version, so each run downloaded the latest Terraform.
- `infra/aws/modules/private-bucket` had no lock file, so CI took the newest AWS provider (6.75.0; our stacks use 6.74.0).
- `terraform init && terraform validate` in a loop: `bash -e` ignores a failure on the left of `&&`, so a failed `init`
  passed unless it was in the last folder.

That job has no cloud credentials and a read-only token, so a bad release could have misled a check, not reached the cloud.

## Decision
1. CI installs Terraform 1.16.5, the version the maintainer applies with. It is bumped by hand, in both places.
2. `init` runs with `-lockfile=readonly`: a provider that no committed lock file names fails the job.
3. The module has its own lock file, with the fleet stack's AWS provider. Dependabot updates it with the AWS and
   Google fleet stacks. The `gcp/backup`, `gcp/gke` and `homelab` roots stay outside Dependabot, as before: by hand.
4. `init` and `validate` are separate commands, so either one's failure stops the step.
5. Until HashiCorp lifts its advice, Terraform is not upgraded and provider updates are not merged.

## Consequences
- A new folder under `infra/` needs a committed lock file; `scripts/tests/test_terraform_pin.py` says so.
- Each lock file needs the checksum for Windows and for Linux. `gcp/backup` had only the Windows one, which CI had been
  adding by itself on each run; it now has the one its two sister stacks recorded in November.
- A lock file proves a provider is the one we first recorded, not that it was good then. A signature proves who signed.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Terraform named by exact version | The latest release on each run | Fixes arrive only when someone bumps it; Dependabot does not track it | A bump is forgotten for long |
| A lock file in the module | Not validating the module by itself | One more file to keep in step | Modules multiply |
| `-lockfile=readonly` | Letting `init` choose and record | CI no longer accepts a provider added without its lock entry | - |

## Alternatives considered
- **OpenTofu:** a different supplier, not a fix for unpinned downloads, and a migration. Not needed for this.
- **Checking the Terraform download against our own hash:** `setup-terraform` has no such input, as `setup-tflint` does.
  A hand-written download step would add it. Not done: the job holds nothing worth stealing.
