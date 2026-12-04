# 0064. The AWS stack gets a wrapper that shares tf-fleet's gates

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04
**Builds on:** [0032](0032-live-stack-flags-in-one-wrapper.md), [0017](0017-terraform-aws-layout-and-state.md).

## Context
`infra/aws/fleet` reads three values from the `fleet` vault (`TF_VAR_alert_email`, `TF_VAR_admin_principal_arn`,
`TF_VAR_broker_google_sa_unique_id`) and its account ID from a git-ignored `terraform.tfvars`. The docs showed bare
`terraform` commands with a hand-set `$env:TF_VAR_...`, so each run meant remembering three names, and a plan without one
of them stopped at an interactive prompt for it. The Google Cloud stack already had `scripts/tf-fleet.ps1` (ADR 0032),
whose apply gates (a saved plan only, at most 30 minutes old; no `destroy -auto-approve`) the AWS stack lacked.

## Decision
`scripts/tf-aws.ps1` runs `terraform -chdir=infra/aws/fleet` under `with-secrets.ps1` with those three names, and adds
`-input=false` to `init`, `plan`, `apply`, `destroy`, `import` and `refresh`, so a missing value fails instead of being
typed in. It never reads `terraform.tfvars`; Terraform does. The repository check, the destroy and apply gates and the
call through `with-secrets.ps1` move from `tf-fleet.ps1` into `scripts/tf-wrapper.ps1`, which both wrappers dot-source; the
Google Cloud specifics (live flags, live image digests) stay in `tf-fleet.ps1`. The `destroy -auto-approve` check now
matches every spelling (`-auto-approve=true`, `--auto-approve`), for both wrappers. Tests: `scripts/tests/test_tf_aws.py`.

## Consequences
- One command per step for the AWS stack, and the same verbs and refusals as the Google Cloud stack.
- `-input=false` does not skip Terraform's yes prompt for a destroy (checked with Terraform 1.16); an apply here is
  always of a saved plan, which never prompts. A saved plan must be a bare file name in the stack directory.
- A gate changed in `tf-wrapper.ps1` changes both stacks; the tests of both wrappers run against it.
- `bootstrap/` keeps bare commands: it has no secrets and its state is local.
- Running `terraform` directly in `infra/aws/fleet` still works; plan review stays the backstop.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A second wrapper on a shared gate library (`tf-wrapper.ps1`) | Bare commands with documented `with-secrets.ps1` names; one generic wrapper taking the stack as an argument; a copy of tf-fleet | A third script to read; dot-sourced functions are less obvious than one flat script | A third live stack needs a wrapper, or the gates differ between stacks |

## Alternatives considered
- **Documented bare commands:** rejected, the three names had to be remembered each time, and nothing gated the apply.
- **One generic `tf.ps1 <stack> ...`:** rejected, the per-stack secrets and flags would become a lookup table, and the
  stack name is one more argument to get wrong on a destructive command.
- **Copy tf-fleet.ps1:** rejected, two copies of the gates drift.
