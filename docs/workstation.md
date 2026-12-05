# Workstation: what exists outside the repo

**Names only; values live in the vault.** This page lists what the maintainer's PC and accounts hold that git does not,
what each thing is for, and where its setup is documented, so the setup can be rebuilt. It carries no account IDs,
project IDs, bucket names, URLs, ARNs or secret values, on purpose (the repo is public). `<placeholders>` stand for them.

## The `fleet` vault (PowerShell SecretManagement + SecretStore)

List the entry names with:

```powershell
pwsh -NoProfile -Command "Get-SecretInfo -Vault fleet | Select-Object -ExpandProperty Name"
```

The vault asks for its password first (it locks after 15 minutes: `Unlock-SecretStore`). The table below is built from
the docs and scripts, not from a live listing, because the vault was locked when this page was written: run the command
above and diff it against this table; a name missing from the table needs a purpose here, and a name missing from the
vault is something to recreate. Setup, generation commands and rotation: [secrets.md](secrets.md).

| Entry | Purpose | Documented in |
|---|---|---|
| `FLEET_WORKER_TOKEN`, `FLEET_ADMIN_TOKEN` | Local broker's worker and admin tokens (Compose, local runs) | [secrets.md](secrets.md), README quick start |
| `FLEET_WORKER_TOKEN_PREVIOUS`, `FLEET_ADMIN_TOKEN_PREVIOUS` | Exist only during a token rotation | [secrets.md](secrets.md) "Rotating broker tokens" |
| `FLEET_DB_PASSWORD` | Password of the local Compose Postgres | [secrets.md](secrets.md), ADR 0020 |
| `FLEET_WORKER_TOKEN_<NAME>` (for example `_PC`) | One named worker token per worker; the broker keeps only its hash | [secrets.md](secrets.md) "Named worker tokens", ADR 0029 |
| `FLEET_WORKER_TOKENS` | Legacy copy of the registry JSON; no longer read (ADR 0058: `scripts/registry.ps1` starts from the served version), may be stale | [infra/gcp/fleet/README.md](../infra/gcp/fleet/README.md) "Named worker tokens" |
| `FLEET_CLOUD_WORKER_TOKEN`, `FLEET_CLOUD_ADMIN_TOKEN` | The cloud broker's admin token, and its legacy single worker token (superseded by the named-token registry) | [infra/gcp/fleet/README.md](../infra/gcp/fleet/README.md) step 4 |
| `FLEET_CLOUDSQL_POSTGRES_PASSWORD` | Cloud SQL `postgres` password, used once by the bootstrap | same README, steps 5 and 6 |
| `TF_VAR_project_id`, `TF_VAR_alert_email`, `TF_VAR_billing_account` | Google Cloud project, alert address and billing account for Terraform | same README, step 2 |
| `TF_VAR_broker_google_sa_unique_id`, `TF_VAR_admin_principal_arn` | AWS role trust pin and the admin principal exempt from the bucket lock | [infra/aws/README.md](../infra/aws/README.md) |
| `FLEET_GRAFANA_OTLP_URL`, `FLEET_GRAFANA_INSTANCE_ID` | Grafana Cloud OTLP endpoint and instance ID (identifiers, not tokens) | [observability/alloy/README.md](../observability/alloy/README.md) |
| `FLEET_GRAFANA_TOKEN_BROKER`, `FLEET_GRAFANA_TOKEN_PC_ALLOY`, `FLEET_GRAFANA_TOKEN_PC_WORKER` | One write-only Grafana token per source, 90-day expiry | same, plus "Rotating the Grafana tokens" in the GCP README |
| `TF_VAR_grafana_otlp_endpoint`, `TF_VAR_grafana_instance_id` | The same two identifiers, for Terraform | GCP README, "Grafana Cloud export" |
| `HF_TOKEN` (if present) | Hugging Face downloads; an example in secrets.md, not required by any current step | [secrets.md](secrets.md) |

Beyond the vault: the age private key for sops sits in `%APPDATA%\sops\age\keys.txt`, with its backup in Bitwarden (below).

## AWS sign-in model: no access keys

The CLI never holds a long-lived key. The shape, with placeholders:

```ini
[profile fleet]                    # this project: browser sign-in, short-lived credentials auto-refreshed
login_session = <arn of the signed-in IAM user>
region = us-east-1

[profile <bridge>]                 # only if a role chain is needed (other projects use this)
credential_process = aws configure export-credentials --profile <login-profile> --format process

[profile <role-profile>]           # assumes a role with MFA, on top of the bridge
role_arn = <role arn>
source_profile = <bridge>
mfa_serial = <mfa device arn>
duration_seconds = 3600
```

This repo only needs `fleet`: `aws login --profile fleet`, then `$env:AWS_PROFILE = "fleet"` for Terraform and probes
([infra/aws/README.md](../infra/aws/README.md) "Sign in"). The bridge and role chain exist for other work on the same PC
and are not used by this repo's stacks. Google Cloud is the same idea: `gcloud auth login` and
`gcloud auth application-default login`, plus `gcloud auth application-default set-quota-project` (GCP README, steps 1-2).
GitHub: `gh auth login`. Credentials live in the CLI caches and Windows Credential Manager, never in files in the repo.

## Local GPU and containers

- **Ollama on the RX 9070** (AMD, ROCm), native on the host, not in Docker (ADR 0014: Docker Desktop has no AMD GPU path).
  Set `use_mmap=false` and an explicit `num_ctx` ([CLAUDE.md](../CLAUDE.md); the smoke runner's options are in
  `worker/src/fleet_worker/smoke.py`). Models are pulled by hand (`ollama pull <model>`). Containers reach it at
  `host.docker.internal:11434`.
