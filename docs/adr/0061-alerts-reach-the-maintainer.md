# 0061. Alerts reach the maintainer by email

**Status:** Accepted (maintainer, 2026-12-04, PR #118)
**Date:** 2026-12-04
**Builds on:** [0018](0018-observability-opentelemetry.md), [0024](0024-budget-kill-switch.md), [0026](0026-telemetry-signals.md),
[0027](0027-telemetry-destination.md).

## Context
A batch ran with the fastest worker absent and nobody was told: the Grafana rules had no contact point (their file said
so) and the Cloud Monitoring alerts covered only 4xx floods and kill switch IAM changes. Decided 2026-12-04 (Q17): email.

## Decision
- **Google Cloud** (`infra/gcp/fleet/alerting.tf`), all to the existing email channel (address: sensitive
  `TF_VAR_alert_email`): an uptime check on `/health`, a 5xx alert (more than 5 errors in a 5-minute window), Cloud SQL down
  (`database/up` below 1 for 5 minutes, or missing for 10) and Cloud SQL CPU above 80% for 15 minutes (on by default;
  `enable_cloudsql_cpu_alert = false` drops it).
- **Kill switch interaction.** The uptime check is authenticated (OIDC token of Google's monitoring service agent, which
  is granted `roles/run.invoker` on the broker) and accepts only 2xx. `/health` always answers 204, so any non-2xx is
  real: an outage, or the agent's own binding removed. Since the check signs as the agent, removing `allUsers` (by the
  kill switch or by hand) does not fail it; the IAM-change alert covers that. So the kill switch does not page as an
  outage; it announces itself (budget email or flood 4xx email, and the IAM-change email).
- **Grafana** (`observability/grafana/alerts.yaml`): an email contact point and default policy whose address is
  `${FLEET_ALERT_EMAIL}`, read from the environment, in `alerts-email.yaml`, mounted only by `compose.obs.email.yaml`
  (Grafana refuses an email contact point with no address, so the default stack carries none). The unclaimable-jobs rule now waits 15 minutes.
- **Grafana Cloud contact point is a console step**, not Terraform: provisioning alerting through the API needs a service
  account token with alerting write access, a credential unlike the write-only telemetry tokens of ADR 0027. One contact
  point is a one-off, so the extra standing credential is not worth it.
- **Not built (no metric).** The broker has no heartbeat metric and no 5xx counter in its telemetry (only `fleet.http.busy`
  for 503s and `fleet.http.limited`), so "no worker heartbeat during a batch" and a Grafana 5xx rule are not invented. The
  5xx alert uses Cloud Run's own `request_count`. Follow-up: a heartbeat-age gauge in `telemetry.py`.

## Consequences
Cost (Google's observability pricing examples, https://cloud.google.com/stackdriver/observability-pricing-examples, read
2026-12-03): alerting is $0.35 per metric reference per month plus $0.50 per million points returned; uptime checks are
$0.30 per 1,000 executions with 1M free a month. Our 6 conditions come to about $2.25 a month; the uptime check about $0
(one check at 5 minutes is roughly 9,000 executions a month per region). Budgets count spend net of credits
(https://docs.cloud.google.com/billing/docs/how-to/budgets), so alert costs only show against the $20 budget after the
welcome credit ends 2026-12-25. Local Grafana has no SMTP, so
its email only sends where one is configured. Nothing was applied; the first apply verifies the filters.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One email channel for all Cloud alerts | Separate channel per severity | No paging tiers; a CPU warning looks like an outage | A second person or phone paging exists |
| Authenticated uptime check, 2xx only; Google's monitoring agent may invoke the broker | Accept 403 as alive | A small IAM widening: one more invoker on the broker (the broker still checks its bearer token everywhere but `/health`). The agent is `service-<n>@gcp-sa-monitoring-notification` (source: Tenable TRA-2026-05, read 2026-12-03; [NEEDS VERIFICATION] until the first apply). Anyone allowed to create uptime checks in the project can reach the broker as that agent; only `/health` skips the bearer token, so the impact is low | Google documents a different agent, or the check needs no invoker |
| Email contact point in an opt-in file | Always mounted with `${FLEET_ALERT_EMAIL:-}` | Local email needs a second `-f` flag | Grafana tolerates an empty address |
| Grafana Cloud contact point by hand | Terraform grafana provider with an alerting-write token | Not reproducible from the repo | More than one contact point or a team |
| 5xx from Cloud Run metrics | New broker counter | Only Cloud Run-visible errors, no per-route split | We want 5xx by route |
| Unclaimable waits 15 minutes | Keep 10 | A stranded job is noticed 5 minutes later | A batch is lost to it |

## Alternatives considered
Slack or push notifications (more setup, no mail needed yet); alerting from the worker side (no cloud credentials there, by design).
