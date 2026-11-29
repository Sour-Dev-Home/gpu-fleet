# 0032. The live stack's flags live in one wrapper

**Status:** Proposed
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
- A person or agent who runs `terraform` directly still gets the teardown plan; the plan review (CLAUDE.md) remains the
  backstop, the warning is prose, not enforcement.

## Alternatives considered
- **Change the defaults to true:** rejected, a fresh clone could no longer plan without Grafana values and a registry.
- **A committed `auto.tfvars`:** rejected, `*.tfvars` is git-ignored here and denied to agents as a secrets pattern.
- **Documentation only:** rejected, it was the docs that repeated the bare command.