- **Docker Compose locally**: `compose.yaml` (broker, Postgres, worker) and `compose.obs.yaml` (local Grafana LGTM
  stack); commands in the [README](../README.md) and [ADR 0014](adr/0014-container-images-and-compose.md).
- **Grafana Alloy** on the PC, a Windows service pointed at `observability/alloy/config.alloy` by
  `scripts/setup-alloy.ps1` (elevated); its token file lives under `%ProgramData%` (README in `observability/alloy`).

## The private Colab notebook

`notebooks/fleet-worker.ipynb` is committed clean (outputs stripped). The maintainer runs a private copy in their own
Colab account (private on purpose: ADR 0030, Q96 and Q99). Colab's Secrets panel (the key icon) holds two entries, both
with Notebook access on: `FLEET_WORKER_TOKEN` (the value of the `colab2` named token; `colab` was revoked in the 2026-11-29 drill) and `FLEET_BROKER_URL` (the
broker's base URL). The notebook reads them in memory and never prints them. Where the private copy sits in Drive is not
documented in the repo. Steps: [runbook.md](runbook.md) "A Colab run".

## Made by hand, not by Terraform

| Thing | What it is for | Where it is documented |
|---|---|---|
| Bitwarden account and the age-key Secure Note | Master copy of everything that would hurt to lose; the recovery path for sops | [secrets.md](secrets.md) "The master copy"; restore drill in [learning-log.md](learning-log.md) phase 0a (about 1 minute) |
| Google Cloud project, billing account and the first console budget of $20 | The account everything runs in; the first budget alert | [ADR 0019](adr/0019-public-broker-on-cloud-run.md); credits note in [decisions.md](decisions.md) |
| AWS account budget | Made in the console, then adopted into Terraform with an `import` block (`infra/aws/fleet/budget.tf`) | [learning-log.md](learning-log.md) phase 3, [ADR 0017](adr/0017-terraform-aws-layout-and-state.md) |
| Secret Manager secret versions (broker tokens, registry, Grafana token) | Terraform makes empty containers; values are added by hand so they never reach state | GCP README steps 4 and "Named worker tokens"; ADR 0021 |
| Cloud SQL `postgres` password and the IAM user's grant | One-time bootstrap, outside Terraform | GCP README steps 5 and 6; `scripts/bootstrap-cloudsql.ps1` |
| Grafana Cloud stack, its cloud access policies and tokens | Free telemetry destination; one write-only token per source | [ADR 0027](adr/0027-telemetry-destination.md); GCP README "Grafana Cloud export" |
| Colab Pro subscription (compute-unit balance) | Colab only runs the worker with a positive balance | [ADR 0030](adr/0030-colab-notebook-workers.md) |
| GitHub tag ruleset `worker-v*` (also a branch ruleset on the default branch) | Only admins create release tags; PRs and status checks guard `main` | ADR 0030, "Consequences" (the branch ruleset has no write-up: UNVERIFIED in the docs; read it with `gh api repos/<repo>/rulesets`) |
| Cloud Monitoring's notification service agent | Google creates it with the project's first Pub/Sub notification channel; Terraform only grants it publish on the flood topic. Nothing to make by hand, but it must exist before that grant | GCP README "Flood alert"; [ADR 0028](adr/0028-phase4-security-review.md) |

## Rebuild from scratch

In this order; each step links its source of truth.

1. **Accounts and recovery**: Bitwarden (passphrase and recovery code on paper), then GitHub, Google and AWS recovery
   codes ([secrets.md](secrets.md)). Restore the age key from Bitwarden to `%APPDATA%\sops\age\keys.txt`.
2. **PC tools**: git, `uv`, Docker Desktop, PowerShell 7 with SecretManagement and SecretStore, the AWS, `gcloud`,
   `gh`, `terraform`, `sops` and `age` CLIs, pre-commit (`pre-commit install`), Ollama with the RX 9070 driver stack.
3. **Clone and check**: `scripts/check.sh` should pass before anything else.
4. **Vault**: create the `fleet` vault and register it ([secrets.md](secrets.md)); regenerate the local tokens and
   `FLEET_DB_PASSWORD`; add the cloud entries from the table above as each step needs them. Run the quick start in the
   [README](../README.md) to prove the local stack.
5. **AWS**: `aws login --profile fleet`; apply `infra/aws/bootstrap`, then `infra/aws/fleet`
   ([infra/aws/README.md](../infra/aws/README.md); lost bootstrap state: its "If bootstrap's local state is lost").
6. **Google Cloud**: the GCP README in order, steps 1-9 (apply, tokens, password, grant, push image, apply by digest,
   smoke test), then named tokens, the kill switch, S3 mode and Grafana. Run both kill-switch drills afterwards
   ([runbook.md](runbook.md)).
7. **Grafana Cloud**: create the stack and the three token policies, fill the vault, turn on the broker export, run
   `scripts/setup-alloy.ps1` ([observability/alloy/README.md](../observability/alloy/README.md)).
8. **GitHub settings**: the tag ruleset (ADR 0030), the branch ruleset, secret scanning with push protection.
9. **Colab**: subscribe, copy the notebook to a private file, add the two Secrets, run it ([runbook.md](runbook.md)).
10. **Decisions and history**: [decisions.md](decisions.md), [ADRs](adr/README.md), [learning-log.md](learning-log.md).
