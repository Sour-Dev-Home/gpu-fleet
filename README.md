# gpu-fleet

A pull-based GPU job fleet. A small broker on Cloud Run hands out leased jobs and presigned S3 URLs; the same worker
runs unchanged on a local GPU, in a Colab notebook, on homelab VMs, on Cloud Run Jobs and on Kubernetes. Coordination goes
through S3; no worker holds a cloud key. First workload: cutscene audio descriptions for the Metaphor: ReFantazio
accessibility mod ([#1013](https://github.com/Sour-Dev-Home/metaphor-accessibility/issues/1013),
[#1025](https://github.com/Sour-Dev-Home/metaphor-accessibility/issues/1025)). A learning project, built phase by phase.

```mermaid
flowchart LR
  admin["fleet-enqueue (admin token)"] -->|add jobs| broker
  subgraph gcp["Google Cloud"]
    broker["Broker (Cloud Run)"] --- sql[("Cloud SQL Postgres")]
    ks["Kill switch (private Cloud Run)"] -. removes public access .-> broker
  end
  broker -->|"web identity federation, presigned URLs"| s3[("S3 inputs and results")]
  pc["Local GPU worker (Ollama)"] -->|"lease, heartbeat, complete (named token)"| broker
  colab["Colab T4 worker"] -->|"lease, heartbeat, complete (named token)"| broker
  pc & colab -->|"GET input, PUT result (presigned)"| s3
  budget["Budget and 4xx alert"] --> ks
  broker -->|OTLP| graf["Grafana Cloud Free"]
```

## Cost as a design input

Compute is $0 by choice: a local GPU, free or already-paid notebooks, Google Cloud credits; AWS is S3 only
([decisions](docs/decisions.md), [ADR 0002](docs/adr/0002-pull-based-broker.md)). The numbers that shaped it:

- Cloud SQL is the one steady cost, about **$9 a month** (db-f1-micro $7.30 + 10 GB $1.70), covered by credits:
  [ADR 0021](docs/adr/0021-cloud-run-and-cloud-sql-deployment.md).
- A hard cap: a **$20 gross-spend budget** trips a kill switch that removes public access, and a 4xx-flood alert trips
  it within minutes; both were fired for real: [ADR 0024](docs/adr/0024-budget-kill-switch.md).
- Telemetry costs nothing: Grafana Cloud Free, plus a once-a-minute Scheduler flush of **43,200 requests a month**
  against Cloud Run's 2M free: [ADR 0027](docs/adr/0027-telemetry-destination.md).
- A Colab T4 burns about **1.87 compute units an hour**, so a 12 h session is about 22 of a 600-unit balance:
  [ADR 0030](docs/adr/0030-colab-notebook-workers.md).

## What runs today, and what is planned

Live: the broker on Cloud Run with Cloud SQL, S3 in Terraform, the kill switch, Grafana Cloud telemetry, named worker
tokens, and a Colab worker (the first real run is documented in PR #58). Built since: a Cloud Run job backend (CPU
first), Kubernetes workers scaled by KEDA, Ansible roles for two homelab VMs, a progress view, and the Metaphor
pipeline: pass 1 footage jobs, pass 2 (v8, descriptions written by Sonnet through Claude Code, ADR 0104 and 0106), a
local review app and an export the mod can read (ADR 0113). Chapter 1 was exported under pass 2 v7; its v8 re-run is
written and waits for review before the next export. Planned: Cloud Run
GPU workers (waiting for L4 quota), the full Metaphor run, and volunteer mode. See [docs/phases.md](docs/phases.md).

## How to verify this project

- [docs/evidence.md](docs/evidence.md): each claim with its proof, the date it was last checked and one command to re-check it.
- [docs/runbook.md](docs/runbook.md): every operation (kill switch, token revocation, rollback, a Colab run) with its last drill.
- [docs/workstation.md](docs/workstation.md): what lives outside the repo (vault entry names, hand-made cloud pieces) and how to rebuild.
- [docs/architecture.md](docs/architecture.md): the trust-boundary diagram: zones, data classes per crossing, how each crossing is authenticated.
- [docs/decisions.md](docs/decisions.md): the choices by theme; the [ADRs](docs/adr/README.md) hold the detail.
- [docs/learning-log.md](docs/learning-log.md): what each phase built, with numbers; [docs/security.md](docs/security.md): threat model and backlog.
- `scripts/check.sh` runs the same checks as CI (pre-commit, every test suite).

## Run it locally

A PostgreSQL job store ([ADR 0020](docs/adr/0020-postgres-job-store.md)), a broker and a worker in Docker Compose
([ADR 0014](docs/adr/0014-container-images-and-compose.md)). The tokens and the database password
(`FLEET_DB_PASSWORD`, generate it once: docs/secrets.md) come from the local `fleet` vault as environment variables for
that one command ([docs/secrets.md](docs/secrets.md)). Compose refuses to run without them. In PowerShell:

```powershell
# the broker image installs with uv sync --frozen: check its lock is current first
uv lock --check --directory broker
# broker on 127.0.0.1:8000 and one echo worker (Ctrl+C stops them)
./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN,FLEET_ADMIN_TOKEN,FLEET_DB_PASSWORD -- docker compose up --build
# in a second terminal: add 20 demo jobs for the echo runner, then stop the stack (volumes are kept)
./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN,FLEET_ADMIN_TOKEN,FLEET_DB_PASSWORD -- docker compose run --rm broker fleet-enqueue --demo 20 --data-class open
./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN,FLEET_ADMIN_TOKEN,FLEET_DB_PASSWORD -- docker compose down
```

- Jobs must match the runner: `echo` implements `echo-v1` with model `echo` (`fleet-enqueue`'s defaults), `smoke`
  implements `smoke-v1` with the models the model server has. A job no running worker can run stays queued (ADR 0015).
  `--data-class` (required, no default) says who may see a job's input; `FLEET_WORKER_CLEARANCE` (required) says what the
  worker token may lease.
- `$env:FLEET_RUNNER = 'smoke'` before `up` sends one tiny prompt per job to native Ollama on the host
  (`FLEET_MODEL_URL`); enqueue its jobs with `--prompt-version smoke-v1` (`--model`, default `qwen3:8b`).
- More workers: `--scale worker=3`. Results are in the `results` volume, named by their result key.
