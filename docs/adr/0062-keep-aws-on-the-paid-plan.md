# 0062. Keep AWS: upgrade to the paid plan in early January 2027, with a $5 budget alarm

**Status:** Accepted (maintainer chose option a on 2026-12-04, Q14; approved this text on 2026-12-04, PR #119)
**Date:** 2026-12-04

## Context
The AWS free plan closes about late January 2027; the upgrade decision is due by 2027-01-15. If the account closes, the
AWS side goes with it, and that side holds three things the rest of the fleet depends on:
- the S3 remote state of every remote stack (`backend "s3"` in `infra/aws/fleet`, `infra/gcp/fleet`, `infra/gcp/gke`,
  `infra/homelab`);
- the results bucket (content-addressed results, presigned URLs for the workers, ADR 0017);
- the broker's federated S3 access (Cloud Run to AWS by workload identity federation, no stored keys; the project's
  main cross-cloud learning goal).

## Decision
Upgrade the account to the paid plan in the first week of January 2027, and add a second AWS budget of $5 a month
(`aws_budgets_budget.paid_plan_guard` in `infra/aws/fleet/budget.tf`; alerts on actual and forecast spend to the
existing sensitive `alert_email` variable, so no address is committed). Until the upgrade, back up every state file
before each apply and weekly (`scripts/backup-tf-state.ps1`, runbook "Back up the Terraform state").

## Napkin math (this scale; prices are us-east-1 list prices as I know them, check before relying on them)
- Terraform state: four stacks, tens of KB each. Storage under $0.0001/month; a few hundred requests a month, under
  $0.01.
- Results: assume 10,000 results of about 5 KB (descriptions and scene tables are text) = 50 MB. S3 Standard is about
  $0.023/GB-month: $0.001/month. Requests: 10,000 PUT ($0.005 per 1,000) + 30,000 GET ($0.0004 per 1,000) = about $0.06.
- Footage inputs under `inputs/footage/` expire after 14 days (ADR 0039). If 50 GB of cuts sat there for a full month
  that would be about $1.15; with the 14-day expiry, under $1. The size of a real batch is an assumption
  [NEEDS VERIFICATION against the learning log numbers of the first real run].
- Egress to the maintainer's own backends: the first 100 GB/month is free; the workers upload and download well below it.
- Total: roughly $0.10 to $1.50 a month. $5 is about 3x the high estimate: it catches a mistake (a public listing loop,
  an unexpired footage prefix, a forgotten resource) without being noisy. The existing $30 monthly budget stays.

## Consequences
- Nothing is rebuilt; the state, the bucket and the role keep working.
- A real, if tiny, bill starts, and AWS can charge for something forgotten. The $5 alarm and the $30 budget are the
  tripwires; the Google kill switch (ADR 0024) does not cover AWS.
- The state backup script and the weekly habit stay until the account is settled on the paid plan.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| a. Paid plan with a $5 alarm | b. Move state and results to GCS | A small recurring bill and a second thing that can charge us | The monthly bill passes $5 twice, or AWS changes its free allowances |
| Keep Cloud Run to AWS federation (OIDC, no keys) | Drop to one cloud | The simplicity of a single provider | The federation breaks and cannot be fixed cheaply |
| $5 usage budget plus the existing $30 one | Only the $30 one | One more alert email | The alarm fires for a known cause: raise it knowingly, not silently |
| Upgrade in early January | Wait for the deadline | A few weeks of paid plan | Never: a late decision risks the account closing with the state in it |

## Alternatives considered
- **b. Everything to GCS** (state, results, a Google-side signer): free inside the credits and one provider, but it ends
  the AWS side the maintainer set out to learn (S3, IAM, OIDC federation, the exam material). Rejected for that reason,
  not for cost.
- **Let the account close and recreate later:** loses the state bucket; rejected.

## January checklist
- [ ] By 2026-12-25: GCP welcome credit ends (kill switch re-drill, see the runbook).
- [ ] Before each apply until settled: `backup-tf-state.ps1` (weekly otherwise). Keep one backup off this PC.
- [ ] First week of January 2027: upgrade the account; note the date and plan name in the learning log.
- [ ] Same day: `terraform plan` in `infra/aws/fleet` with the vault-held `alert_email`, have it reviewed (`infra-reviewer`
      and the maintainer), then apply to create the $5 budget. Check the notification subscription email.
- [ ] Confirm the 14-day footage expiry and the broker role still work: `fleet` smoke job from Cloud Run, one presigned
      upload.
- [ ] By 2027-01-15: mark this ADR Accepted (or supersede it). Check Billing, Cost Explorer, after one week and one month.
