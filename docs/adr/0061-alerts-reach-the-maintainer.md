# 0061. Alerts reach the maintainer by email

**Status:** Proposed
**Date:** 2026-12-04
**Builds on:** [0018](0018-observability-opentelemetry.md), [0024](0024-budget-kill-switch.md), [0026](0026-telemetry-signals.md),
[0027](0027-telemetry-destination.md).

## Context
A batch ran with the fastest worker absent and nobody was told: the Grafana rules had no contact point (their file said
so) and the Cloud Monitoring alerts covered only 4xx floods and kill switch IAM changes. Decided 2026-12-04 (Q17): email.

## Decision
- **Google Cloud** (`infra/gcp/fleet/alerting.tf`), all to the existing email channel (address: sensitive
  `TF_VAR_alert_email`): an uptime check on `/health`, a 5xx-rate alert (above 0.1/s for 5 minutes), Cloud SQL down
  (`database/up` below 1 for 5 minutes) and Cloud SQL CPU above 80% for 15 minutes.
- **Kill switch interaction.** When the switch fires, `/health` answers Google's 403. The uptime check accepts 2xx and 403,
  so it only fails on a timeout or 5xx; the switch announces itself (4xx flood email, IAM-change email).
- **Grafana** (`observability/grafana/alerts.yaml`): an email contact point and default policy whose address is
  `${FLEET_ALERT_EMAIL}`, read from the environment. The unclaimable-jobs rule now waits 15 minutes.
- **Grafana Cloud contact point is a console step**, not Terraform: provisioning alerting through the API needs a service
  account token with alerting write access, a credential unlike the write-only telemetry tokens of ADR 0027. One contact
  point is a one-off, so the extra standing credential is not worth it.
- **Not built (no metric).** The broker has no heartbeat metric and no 5xx counter in its telemetry (only `fleet.http.busy`
  for 503s and `fleet.http.limited`), so "no worker heartbeat during a batch" and a Grafana 5xx rule are not invented. The
  5xx alert uses Cloud Run's own `request_count`. Follow-up: a heartbeat-age gauge in `telemetry.py`.

## Consequences
Cost UNVERIFIED: four new policy conditions and an uptime check may bill (see monitoring.tf). Local Grafana has no SMTP, so
its email only sends where one is configured. Nothing was applied; the first apply verifies the filters.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One email channel for all Cloud alerts | Separate channel per severity | No paging tiers; a CPU warning looks like an outage | A second person or phone paging exists |
| Uptime check accepts 403 | Fail on any non-2xx | A real IAM misconfiguration that returns 403 is not caught here (the `broker_is_public` check covers it at plan time) | The switch gets its own state signal |
| Grafana Cloud contact point by hand | Terraform grafana provider with an alerting-write token | Not reproducible from the repo | More than one contact point or a team |
| 5xx from Cloud Run metrics | New broker counter | Only Cloud Run-visible errors, no per-route split | We want 5xx by route |
| Unclaimable waits 15 minutes | Keep 10 | A stranded job is noticed 5 minutes later | A batch is lost to it |

## Alternatives considered
Slack or push notifications (more setup, no mail needed yet); alerting from the worker side (no cloud credentials there, by design).
