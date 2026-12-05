# 0032. The live stack's flags live in one wrapper

**Status:** Accepted (maintainer, 2026-11-29)
**Date:** 2026-11-29
**Builds on:** [0027](0027-telemetry-destination.md), [0029](0029-named-worker-tokens.md).

## Context
The live Google Cloud stack (`infra/gcp/fleet`) is applied with `grafana_export=true` (ADR 0027) and
`worker_token_registry=true` (ADR 0029). Both variables default to false, so that a fresh clone can plan without Grafana
values or a token registry. A plan that leaves the flags out therefore plans a teardown of the Grafana export and the
registry: the maintainer's first bare plan after the registry went live showed 8 resources to destroy. The README's `tf`
alias and the new runbook both repeated the bare form.

## Decision
`scripts/tf-fleet.ps1` runs `terraform -chdir=infra/gcp/fleet` under `with-secrets.ps1` with the five vault names the stack
reads, and appends `-var grafana_export=true -var worker_token_registry=true` to `plan`, `apply`, `destroy` and `import`
only (not `output`, `state`, `init`). The flags are a commented array at the top of the script, the single source of truth;
when the live stack changes, that array changes in the same pull request. It refuses to run outside the repository, and
passes the caller's arguments through. A test (`scripts/tests/test_tf_fleet.py`) pins both flags and all five names. The
runbook and the stack README tell readers to use it and warn that a bare plan plans a teardown.

## Consequences
- One place to edit when a flag goes live; docs say `tf` and mean the wrapper.
- The wrapper is for the live stack. Building the stack from nothing, before the Grafana secrets and the registry exist,
  uses the bare three-name form for the first steps (stack README).
- `with-secrets.ps1` removes the `TF_VAR_*` variables it sets when the command ends; it does not restore a value that
  already existed in the session, so a `TF_VAR_*` exported by hand is gone after a wrapper run.
- `apply <planfile>` gets no `-var` (Terraform refuses it; the plan carries its variables), but only when exactly one
  plain argument, last, names an existing file in the stack directory and does not follow a value-taking flag;
  `destroy -auto-approve` is refused so Terraform's prompt always shows.
- A person or agent who runs `terraform` directly still gets the teardown plan; the plan review (CLAUDE.md) remains the
  backstop, the warning is prose, not enforcement.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One wrapper (`scripts/tf-fleet.ps1`) carrying the live flags | Flag defaults of true (a fresh clone could not plan); a committed `auto.tfvars` or flags file; `prevent_destroy`; documentation only | Running `terraform` directly still gets the teardown plan, so plan review stays the backstop (the warning is prose, not enforcement); a hand-exported `TF_VAR_*` is gone after a wrapper run | [NEEDS VERIFICATION] |

## Alternatives considered
- **Change the defaults to true:** rejected, a fresh clone could no longer plan without Grafana values and a registry.
- **A committed `auto.tfvars`:** rejected, `*.tfvars` is git-ignored here and denied to agents as a secrets pattern.
- **`lifecycle { prevent_destroy = true }` on the registry and Grafana resources:** rejected, it blocks a deliberate
  teardown and needs a code edit to undo; `deletion_protection` already covers the registry secret.
- **A committed non-secret flags file passed with `-var-file`:** rejected, it still needs the wrapper or a remembered flag
  on every command, so it only moves the problem.
- **Documentation only:** rejected, it was the docs that repeated the bare command.
