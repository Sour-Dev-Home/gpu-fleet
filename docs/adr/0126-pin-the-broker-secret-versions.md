# 0126. Pin the broker's other secret versions in Terraform

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20
**Amends:** [0045](0045-pin-the-worker-registry-version.md), which pinned only the worker registry and left the
admin and Grafana tokens at `latest`.

## Context
ADR 0045 pinned `fleet-worker-tokens` so that a new secret version reaches the broker only through a reviewed plan.
Four other `secret_key_ref`s in `cloudrun.tf` still said `version = "latest"`: the legacy single worker token, the
admin token, the broker's Grafana token, and the two `-previous` overlap secrets. With `latest`, adding a version
changes what every new instance reads, at startup, and no plan line shows it (Cloud Run resolves `latest` each time an
instance starts, so a scale-from-zero picks up a new version with no revision at all). The admin token is the one that matters most: it
gates every admin call, and the phase 9 drill list asks for its rotation to be a reviewed change.

0045's scope only extends (same mechanism, more secrets), so this is an amendment with its own short ADR, not a
replacement.

## Decision
- Three new variables, each `"latest"` or a positive integer (the same validation as `worker_registry_version`),
  default `"latest"` so a fresh clone and the tests plan as before: `worker_token_version` (legacy token, only read
  when `worker_token_registry` is false), `admin_token_version` and `grafana_token_version`.
- The live stack pins numbers in `scripts/tf-fleet.ps1` (`$LiveVars`, [0032](0032-live-stack-flags-in-one-wrapper.md)),
  as for the registry. Until the maintainer sets them, a plan on the live stack shows no change.
- The two `-previous` secrets stay at `latest`. They are read only while `rotation_in_progress` is true, and that
  flag's plan is itself the review of the overlap; a pin would add a variable that is set for a day.
- The GPU job's token (`job.tf`, its secret env block) stays at `latest` on purpose: it is read per
  execution and rotated without an apply (`infra/gcp/fleet/README.md`, "Cloud Run job").
- First pin: read what `latest` serves now (`gcloud secrets versions describe latest --secret=<secret>
  --format="value(name.basename())"`) and pin that number, so the plan shows only the version strings and one new revision.
- Rotation becomes: put the old value in `-previous`, add the new version, pin the new number together with
  `rotation_in_progress=true` in one plan, move the callers, turn the flag off, then disable the old version
  ([runbook](../runbook.md) "Rotating admin and worker tokens").
- Rollback: before the old version is disabled, set the pin back to the old number, plan and apply. Disabling it
  ends rollback, since earlier revisions that reference it cannot start; if that happens, `gcloud secrets versions
  enable N --secret=<secret>` brings it back.
- A test (`scripts/tests/test_cloudrun_secret_pins.py`) fails if any reference in `cloudrun.tf` other than the
  `-previous` overlap is a literal `"latest"`.

## Consequences
- Every revision names the admin, Grafana and worker-token versions it reads; a rotation is one plan line.
- A Grafana token rotation (every 90 days) now needs a plan and an apply, where before the secret version alone
  reached the next revision. This also clears the drift 0045 listed as known.
- Setting the pins on the live stack starts one revision (`latest` to a number, same value).
- Setting a pin back to a number whose version is disabled or destroyed makes the revision fail to start. That
  is the intended failure, not a silent fallback.
- A bare `terraform` run without the wrapper plans `latest` and would unpin the live broker (as in 0045). This fails
  open: the plan shows the version strings changing, but nothing stops an apply. Revisit with a `check` block or a
  wrapper assertion if it is ever hit; not built now.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Pin admin, legacy worker and Grafana token versions by variable; leave the `-previous` overlap at `latest` | Leaving `latest` and relying on discipline; one shared pin map; pinning `-previous` too | Each rotation needs a plan, a review and an apply (minutes) and a one-line PR; the overlap secrets can still change a revision silently while `rotation_in_progress` is true | The overlap is used outside a rotation window, or a secret is added that is not rotated by hand |

## Alternatives considered
- **Leave `latest` and rely on a runbook step:** the failure is silent, which is what 0045 was written to remove.
- **One `map(string)` variable of pins:** fewer variables, but a typo in a key fails late and each secret loses its own
  description and validation.
- **Pin `-previous` as well:** consistent, but the variables would only matter for a day per rotation, and the
  rotation flag already forces a reviewed plan.
