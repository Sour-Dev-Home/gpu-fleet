# Learning log

One entry per phase: what I built, what surprised me, the numbers.

## Phase 0a: secrets (2026-11-25)
**Built:** Bitwarden account (passphrase and two-factor recovery code on paper), the age key backed up as a Secure
Note, a test token in the `fleet` vault run through `with-secrets.ps1`, a sops file encrypted and decrypted, and a
restore drill: decrypting with the key pasted from Bitwarden while the on-disk key was hidden.

**Learned:**
- Secret tiers, in order of preference: no secret (log in, roles, federation), local vault, sops-encrypted file.
  For a script on this PC, `gcloud auth application-default login` beats any API key.
- sops is envelope encryption, like KMS: a data key encrypts the values and is wrapped once per recipient, so
  adding a recipient re-wraps one small key instead of re-encrypting the file.
- A leak is fixed by revoking at the source first; rewriting history comes second (forks and scrapers already
  have it).
- A backup only counts once it has been restored from.

**Surprises:**
- On Windows, sops matches `path_regex` against a backslash path, so the `/`-only rule in `.sops.yaml` never
  matched (fixed in #7).
- The winget install of sops didn't add it to PATH.
- Dependabot fails on ecosystems with no manifest yet (#5, which also pinned CI actions by SHA).

**Numbers:** cost $0. Restore time from Bitwarden: about 1 minute.

## Phase 0: worker skeleton and job protocol (2026-11-25)
**Built:** the `fleet-worker` package (uv, src layout, Python >= 3.11), tested in CI on 3.11 with a locked
lockfile. Three pieces written by me:
- `result_key()`, a content address over a JSON list of input hash, model and prompt version (#9).
- `Lease.needs_renewal()`, which renews once 2/3 of the TTL has passed (#10).
- `Worker.process()`, which reuses a stored result or runs the job, stores it, then completes (#11).

**Learned:**
- Leases are rented, not owned: if heartbeats stop, the lease expires and the job goes back in the queue.
  This is the SQS visibility timeout.
- Delivery is at-least-once (SQS standard), so jobs must be idempotent. Content-addressed results make
  a duplicate run a harmless overwrite and a crash after the upload cheap to repair.
- The order of steps is the error handling: store before complete, like "delete the SQS message only
  after processing".
- The broker sends durations, not deadlines, and the worker times them with `time.monotonic()`, so clock
  skew and clock jumps don't matter.
- Plain concatenation collides (`"ab"+"c"` equals `"a"+"bc"`).
- Passing `now` in makes time logic testable without `sleep()`.
- A test only counts once it has been seen failing: I broke the code on purpose to check the tests caught it.

**Surprises:**
- Moving `2 / 3` into a constant changes the floating-point arithmetic. It still came out exact for the
  TTLs the tests use.
- ruff's 88-character limit wraps inline comments on annotations awkwardly.

**Numbers:** cost $0. 17 tests, run in 0.02 s; CI takes about 1 min.

## Phase 1: broker API locally (2026-11-25)

**Built:**
- A SQLite job store with a one-statement atomic claim, idempotent enqueue, heartbeats, lazy expiry, dead
  letters after 3 attempts, and an idempotent complete (#13, #14).
- A FastAPI broker (`/jobs`, `/lease`, `/heartbeat`, `/complete`), the worker's HTTP client, and end-to-end
  tests running the worker against the real API in process (#15).
- `Worker.run()`: short polling with exponential backoff and full jitter, output validation, and mapping
  transport errors and 5xx to "retry later" (#17).
- Security pass 1: separate admin and worker tokens, strict request models, no public API docs, workers
  refusing plain HTTP, and the remaining items gated by phase in docs/security.md (#18).
- An optional context hash in the result key for Metaphor pass 2, plus add-only schema migrations (#19).
- ADRs 0001-0012.

**Learned:**
- The atomic claim: a separate `SELECT` then `UPDATE` lets two workers take the same job (a check-then-act
  race). One `UPDATE ... WHERE job_id = (SELECT ... LIMIT 1) RETURNING` can't. SQS does the same, with its
  visibility timeout as the lease and the receipt handle as the token.
- The token decides who can finish a job: a stale worker's `/complete` gets 409, and its duplicate work does
  no harm because the content-addressed store just overwrites identical bytes.
- Full jitter stops a thundering herd: without it, every worker retries at the same instant after an outage.
- Long polling would break Cloud Run's free tier (billed per second of request time). Short polling with backoff
  costs about nothing when idle. SQS long polling is cheaper only because SQS bills per request.
- Least privilege: role tokens now, per-worker tokens when strangers join. A security fix is due before the
  threat becomes real, or now if it's cheap now and painful to retrofit (`job_class` before phase 3).
- Expand-only migrations: add a nullable column and old rows keep working. Postgres 11+ does this without
  rewriting the table.
- Only append the new key field when it's present, so old cache keys stay valid without a version prefix.
- Mutation testing caught real gaps: `<` versus `<=` in the dead-letter check, a reset the test didn't prove,
  and an over-strict name pattern that blocked real Ollama tags.

**Surprises:**
- `hmac.compare_digest` raises on non-ASCII `str`, so a junk header gave 500 instead of 401.
- `"²".isdigit()` is True in Python.
- Stamping `received_at` when the reply arrives errs the unsafe way by a round trip; stamp it before sending.
- sops on Windows matches creation rules against backslash paths.

**Numbers:** cost $0. Worker 49 tests, broker 53, each suite under 4 s; 8 threads racing 8 claims never
shared a job. Security pass 1: 0 exploitable today, 12 findings (6 fixed, the rest gated by phase).

## Phase 2: containers and Compose (2026-11-25)

**Built:** worker and broker images (`python:3.11-slim` pinned by digest, uv multi-stage, uid 10001, the model
server outside the image), `compose.yaml` (broker on 127.0.0.1 only, tokens required), a background heartbeat,
the `smoke` runner against Ollama on the GPU, `fleet-enqueue`, CI image builds, Dependabot digest-only bumps,
and `scripts/fleet-demo.ps1` for timed runs. ADRs 0014 (with an amendment) and 0016.

**Learned:**
- Content addressing has one rule: everything that changes the bytes is in the key, or forced to agree with
  it. Two bugs broke it: the smoke prompt used the job ID (not in the key), and the echo runner could store
  fake text under smoke keys (cache poisoning). Runners now own their prompt version, and a mismatch stops
  the worker.
- Two good decisions can combine into a bad one: "restart crashed workers" plus "stop on misconfiguration"
  made a crash loop that dead-lettered every mismatched job. Workers use `restart: "no"` until ADR 0015's
  capability filter keeps such jobs from being leased at all.
- The lease TTL is SQS's visibility timeout; dead letters after N attempts are SQS's `maxReceiveCount`.
- Busy is retryable, broken is not: SQLite's BUSY becomes a 503 with `Retry-After`, LOCKED stays a 500.
  AWS SDKs retry throttling with backoff and jitter the same way, and never retry a validation error.
- Bound every number from a header: `float("inf")` crashed `time.sleep`.
- Measure before trusting a diagnosis: timing the failures showed 5-7 s timeouts, not instant refusals, and an
  end-to-end run found the bigger bug (a connection closed on another thread) that the store-level repro
  could not show.
- Image hygiene: non-root user, digest pins (exact bytes, not a movable tag), no 5 GB model in the image.

**Surprises:**
- FastAPI runs a sync `yield` dependency's setup and teardown on different pool threads.
- Git reads path arguments as patterns: an untracked `f[a].py` unstaged a staged `fa.py`.
- A PowerShell function returns everything it prints, so build logs landed in the summary table.
- `pre-commit run --all-files` means all *tracked* files.

**Numbers:** cost $0. Worker image 194 MB, broker 212 MB. Demo, 20 jobs each: echo x1 2.5 s, smoke x1 on the
RX 9070 3.9 s, smoke x3 2.5 s (16-token jobs, so the run measures polling, not the GPU). Before the thread fix
18 of 500 enqueues failed; after, 0 of 500. Stress repro: 3-9 lock errors per run in rollback mode, 0-1 in WAL.
Tests: broker 82, worker 86, scripts 20. Checkpoint: 2 of 4 answered with help.

## Phase 3: data class in the claim; Terraform for AWS (2026-11-25)

**Built:** ADR 0015's data class, clearance and capabilities in the atomic lease claim. Two Terraform stacks:
`bootstrap` (local state) creates the versioned, TLS-1.2-only state bucket; `fleet` keeps its state there with
`use_lockfile`, creates the results bucket through a `private-bucket` module, and adopts the console budget by
import. CI adds tflint (checksum-verified download); Dependabot gets a terraform entry. ADRs 0017 and 0018
(observability, planned as phase 3b).

**Learned:**
- State is Terraform's memory. Lose it and Terraform recreates everything; `import` adopts what exists.
  The state bucket can't come from the stack that stores state in it, so a bootstrap stack breaks the loop.
- Without a lock, two applies both read state N and the second write erases the first: a lost update, the
  same race the broker's atomic claim prevents. `use_lockfile` makes the second run wait or fail.
- Read the plan, not the code: every diff line needs a reason before apply. The import showed `1 to change`;
  one part was real (`billing_view_arn -> null`), three blocks only looked changed because a sensitive value
  hides them. Comparing `before == after` in `terraform show -json`, printing no values, told them apart.
- Explicit Deny beats any Allow, so the bucket policy can deny `Principal: *` over plain HTTP and old TLS,
  admin included.
- `sensitive = true` hides values in output only; plan files and state store them in plain text.
- `plan -out` then `apply tfplan` makes the reviewed plan the applied plan.
- Modules make settings that can't drift: callers choose a name and versioning, never public access.

**Surprises:**
- `aws login` credentials work directly with the Terraform AWS provider.
- PowerShell splits `-out=tfplan.x` at the dot: quote such arguments.
- Generated import config copies computed attributes (`arn`, `id`, `name_prefix`) and fails its first plan.
- A plan shows an unset nested number as `days = 0`; the provider leaves it out of the API call.
- trivy ignores attach to the resource a finding belongs to (the KMS one sits on the encryption resource).
- tflint's first run found a module without `required_version`, which `validate` can't see.

**Numbers:** 2 stacks, 17 managed resources: 8 bootstrap, 8 fleet, and 1 imported budget. Cost: a few
cents a month of S3 storage and requests, within credits. Final plan: "No changes." Tests: broker 125,
worker 94, scripts 21. Checkpoint: 2 of 4 right, 1 partly, 1 explained.

## Phase 3b: observability with OpenTelemetry (2026-11-25)

**Built:** ADR 0018 in five PRs (#32-#36). JSON logs on stdout with Cloud Logging field names and an extras
allowlist; broker metrics (queue gauges read from the database, completion and lease counters, a turnaround
histogram with 900 s as a bucket edge); traces across worker and broker joined by W3C `traceparent`; the
`grafana/otel-lgtm` stack as the override file `compose.obs.yaml`, with logs also sent over OTLP to Loki; and a
provisioned Fleet dashboard, two alerts (dead letters; oldest queued job over 10 minutes) and the SLO (95% done
within 15 minutes) as code. A security review hardened telemetry: no peer IPs or user agents on spans,
exception type only, `traceparent` honoured only with the worker token, plain-http export only to loopback
unless opted in, uvicorn's access log off.

**Learned:**
- Metrics are sampled snapshots, traces record each event. 20 echo jobs finished between two 15 s exports,
  so the graph jumped from queued to done while Tempo showed every job to the millisecond.
- Gauges describing shared state take `max` across instances; counters of separate events take `sum`. A
  broker restart left two instances' series and `sum` showed "done 45" for 25 jobs.
- Zero and missing are different signals. The age gauge reports 0 for an empty queue, so no data means the
  broker went quiet, and the stuck alert fires on it.
- An SLO over finished jobs can't see jobs that never finish; an age alert covers that gap.
- Cardinality: `job_id` goes on spans and logs, never on a metric label.
- Dashboards as code: provisioned read-only, reviewed in PRs, and a drift test catches renamed metrics.

**Surprises:**
- The live run found what 283 tests missed: httpx logged every request URL (presigned URLs are
  credentials), gauges for emptied states went stale, and OTel's log handler exported every extra field.
- `grafana/otel-lgtm` enables anonymous Admin by default; loopback-only isn't enough when any web page in
  the browser can reach 127.0.0.1.
- `TestClient` runs the app in-process, so the worker's current span leaked into the broker through
  contextvars and a mutant survived until the test ran the broker in a separate context.
- Sampler-time scrubbing can't work: attributes are set after the span starts, so scrubbing moved to the
  exporter.
- FastAPI depends on `opentelemetry-api` on its own; the [otel] extra is what adds the SDK.

**Numbers:** 5 PRs, about one day. Local stack: lgtm image 3.8 GB, broker 232 MB, worker 213 MB. Live check:
SLO 1.0 over 25 echo jobs; dead-letter alert fired on its first evaluation; queue-stuck went pending at
600 s and firing 2 minutes later. Cost $0 (all local). Tests: broker 152, worker 107, scripts 32. Checkpoint:
explained all four, then 2 of 3 on the recap (missed: no data means the broker stopped, not an empty queue).

## Phase 4: milestones so far (the full entry comes at the end of the phase)

- **2026-11-25: broker live on Google Cloud.** Cloud Run (broker + Cloud SQL Auth Proxy sidecar, passwordless IAM
  database login) on Cloud SQL Postgres 18, all in Terraform with the state in S3; two reviewed applies (26 + 2
  resources); smoke test 401 without a token, 204 with one, about 0.3 s a lease. ADR 0021.
- **2026-11-26: budget kill switch built, deployed and drilled.** A $20 gross-spend budget publishes to Pub/Sub,
  which pushes (OIDC) to a private Cloud Run service that removes public access from the broker through a
  two-permission custom role bound on that one service; every IAM change it makes emails an audit-log alert. The
  drill fired it end to end in about 2 minutes (403 at the edge, the alert email) and a reviewed `terraform apply`
  restored service. 14 resources, about $0 a month. ADR 0024.
- **2026-11-26: a job across both clouds, no stored keys.** The Cloud Run broker federates to AWS (Google ID token
  → STS, trust pinned to its service account's unique ID) and signs presigned S3 URLs; S3 measured enforcing the
  signed length, SHA-256 and no-overwrite (403 / 400 / 412). The real worker package on the maintainer's PC leased
  from Cloud Run, downloaded and verified the input from S3, uploaded the result, and completed: lease to done in
  about 1.4 s, cold start included. ADR 0025.
  - Lesson: the first attempt sat silent because the test job named model `qwen3:8b` while the echo runner
    declares `echo`. The broker correctly skipped it (ADR 0015) and nothing made that visible; step 6 adds a
    "queued but unclaimable" signal and a worker startup line stating its declaration.

## Phase 4: the broker on Google Cloud, federated to AWS, watched and hardened (2026-11-26)

Federation was planned for phase 6 and moved into phase 4 (ADR 0025): the broker needed to sign S3 URLs the day it
went live, and doing it keyless was the whole point.

**Built:** ADRs 0019-0028. The broker on Cloud Run with a Cloud SQL Auth Proxy sidecar and passwordless IAM database
login (0021). Web identity federation from Google to AWS, presigned S3 URLs for inputs and results, and `/complete`
HEADing the stored object (0025). The budget kill switch, a private Cloud Run service that removes public access at 100%
of $20 gross (0024). Telemetry: an unclaimable-jobs gauge, a cancel endpoint, a worker start line and install ID (0026),
then Grafana Cloud Free over OTLP with one write-only token per source and a Scheduler-driven flush each minute (0027).
A security review that added a flood alert on the same switch and a data-plane lock on the results bucket (0028).

**Learned:**
- Federation is a claim check, not a key. AWS trusts Google's signature, and the role pins who (`sub` = the service
  account's unique ID) and for what (`oaud`). A leaked token is useless after an hour and to anyone else.
- A kill switch that only reacts to spend is slow: budget data lags by hours, and Cloud Run bills the 4xx a flood sends. A
  second trigger on the request rate closes that gap; the budget stays as the backstop.
- "Removed" is not "enforced". The policy change was logged in 2 s and reached the edge about 90 s later. Measure the
  moment that matters to the attacker, not the one in your log.
- Request-based billing starves background work. An SDK exporter on a timer has no CPU between requests, so a
  Scheduler call each minute (43,200 requests a month, inside the 2M free) does the flush instead of paying for
  always-on CPU.
- Defence in depth on the bucket: IAM allows say what a role may do; an explicit Deny with `ArnNotLike` says that nobody
  else may, so a future over-broad identity in the account still cannot read the data.

**Surprises:**
- The first cross-cloud job sat silent: its model was `qwen3:8b`, the runner declared `echo`, and the broker rightly
  skipped it. That is why the unclaimable gauge exists.
- A bodyless POST probe got Google's 411 before any IAM check, which hid the 403 in the first drill. Probe with a GET.
- Grafana's exporter needs `Authorization=Basic%20<base64>`; a literal space splits the header.
- A sensitive Terraform variable inside Cloud Run's env makes every env entry unreviewable in plans, so the two
  identifiers moved into Secret Manager versions.

**Numbers:** a job across both clouds, lease to done, in about 1.4 s with a cold start. Budget drill (real billing
notification): published 19:34:21 UTC, fired 19:34:54, 403 at the edge 19:36:39, restored by a reviewed apply (1 added),
404 again at 19:41:21; the Scheduler flushes returned 204 throughout. Flood drill: fake incident about 20:57:00, `/alert`
200 at 20:57:02, `allUsers` gone from the policy 20:58:17, edge 403 at 20:58:31. Cost about $0 a month beyond Cloud SQL
(about $9): Secret Manager adds about $0.06 a month for 7 active versions against 6 free.

**Checkpoint (passed 2026-11-26):** four questions: how the OIDC token becomes an identity proof at STS; why the signed
SHA-256 makes S3 refuse a different file; why the budget path stays next to the flood alert; and request- vs
instance-based billing at 50 req/s (about 130M requests a month, about $52 in request fees alone). One was re-taught: a
leaked token making valid 200s is caught by the budget path, not the 4xx alert.

## Phase 5: Colab notebook workers, named tokens, a live revocation drill (2026-11-29)

**Built:** ADRs 0029-0032. Named worker tokens: a registry of SHA-256 hashes, one clearance per token, `token=<name>`
in telemetry, revocable per device; the health route moved to `/health` (0029). The Colab notebook worker: Colab Pro
with a unit balance only, attended batches, a release wheel built and attested by CI and pinned by hash, dependencies
and Ollama pinned by hash, `--idle-exit` and `--stop-claiming-after` (0030). `fleet-enqueue --upload-inputs`: inputs
in S3 before any job is registered (0031). `scripts/tf-fleet.ps1`, the one place the live stack's flags live (0032).
Releases `worker-v0.0.1` and `worker-v0.0.2`; the reviewer docs (evidence, runbook, workstation).

**Learned:**
- Colab bills the connected runtime, not the worker. The idle exit worked on the first run, but on its own it saved
  almost nothing; the notebook now releases the runtime when the worker exits.
- Cloud Run resolves a secret environment variable when an instance starts. Adding a registry version changed nothing
  until the revision rolled, and without the roll, instances would have disagreed about the token for as long as they
  lived. Revocation is "version plus roll", and it took 16 s.
- A drill tests one thing. Colab had no GPU free, so the `colab` token ran from a second worker on the PC: the token,
  not the platform, was under test.
- Unit tests stop at the edges they fake. The S3 fake hid that boto3 cannot read `aws login` sessions without
  `botocore[crt]`; the first real run with real credentials found it.

**Surprises:**
- The first Colab run leased jobs whose inputs did not exist (the demo registered jobs without uploading), which is
  where `--upload-inputs` came from.
- A plan without the two live flags showed 8 resources to destroy, the telemetry secrets among them; plan review caught
  it, and the flags now live in one wrapper.
- `gcloud run services update` with no change is refused, so the documented revision roll needed a harmless change.
- "No backend with GPU available": a paid Colab plan does not guarantee a T4.

**Numbers:** Colab T4 smoke test: Ollama install 27 s, model pull 37 s, 37.7 tokens/s once loaded, 6.8 GB VRAM; about
1.87 units an hour (600 units, about 320 T4-hours). First Colab run: 5 jobs from the public broker to S3, about 1.5-3 s
each warm; a restarted session's leases expired after about 2.5 minutes and the jobs finished, none lost; idle exit at
15m07s. Revocation drill: 300 `smoke-v1` jobs on the PC's GPU (two workers, about one job a second each), registry
version added 18:30:30 UTC, new revision serving 18:31:14, the revoked token's 401 at 18:31:30; 300 of 300 done, none
lost. Units used per batch were not measured (next: record the balance before and after). Compute cost about $0.

**Checkpoint (passed 2026-11-29):** three questions: why adding a registry version did not revoke the token at once
(answered "it had the previous token cached": right, completed with instance-start resolution and what skipping the
roll would do); why the idle exit alone saved almost no units (re-taught: billing follows the connected runtime;
`runtime.unassign()`); and what makes re-running the enqueue safe (answered "the same SHA": right for re-leased jobs,
completed with inputs keyed by hash plus HEAD-skip, and fixed job IDs).

## Phase 6: a Cloud Run job backend, CPU first (2026-11-29)

**Built:** ADR 0033.
- `fleet-job` (`infra/gcp/fleet/job.tf`) is a Cloud Run job that runs the worker image as one more pull worker.
  - It has its own `gpujob` token, cleared for `open`. Its account has no project roles: only read access to that
    token's secret.
  - Three exits: idle 2m, stop claiming at 50m, a 1 h timeout. One task, no retries.
  - Two plan-time preconditions: no GPU for `echo`, and stop-claiming before the timeout.
- `worker/tests/test_killswitch_exit.py`: a 403 from the broker stops the worker when idle, mid-job and on complete.
- Applied in two plans, each reviewed by the infra-reviewer; first execution run.

**Learned:**
- A Cloud Run job is the pull model's best case. A task is just a worker that exits when the queue is empty, and
  billing ends with the container. The broker did not change at all.
- The kill switch already stops every backend: removing public access turns every worker request into a 403, and
  the worker's "stop loudly" rule exits. Cancelling executions from the switch would have been a second mechanism for
  about $1 of risk. The real gap was that the exit was never tested: it fell out of `raise_for_status()`.
- Of the three exits, only the timeout does not depend on the worker behaving. A hung worker holds a lease, so it is
  never idle, and stop-claiming only refuses new jobs.
- Apply A and apply B are about order: the secret must exist before the token goes in, and the token must be in it
  before the job that reads it.

**Surprises:**
- The docs say a project's first L4 deploy gets 3 GPUs automatically. This account got none, and Google then refused
  a request for 1. On a new account, GPU capacity is a provider's approval, not a setting.
- The welcome credit expires 2026-12-25, and it probably does not cover GPUs at all: the leftover trial credit covers
  only services the trial covered, and GPUs were blocked in the trial.
- The Quotas page lists every region for every quota. Filtering by "without zonal redundancy" and the region was
  what found the right row.

**Numbers:**
- First execution: 20 of 20 `echo` jobs, 54 s to start (task set-up and image pull), seconds of work, exit after
  2 minutes idle, 3.4 minutes in all.
- Cost: under a cent (1 vCPU for about 200 s).
- Worst case: one hung task costs about $0.07 on CPU, about $1 on an L4.
- Napkin cost on an L4 (unconfirmed rates): about $0.17 for a 10-minute task, about $0.002 a description.

**Checkpoint (2026-11-29, re-taught):** four questions:
- which exit ends a hung task (the timeout)
- how the kill switch stops a job it has no rights on (the 403 chain)
- the token's path from the vault to the worker, and why there were two applies
- GPU containers on AWS (not Fargate: Batch or ECS on EC2 GPU instances)

The first answer named the idle exit; the other three were not known. All four were taught, and the recheck was
skipped at the maintainer's request. Worth revisiting in phase 7.

## Phase 7: KEDA-scaled workers on kind, then on GKE Autopilot (2026-11-30)

**Built:** ADR 0034, ADR 0035.
- The broker's `GET /queue` returns the jobs a token could claim, behind a new `scaler` token role. It shares one SQL
  fragment with the claim, so the count and the claim cannot drift apart.
- `k8s/worker`: a KEDA ScaledJob (at most 3 workers, one Kubernetes Job each), restricted Pod Security, an egress
  NetworkPolicy. `scripts/kind-up.ps1` runs it on a pinned kind cluster.
- `infra/gcp/gke`: a GKE Autopilot cluster on the Stable channel, reachable only through its IAM-checked DNS
  endpoint. The nodes run as their own account, with read access to the one image repository.
- `k8s/gke` and `scripts/gke-up.ps1`: the same workers on Spot pods; KEDA reads only its own namespace's Secret;
  everything pinned by digest. The session ends in the destroy, which is refused while a load balancer or disk would
  outlive the cluster.
- Each cluster has its own worker and scaler tokens (Q122).

**Learned:**
- Scaling on the queue, not CPU, is what lets the cluster sit at zero pods: KEDA reads a number from outside, and a
  CPU-based autoscaler has nothing to measure until a pod exists.
- A scaler token that can only count is worth almost nothing to a thief. That matters more once the token lives in a
  cloud cluster beside third-party code.
- A role's name is not its permission list. GKE's default node role cannot pull images; reading the permissions with
  `gcloud iam roles describe` found that before the first run would have failed.
- Terraform destroys only what its state holds. Load balancers and disks that Kubernetes creates are invisible to it
  and keep billing after "Destroy complete", so the check runs before the destroy, while the cluster can still list
  them.
- A check that cannot answer must count as "stop". `2>$null` plus an unchecked exit code had turned an expired login
  into "nothing left, go ahead and destroy".

**Surprises:**
- gcloud refuses to install components non-interactively with its bundled Python, so the first GKE `kubectl` call
  failed for want of `gke-gcloud-auth-plugin`.
- `aws configure export-credentials --format powershell` leaves `AWS_CREDENTIAL_EXPIRATION` behind, and botocore then
  treats fresh credentials as expired.
- In PowerShell, an unquoted `svc,pvc` is a two-item array, not one argument.
- KEDA's `restrict.secret=true` stops KEDA's code reading other Secrets, but its RBAC still allows a GET by name
  (accepted in ADR 0035).

**Numbers:**
- kind (12 echo jobs): 3 pods within about 20-40 s of the enqueue, 4 jobs each, back to zero pods after about 140 s.
- GKE (12 echo jobs, run `gke-202611300541`): 3 pods Pending at 43 s, Running at 126 s (a new Spot node, then the
  image pull), Completed at 210 s. The destroy removed 5 resources, and nothing was left in the project afterwards.
- Cost (napkin, billing not yet in): workers about 3 Spot pod-minutes, KEDA about 10 minutes at about $0.015 an
  hour, so well under a cent. The cluster fee (about $0.10 an hour for about 7 hours) falls inside GKE's monthly
  free-tier credit.

**Checkpoint (2026-11-30):** five questions:
- why the queue rather than CPU (partly known: one job per pod; taught: scaling from zero)
- what a stolen worker token could do that a scaler token cannot (not known; taught)
- the two steps in GKE's 126 s, and one fix (known: the node and the image pull; trimming the image)
- why a resource can outlive `terraform destroy`, and why the check runs first (not known; taught)
- the phase 6 revisit, Cloud Run Job or Kubernetes (not known; taught: serverless by default, a cluster for control)

Worth revisiting: who can see what, the token roles and Terraform's state boundary.

## Phase 8: Ansible configures workers on homelab VMs (2026-11-30)

**Built:** ADR 0036.
- `infra/homelab`: two Debian 13 VMs on the maintainer's Proxmox host (bpg/proxmox, API only), created from a
  cloud image with cloud-init: the fleet key, no password, a static address. A token scoped to one pool
  (`bootstrap.sh`), with no host-level rights. `scripts/tf-homelab.ps1` keeps the endpoint and addresses in the
  vault.
- `ansible/`: three roles. `base` installs packages and sets up security updates (with reboots). `firewall` sets
  nftables: inbound traffic dropped except SSH and ping from the LAN, and a guard that refuses to run from outside
  the LAN. `fleet_worker` installs the attested wheel by SHA-256 with hash-pinned dependencies, plus a hardened
  systemd unit with a start limit and the token in a root-only env file.
- `scripts/ansible-fleet.ps1` passes Terraform's addresses, the broker URL and two vault values into WSL for one
  run. A dynamic inventory reads them, so no host list is committed. A CI job runs the syntax check, the inventory
  and ansible-lint at the production profile.
- The workers have their own `homelab` token with open clearance (Q139).

**Learned:**
- Ansible describes a state, not steps: a second run that reports `changed=0` proves every task checks before it
  acts. A task that is always "changed" hides real drift and fires handlers every run.
- Handlers run once, at the end, in the order they are defined. "Clear a hit start limit" comes before "Restart",
  because systemd refuses a start after 5 failures in 10 minutes.
- Check mode can only simulate one step at a time: on a fresh host it cannot start a service whose package it
  never really installed. It is for spotting drift on built hosts; a new host is proven by the real run, twice.
- An unset value is still a choice; someone else makes it. With no nameserver, Proxmox handed the VMs the host's
  Tailscale resolver, which only the tailnet can reach.
- Hardening turns hidden assumptions into errors: under `ProtectSystem=strict`, a relative `results` directory in
  `/` failed at once instead of quietly writing somewhere odd.

**Surprises (each found on the real hosts, after the text-only tests passed):**
- The cloud image ships with empty apt lists, and a refresh inside the install task does not run in `--check`.
- apt with an unreachable resolver hung for over 15 minutes instead of failing. The fix is a `getent` check and a
  task timeout.
- `wsl.exe -e bash` is not a login shell, so pipx's `~/.local/bin` is not on PATH (caught in review).
- Git Bash rewrites `x=/path` arguments into Windows paths; `MSYS_NO_PATHCONV=1` turns that off.
- A saved `tfplan` holds sensitive inputs (the Proxmox token) in plain text, so it is deleted right after the apply.

**Numbers:**
- Terraform: 8-9 s per VM to create or replace; the DNS fix rebuilt both in under 20 s.
- Ansible: the first converge was 16 changes per host, and the second was `changed=0`.
- End to end: 6 echo jobs queued on the live broker, all completed by the homelab workers (5 and 1) within
  about 2 s. All six showed "result already stored", because the inputs matched an earlier run's (content
  addressing).
- Cost: $0 in cloud. The VMs use 1 GB of RAM and 1 vCPU each on hardware already running.

**Checkpoint (2026-11-30):** four questions, none known; each was taught:
- why `changed=0` matters, and what an always-changed task costs
- an unset value filled in for you (the DNS here; the default VPC and security group in AWS)
- the handler order after a start-limit hit
- the token's path from the vault to the worker, and where it lands on disk (only `/etc/fleet-worker/env`, root 0600)

A short recheck (two questions) was also not known.

Worth revisiting: idempotency and handlers, and the token's path. Repeat both as a short drill at the start of
phase 9.

## Phase 9 (in progress): a progress view, then pass 1 footage jobs (2026-11-30 to 2026-12-01)

The phase is split in three (Q140): 9a the progress view, 9b the fleet side of Metaphor #1013's pass 1, 9c the full
run. 9a and 9b are built and deployed; the chapter 1 trial ran on 2026-12-01 (see "Phase 9b trial" below); its pass 2 dry run and 9c are still ahead,
so the checkpoint is not done yet.
The maintainer skipped the start-of-phase drill.

**Built:**
- 9a (ADR 0038, PR #82): a `batch` column, `leased_by` and `done_by`, a read-only `viewer` token role,
  `GET /batches/{id}` and `fleet-progress BATCH --watch`.
- 9b (ADR 0039, PR #83, worker 0.0.3 in PR #84): `POST /fail` with reason codes and `last_error`, an admin requeue,
  `scene` and `shot` on jobs, `fleet-enqueue --files`, a 14-day S3 expiry on footage inputs, and a `pass1` worker
  runner (PyAV frame sampling, qwen3-vl pinned by digest, schema-checked JSON with one repair retry).
- Deploy: three reviewed applies (the broker image, the S3 lifecycle rule, the drift a registry roll leaves) and one
  registry roll that gave `colab2` footage clearance and removed the `kind` tokens.

**Learned:**
- A dashboard is only as good as its question. Fleet-wide gauges could not answer "how far along is run X"; a
  per-batch label in Grafana would have been unbounded cardinality, so the answer is a query, not a metric.
- Clearance applies to what a viewer can *count*, not only to what it can read: a 404 for a batch with no visible job
  keeps hidden footage from showing up even as a number.
- A model that loses its images still answers. If the prompt outgrows `num_ctx`, Ollama drops the images and the
  model invents a description that can pass the schema, so the runner checks `done_reason` and a token floor before
  reading any answer.
- A saved plan protects in both directions: an apply of a deleted `tfplan` failed instead of re-planning, and every
  apply ran exactly the reviewed plan. `+` lines marked "read during apply" are a data source (here a `check` block),
  not a change.
- An S3 lifecycle rule with an empty filter applies to the whole bucket; the footage rule's only safety is its
  `inputs/footage/` prefix, so the review checked that first. With versioning off, expiry is a real delete.

**Surprises:**
- The first 9a drill showed the phase 7 kind cluster had done 11 of 12 jobs: Docker Desktop restarted it on boot.
- PowerShell exit codes fail both ways. `terraform ... | Tee-Object` printed success after a failure (d-3), and
  `docker ... | Select-Object -First 1` reported a failure after a success (the pipe closed early). The fix is to
  capture the output in a variable, check `$LASTEXITCODE`, then trim.
- `with-secrets.ps1` exports a secret under its vault name (`FLEET_WORKER_TOKEN_PC`), but the worker reads
  `FLEET_WORKER_TOKEN`; the pc start command needs the mapping.
- Ollama reports the full `prompt_eval_count` even when the prompt is cached (2323 both times).
- The bpg provider download in CI flaked three times (PRs #82 and #84); a provider plugin cache is in the backlog.

**Numbers:**
- 9a live drill: 12 open echo jobs as one batch; `fleet-progress --watch` exited by itself when all were done.
- 9b end to end on the PC: an 8-frame shot in 26.6 s cold and 3.6 s with the prompt cached; 13 of 13 mutants caught.
- Deploy: the S3 lifecycle apply took 58 s for one rule (the provider waits until it reads the rule back).
- Cost: no new resources (every apply was 0 to add); the deploy changed existing ones only.

## Phase 9b trial: pass 1 on chapter 1, scene 1 (2026-12-01)

The first real footage through the fleet (Q159): batch `ch1-s001-pass1`, one anime-style 2D cutscene of 2 min 43 s with
burned-in subtitles, cut into 89 shots. Phase 9 stays open: the pass 2 dry run and the checkpoint questions are ahead.

**Built:**
- ADR 0042 (PR #91, worker 0.0.5): pass 1 runs on `qwen3-vl:8b-instruct`, and the runner refuses a thinking model.
- ADR 0043 (PR #92): the broker's AWS role may sign `inputs/footage/*` and `results/footage/*` (Get) and
  `results/footage/*` (Put), never `derived`.
- A private Sintel demo page: 2:30 to 4:30 of the film (CC-BY), 28 shots from PySceneDetect `detect-adaptive`, each
  still beside its pass 1 description.
- The trial's swimlane, one lane per worker, drawn with `fleet-timeline` from the saved timeline (ADR 0041).

**Learned:**
- Run a representative input you may share before the private one. The synthetic test clip never showed that Ollama's
  `qwen3-vl:8b` is the Thinking edition and ignores `"think": false`. On the 28 Sintel shots the Thinking model
  finished 17 of 28 at a mean of 33.4 s per finished shot; the other 11 were cut off (`eval_count` 2048 =
  `num_predict`, about 8852 characters of reasoning, empty answer). Instruct finished 28 of 28 valid at a mean of
  8.3 s (5.1 to 19.9 s).
- Presigning is a local computation and always succeeds; only S3 checks the signer's permission, when the URL is used.
  So no unit test could see that the broker role could sign only `open/*` (Q82) while ADR 0039 routed footage through
  the broker. The test for a permission is a real request, and the IAM policy simulator checks the allow and deny cases.
- A broken setup kills a batch fast: all 89 jobs died (3 attempts each) within about `max_attempts` x lease TTL. The
  "Lease caps per worker" item in docs/security.md now has evidence behind it.
- Pull-based balancing needs no scheduler (ADR 0002): the faster GPU simply asks for work more often and took 70%.
- A stale secret fails as a 401 at `/lease`, not as a clear message. `colab2`'s Colab secret held an old token; the fix
  was to copy the vault token after checking its SHA-256 against the registry hash.

**Surprises:**
- The first attempt failed on both workers with `input not available (HTTP 403)`, the IAM gap above. The fix was
  reviewed like any IAM change: plan 0 add, 1 change, 0 destroy, applied, then 6 allow/deny cases in the policy
  simulator.
- The cut found about 6 near-duplicate shots from flashes and dissolves among the 89 (median shot 1.5 s); pass 2
  merges them.

**Numbers:**
- Rerun: 89 jobs requeued, all done on the first attempt. Wall time 11 min 59 s (719 s).
- `pc` (RX 9070, ROCm, Ollama): 62 shots, median 10.7 s, mean 11.1 s, max 24.9 s.
- `colab2` (T4): 27 shots, median 17.3 s, mean 26.0 s; its first job took 222 s, a cold model load.
- `pc` alone would have taken about 16.5 min, so both together gave 1.37x (about 1.6x without the cold start).
- About 4.4 min of compute per minute of video, so a 2 min 43 s scene is about 12 min on this pair.
- Cost: $0 compute (the local GPU, and Colab compute units on the maintainer's own account); S3 requests negligible.

**Open:**
- Pass 2 dry run by hand: pending.
- ~~Broker shot numbers are 0-based while the local cut manifest is 001-based.~~ Settled 2026-12-03 by ADR 0052: shots
  are 1-based per scene in the manifest, the broker's `shot` (`fleet-enqueue --manifest`) and the result files;
  `--files` keeps 0-based numbering for ad-hoc runs.

## Contributor mode: the Windows Sandbox drill and the Ctrl+C fix (2026-12-02)

The installer (ADR 0044, PR #94) ran end to end in Windows Sandbox, a disposable Windows VM, with a throwaway `open`,
one-lease invite against the live broker. Safety held; the Ctrl+C experience did not.

**Built:**
- Worker 0.0.7: `Stopper.sleep` waits in 0.5 s slices.
- `Register-FleetCtrlHandler` in the installer module: once the worker runs, start.ps1's own copy of Ctrl+C and
  Ctrl+Break is swallowed, so the window keeps showing the worker's lines; the worker still gets its copy.
- `worker/tests/test_windows_console.py`: real console events in a hidden console (Windows only), through the real
  `Stopper` and the real module function. A runbook section for the Sandbox drill.

**Learned:**
- On Windows, CPython runs a signal handler only between bytecodes, and `Event.wait` does not return for a signal: a
  60 s backoff wait left an idle worker deaf to Ctrl+C for up to 60 s. Linux CI never sees it.
- A console Ctrl+C goes to every process attached to the console. Console *input mode* (`TreatControlCAsInput`) is
  shared by all of them, so it would have silenced the worker too; a control *handler* (`SetConsoleCtrlHandler`) is
  per process, called newest first, and returning true ends the chain in that process only.
- A process started in a new process group inherits "ignore Ctrl+C", and so do its children: a test runner launched
  that way must clear it before starting what it tests, or the test proves nothing.
- Ctrl+Break in Windows PowerShell running a script opens its debugger; a contributor would have landed at `[DBG]`.
- The re-drill on 0.0.7 "failed" twice more, and three theories in a row were wrong (the model download, the handler,
  the console encoding), each built on a single run. The cause was Windows itself: with text selected in a console
  window, Ctrl+C copies it instead of stopping anything, and the maintainer had been copying output to paste. A
  fresh window, touched only on its title bar, passed 3/3. Lessons: repeat a surprising result before bisecting on
  it, and list how a person's hands differ from the test's (a test's `GenerateConsoleCtrlEvent` is not a keypress;
  injecting the key with `WriteConsoleInput` is not one either: it never becomes a signal).

**Numbers:**
- Install in the VM: 4 pinned downloads (Ollama 1.6 GB in 3 min 34 s at about 7.6 MB/s), every hash matched.
- 5 of 5 smoke jobs: 2.6 s cold, then 0.7-0.8 s each on the VM's CPU.
- Ctrl+C to "stopping": up to 60 s before (observed 3 s to over 20 s); at most 0.5 s after (about 0.1 s in the spike:
  sent at 5.0 s, seen at 5.1 s).
- Mutation checks: 5 of 5 caught (one long wait; handler off; Break not handled; start.ps1 not registering; old
  exit text).
- Cost: $0.

## Review app: corrections as an append-only log (2026-12-03)

Every human step in the pipeline so far (scene borders, soon the scene card, pass 1 claims, pass 2 lines) is a
correction of a machine guess. ADR 0046 makes each one a row in a log instead of a file edit; PR #100 builds the app.

**Built:**
- `review/`: a FastAPI app on 127.0.0.1 with server-rendered pages and one vanilla script (no build step). An
  append-only SQLite table (`set`, `confirm`, `revert`, each with the hash of the machine output it corrects); the
  current state is derived, never stored. A queue ranked by reason (conflict, neighbour changed, stale, low
  confidence, not reviewed). ffmpeg previews served with range requests. `fleet-review serve | import-manifests |
  export`; the pipeline reads exported files, never the database.
- Built task by task with a fresh implementer and a fresh reviewer per task (9 tasks, 3 fix rounds), then one review
  of the whole branch, which found that a scene in conflict was still exported.

**Learned:**
- A localhost app is reachable by every website open in the same browser. Two attacks matter: a page that posts to
  `127.0.0.1` (CSRF; stopped by an `Origin` check and a SameSite=Strict cookie) and DNS rebinding, where an attacker's
  own domain is re-pointed at 127.0.0.1 so the browser treats it as same-origin (stopped by checking `Host`). A random
  token per start, accepted in the URL only once and then moved to an HttpOnly cookie, closes the rest.
- Append-only is enforced by the database, not by discipline: SQLite triggers abort UPDATE and DELETE. In PostgreSQL
  the same rule is a permission, `REVOKE UPDATE, DELETE ON correction FROM app_role`, and the id column would be
  `bigint GENERATED ALWAYS AS IDENTITY`. An undo is a new row that points at the row it undoes.
- Unit tests of the HTML passed while the script was wrong: a frame-step key moved a border instead of the video, a
  restart left the browser on a stale script, and a video-shortcut browser extension took `[`, `]` and sometimes
  `,`/`.`. Driving headless Edge over the DevTools protocol (Node's built-in WebSocket, no new packages) on a synthetic
  60 fps clip caught them, and the old script failed 12 of its checks. A headless Edge profile signs in to the Windows
  account and syncs its extensions unless told not to (`--disable-sync`, implicit sign-in off).
- A frame step seeks, and the browser decodes from the previous keyframe: x264's default keyframe interval (250
  frames, 4.2 s at 60 fps) made steps look dead; one keyframe every 30 frames fixed it.
- The maintainer's acceptance run found seven usability faults the reviews could not: what a reviewer checks is the
  code against the spec, not how a person's hands use it. The History page listed rows oldest first with a Revert on
  each, and the import's confirm got reverted instead of the maintainer's own correction; now only the row in effect
  can be reverted.

**Numbers:**
- 73 tests in `review/`; 4 of 4 security mutants killed; the throwaway browser check (about 20 checks on a synthetic
  clip) is not in the repo yet; committing it is part of the polish PR (ADR 0047).
- First preview of ch1-s001 (223 s window): about 15 s to cut; 50 MB (about 1.8 Mbit/s); later loads are instant.
- Preview accuracy against the source at 274.043 s: 46.9 dB PSNR at zero offset, 33-34 dB one frame either side, so
  the preview maps frame for frame.
- Acceptance: 4 confirms imported; 10 rows after a save, an accidental revert, a revert and a re-confirm; the export
  reproduced the effective state (ch1-s001 273.000-436.013, ch1-s002 779.333-841.584). Time per scene was not
  measured: the run was spent fixing the page.
- Cost: $0.

## Review app: the portfolio look, a demo and a browser check (2026-12-03)

ADR 0047. The review app gets the portfolio site's design (its tokens, fonts and accent; the video stage in the
"Night film" palette the maintainer picked by eye in a browser palette round), a `fleet-review demo` command on
made-up data, and two Node tools that drive headless Edge: a behaviour check and a screenshot/clip capture.

**Learned:**
- Two native range inputs stacked on one track, with only their thumbs taking the pointer
  (`pointer-events: auto` on the thumb), give a dual-handle timeline without a custom widget; keyboard use and
  the existing tests are untouched.
- A check proves something only if it can fail. Mutant 3 (frame keys in the bubble phase) first survived: in a
  clean browser nothing stops the event. A page script that stops key events at the slider, as the extension did
  in acceptance, made it fail.
- Scripting a person's moves for the portfolio clip was itself a usability test: it found an end-before-start
  that the page offered to save and a refusal shown as raw JSON, after 90 unit tests and 36 browser checks passed.
- From the independent review: a fixed debugging port lets a tool drive whatever browser already listens there
  (`--remote-debugging-port=0` plus the profile's `DevToolsActivePort` binds the tool to its own Edge); a demo in a
  shared temp folder must not follow links (resolving each written path catches symlinks and Windows junctions,
  which any user can create); cut text before HTML-escaping it, or the cut can split `&amp;`.

**Numbers:**
- 93 tests in `review/`; the browser check runs 43 checks in about a minute; 4 of 4 script mutants caught.
- Bundled fonts: about 175 KB. Demo video: 180 s of 960x540 at 60 fps, 40 MB, encoded once and reused.
- Clip: 12.8 s; GIF 0.95 MB, MP4 0.5 MB. Screenshots: 2560x1600 PNG, 0.1-0.45 MB each.
- Cost: $0.

## Chapter 1 on the fleet, a laptop worker, and a chapter proxy for fleet-review (2026-12-03)

The first real chapter went through ADR 0052's pipeline: the segmenter found 8 scenes (4 in-engine, 4 movies), the
maintainer confirmed the 4 in-engine ones, `fleet-segment shots` cut 21 pieces and `fleet-enqueue` queued them as
batch `ch1-pass1`. A third footage worker joined (the maintainer's RTX 4070 laptop, registry version 13), and
fleet-review now cuts previews from a per-chapter 540p proxy (ADR 0056, Proposed).

**Learned:**
- Two stale vault copies in one night (the token registry and the admin token): a copy nothing keeps in sync is
  wrong eventually. Reading the live value (the pinned registry version, Secret Manager) removed both traps.
- A plan built without the running image digests planned to destroy the broker; `count = var.x == null ? 0 : 1`
  turns a forgotten variable into a teardown. The reviewed plan caught it (three tries for a one-line change).
- Boundary bugs: the installer refused an "8 GB" card reporting 8188 MiB (the limit was 8 GiB); the test suite had
  "exactly 8 GB" but nothing just under it. The minimum is now 7.5 GiB (PR #112, worker 0.0.8).
- The broker's batch timeline is operational state, not a record: it must be saved (`fleet-timeline --save-json`)
  before the jobs are cleaned up.
- A stream copy cuts only on keyframes: snapping the window start to the proxy's 0.5 s keyframe grid keeps the
  page's frame math exact (checked frame for frame on the real footage).

**Numbers:**
- Segmenter: 8 scenes, 95 of 118 lines aligned, 65 s with 30 transcribed minutes cached.
- Pass 1, 21 pieces in 26 minutes, no retries: the laptop did 20 (median 68.7 s, 30-139 s), colab2 1 (225 s with a
  cold start); the PC worker was not running. The laptop's model spills out of its 8 GB, about 6x the RX 9070's
  10.7 s per shot from the 2026-12-01 drill.
- Preview cuts, 30 s of 1080p60: 4.1 s re-encoded at 1080p, 2.0 s at 540p, 2.2 s on the GPU (decode-bound), 0.06 s
  as a stream copy from the 540p proxy; the proxy builds at about 17x real time (about 190 KB per second of video).
- Cost: $0.

## fleet-dash: a live page and a portfolio snapshot of a batch (2026-12-04)
**Built:** `fleet-dash serve` (a local page that polls the broker and redraws every 5 s), `fleet-dash snapshot` (one
self-contained HTML file of a finished batch, from the broker, a saved timeline JSON, or invented data with `--demo`)
and `fleet-dash demo`, plus a headless-Edge check (`node broker/tools/dash-check.mjs`). No broker change (ADR 0057).

**Learned:**
- Allow-list, not deny-list, at a trust boundary: the view copies nine job fields one by one, so a field the broker
  adds later is dropped until someone chooses to show it. A deny-list leaks the day the schema grows.
- A token-holding local proxy beats the browser calling the broker: the viewer token stays in a process on the PC
  and the page only talks to `127.0.0.1` with a per-run key, so no token sits in page source, history or a cache.
- CSP hashes make a single file safe without allowing all inline script: the snapshot's meta tag lists the sha256 of
  its one script and one style, with `connect-src 'none'`, so nothing else runs and nothing phones home.
- Roving tabindex for chart keyboard access: the chart is one tab stop and the arrow keys move between bars, instead
  of hundreds of tab stops.

**Numbers:**
- The demo snapshot is 230,637 bytes (about 225 KB), fonts included; the cap for 2000 jobs is 2 MB.
- The browser check ran in 26.7 s wall time (`ALL PASS (31)`), measured once on the dev PC.
- Load per open live page: 720 polls an hour to the broker (each poll is a pair of GETs, the batch and its timeline, so
  1,440 requests) and 720 an hour from the browser to `/data`.
- Cost: $0.

## Alerts applied, a $5 AWS tripwire, and the PC worker on demand (2026-12-04)
**Built:** ADR 0061's alerts went live in Google Cloud: an authenticated uptime check on the broker, `broker_down`,
5xx and Cloud SQL alerts, plus a Grafana contact point (#124, #126, #127). The uptime check, first made in the
console, was adopted into Terraform with an `import` block, then the block was removed (#130). On AWS, the
`paid_plan_guard` budget ($5 a month, unblended cost, credits and refunds excluded) was applied. `scripts/tf-aws.ps1`
gives the AWS stack the same apply gates as the Google Cloud one (ADR 0064). The PC worker became on demand
(ADR 0063) because the PC's compute is needed for other work. Six load-dependent test flakes were fixed (#125).

**Learned:**
- Terraform `import` blocks adopt a console-made resource through a reviewed plan ("1 to import"), unlike
  `terraform import`, which changes state with no plan. Once applied the block does nothing, so it can be deleted.
- A plan can be valid and still fail at apply: the provider checks the schema, the API checks the rules. Google
  rejected three applies, each with a rule no plan shows: `validate_ssl` only on URL-type checks (400), an alert
  filter must name `resource.type` (400), and a saved plan is refused once state moved on ("Saved plan is stale").
- Applies are not transactions. The rejected apply had already created `broker_down`, so the next plan was smaller
  than the one before; read the new plan instead of re-applying the old one.
- Check the live data before writing a filter: the uptime metric's series carry `cloud_run_revision`, one per checker
  region (6). The reviewer had suggested the resource type; checking the time series settled it.
- Authenticated uptime checks change what "down" means: signing as the monitoring agent, the check passes even when
  public access (`allUsers`) is removed, so the kill switch alone sends no outage email. Proving that needs a drill
  with public access off (runbook, "Uptime drill"); until then the agent's token is unproven.
- An AWS budget with no actions is free and is a tripwire, not a cap: it emails, it doesn't stop spend.

**Numbers:**
- Apply attempts on the alerts: 3. Two were rejected with a 400 after applying part of the plan, one was refused as
  stale; the plan after them was already 0 to add, 0 to change, 0 to destroy (a console-made duplicate alert was
  deleted by hand).
- Uptime check: every 300 s from 6 regions; `broker_down` fires after 600 s of failures.
- Cost: alerts about $2.25 a month for 6 conditions (pricing read 2026-12-03, ADR 0061); the uptime check is inside
  the free 1M executions; the AWS budget is free. Measured bill: not yet.
- Time: not recorded.

**Checkpoint (2026-12-04).** The maintainer had Q2 and Q3a mostly right; Q1, Q3b and Q4 were explained.
- Q1, import block vs recreate: recreating leaves a gap with no monitoring; an `import` block adopts the existing
  resource into state through a reviewed plan, after which the block has nothing left to do and can be deleted (like
  adopting a hand-made resource into CloudFormation).
- Q2, plan vs apply: a plan checks the code against the provider's schema and diffs it against state and the live
  resources; it cannot check the cloud API's own rules (`validate_ssl` only on URL checks), which surface at apply.
- Q3, partial applies: an apply is not a transaction; what was created before the failure stays. A saved plan is tied
  to the state's version, so once a failed apply changed state, the old plan was refused as stale: plan again.
- Q4, what "down" means: a fired kill switch sends the budget (or 4xx) email and the IAM-change email, but no
  "broker down", because the uptime check signs as the monitoring agent, which keeps its own access. Exam parallel:
  an ALB health check from inside the VPC keeps passing after the public security group is locked.
- Takeaway: plan is intent, apply is reality, and state is the bridge between them.

## Review app: the listening room (2026-12-03)

ADRs 0054 and 0055. A page per scene that plays the recording and speaks what the mod would say, when it would say
it, from a cited player model; an overlap strip; an entries panel for hand drafts and pass 2's text; a T slider that
re-runs pass 2's join in the browser; a measured speech rate.

**Learned:**
- Two implementations of one rule stay in step only when both are tested against the same data: the golden files
  are the contract, not either implementation.
- A simulated speech queue (one utterance at a time, cut by source) is enough to reason about overlaps before a
  voice is involved; the stubbed speech API made the timing rules testable in a browser.
- The recording has no box close times, so the room states its estimate on the page rather than hiding it.

**Numbers:**
- Tests in `review/`: 296 passed; Node rule tests: 27; the listen check: ALL PASS, 88 checks in 83 s; mutants
  caught: 51 of 54 in the task reports' mutation lists (4 of them only after a test was strengthened or a check
  slowed down; the 3 survivors were a weak mutant and two equivalent ones).
- Measured speech rate with the maintainer's voice: not measured yet.
- Cost: $0.

## Pass 2 v2 (2026-12-04)

ADR 0067. Pass 2 now writes typed entries (orientation, box, silent, ...) with a brief and a full text each, plus an
importance the model proposes on box and silent entries. The review app confirms texts and importance, and the export
writes `scene-card.json` (schema `scene-card-v2`) only from reviewed state.

**Learned:**
- The export is the one place that decides what the mod may read, so it re-runs pass 2's own validation on the
  reviewed result instead of trusting each earlier step.
- A correction is tied to the SHA-256 of the file it reviewed: a rerun makes it stale without deleting history.
- Agreement (recall of essential entries, kappa) is the evidence for trusting the model's importance; it needs 60
  confirmed entries before it means anything.

**Numbers:**
- Spike times and VRAM, the first chapter's run time per scene, and the agreement numbers: not measured yet (they
  need the spike and 60 confirmed entries).
- Cost: $0.

## Speaker-first bible on ch1, and how to measure it (2026-12-04)

**Built:** the speaker-first bible (ADR 0072) has two parts:
- the cast comes from the script's speakers, and candidate shots from line timing;
- one model call per speaker picks the speaker in each shot and describes them.

Alongside it: add/remove shot and two-speaker merge on the review page, and `fleet-pass2 bible-score` (ADR 0073).

**Learned:**
- **Real data broke things unit tests did not.** Over 600 unit tests passed, yet the first live run found two bugs
  in 39 seconds:
  - a placeholder speaker id ("Protagonist") was treated as a name;
  - a 12-shot speaker overflowed an 8k context.
- **"Pick the person who repeats" fails for companions.** The protagonist is in every one of Gallica's shots, so he
  is the person who repeats. Ruling out speakers already described (`bible-sf2`) found her on qwen3:14b but lost
  Russell: the precision/recall trade, seen on the first run.
- **Position bias.** Given no real signal, the model picked the first listed person (`:1`) in all 12 shots. The
  draft only stores which shots were picked, so its summary looked plausible; only a replay of the raw picks showed it.
- **The limit is missing signal, not model size.** Pass 1 turned frames into text and dropped mouth, gaze and size.
  ADRs 0073-0079 rank the ways to put that signal back, with scoring against a reviewed bible first.

**Numbers (ch1: 9 speakers, 30 candidate shots):**

| Run | Model | Time | Described | Gallica | Russell |
|---|---|---|---|---|---|
| sf1 | qwen3:14b | 50 s | 9 | wrong (first-listed person) | 4/4 |
| sf1 | qwen3-vl:8b-instruct | 24 s | 9 | wrong (all 12 shots) | 4/4 |
| sf2 | qwen3:14b | 60 s | 7, 2 skipped | right (orange hair), 3 shots | unseen |
| sf2 | qwen3-vl:8b-instruct | 22 s | 9 | wrong (ignores `others`) | 4/4 |

The rolling bible took tens of minutes and split or lumped people. Cost: $0, all on the local GPU.

## The bible's dead ends, and the game data that replaced them (2026-12-05)
**Built:**
- **Event data as input** (ADR 0076). The game's event files are decoded straight from the archive: actors,
  cameras with an enabled flag, actor positions. Projecting the actors through each camera matched 11 of 13 ch1 shots.
- **Five prompt versions in one day, each run on ch1** (ADR 0072 amendments): sf3 (staging hints and a lore
  glossary), sf4 (people already described are marked and refused), sf4 again with two fixes, then sf5 (one frame per
  candidate to a vision model, ADR 0074).
- **Next, from what failed:** sf6. Code locates the speaker from the event data, and the model only describes a crop
  (ADR 0074 amendment).

**What failed, and what each failure taught:**

| Attempt | What went wrong | What it taught |
|---|---|---|
| Event hints as speaker ids (sf3) | 4 of 9 skipped. The hints reached the model (checked with a fake model), but it could not tell which person in the frame an id was | A correct fact the model cannot attach to anything is not a signal |
| Copy check by text similarity (sf3) | Flagged the wrong card: whoever was described first "owned" the look | A check that depends on call order can blame the innocent |
| Mark the exact person already described (sf4) | Fired only in shots the protagonist spoke in; he is in most other shots too | The mark has to follow the person, not the shot |
| Mark look-alikes by pass 1 word similarity | Measured before building: at 0.7 it found 11 of the protagonist's 61 sightings | Pass 1 words one person differently in every shot. Text cannot recognise a person across shots. Measuring first saved a wasted run |
| One pick per candidate (sf4) | 2 skips were the model listing one entry per person (`[c1:1, null]`) | Some "model errors" are the check being stricter than the question |
| Refuse picks of described people (sf4 fixed, sf5) | The right description thrown away: the frames run described the fairy companion correctly, then one of her 12 picks hit a taken person | A hard refusal on a soft signal costs more than the error it prevents |
| Speaker ids as numbers (the event filter) | The real table writes them as text (`"81"`, `"M2136_002"`): no speaker matched, and the hints were silently empty | Fixtures tidier than the real data hide bugs. Run the matcher on one real file before a long run |

- **Accepted-but-wrong is worse than skipped.** The fixed sf4 run accepted 6 of 9, up from 5, but two carried the
  protagonist's look. A rising count hid falling trust; only reading the answers showed it.
- **The turn:** stop asking a model to pick, and use the game's data for "where". Picking is recognition across
  shots, which language models do badly from text. Describing one cropped person is captioning, which vision models
  do well.

**Numbers (ch1, 9 speakers; all local, $0):**

| Run | Model | Time | Accepted | Right look (vs the maintainer's checks) |
|---|---|---|---|---|
| sf3 | qwen3:14b | 110 s | 5 | the soldier and the gossip wrong; Russell wrong |
| sf4 | qwen3:14b | 134 s | 5 | as sf3 |
| sf4 + fixes | qwen3:14b | ~130 s | 6 | two accepted cards carry the protagonist's look |
| sf5 (frames) | qwen3-vl:8b-instruct | 137 s | 7 | the soldier and the gossip right; the fairy companion right but refused; Russell wrong |
| **sf6 (code locates, model describes a crop)** | qwen3-vl:8b-instruct | **63 s** | **9, all first attempt** | every geometry card a distinct, right person, Russell and the fairy companion included; the one movie-only speaker still takes the protagonist's look |

- **sf6 is the turn paying off.** 7 of 9 speakers had event shots, and all 7 came out as distinct people matching the
  maintainer's checks. Before any model ran, the crop boxes put the gossip left, the worrywart right and the sitting
  soldier right in the shots the maintainer had checked by eye, and Russell in shots 1-3 but not 4. Fewer images per
  speaker (crops of event shots only) also halved the time.
- **Still open:** the describe step can still invent details: an earlier leading prompt invented a pendant (ADR 0078).
  A reviewer has to read every card. (Russell's sf6 card, wings and ears, looked like the same fault; the maintainer
  confirmed he has bat wings. The suspicion came from a mis-remembered review note, not from the frames: check a
  card against the maintainer's words, not a summary of them.)
  Speakers seen only in movies need the frames route, and that route still confuses them with the protagonist.
- **The maintainer's check of the movie-only card (char-03):** wrong person. Its saved answer shows the fallback
  picked person 1, the first listed, in both candidate shots: the same first-listed failure as the text runs. The
  maintainer named the right man in one sentence (a side of one shot); a crop of that half, described by the same
  model, took 10.7 s and 1,763 prompt tokens. Lesson: where code cannot locate a speaker, a person pointing once
  beats the model picking. Next: those speakers become "place me" cards (mark a side or person), and the model only
  describes, as in sf6.
- **Setup slip:** the run's data copy linked its scene folders back to the real ones with Windows junctions, and the
  review server's path guard (resolve, then check the root) refused them: an Internal Server Error on the page.
  Copies (176 MB) fixed it. Hard-linked files pass, because they resolve inside the folder.

- **Image cost:** about 1,500 prompt tokens per 448 px frame, measured from the run (the estimate was 400). 12
  frames take 19.5k of a 24.5k context.
- **Game-wide check:** all 783 event files parse with one layout. In 728 events with lines in the full script table
  (29,752 lines, 1,096 scenes), 90% of speakers are actors in their own event, and every speaker is in 544. Only 36
  scenes are movies. So code-located speakers can cover most of the game's dialogue, not just ch1.

## The bible page lost labels typed but not saved (2026-12-05)
- **What happened:** the maintainer reviewed the sf6 ch1 bible, typed labels, added shots, and confirmed. Every label
  came back as the model's. The review store held 9 saves and a confirm, and none of them carried a typed label: the
  saves were all shot changes.
- **Why:** a label reaches the server only through a card's Save. An earlier fix made add and remove refresh just
  that card from the server, to stop the page reloading and jumping. The refresh rebuilt the card from saved data,
  so text that lived only in the page was dropped. Confirm, split and merge reload the page and dropped it too.
- **Fix:** each card remembers what the server rendered. A refresh carries typed fields over, and a whole-page
  action is refused while a card has unsaved changes, naming the card. A real-browser check types a label, adds a
  shot and clicks Confirm; it fails on the old page (label lost, confirm sent) and passes now.
- **Lesson:** a partial refresh must treat the page's unsaved state as data, not as a view to redraw. The earlier
  check tested that the page kept its scroll and focus, but not the reviewer's typing.

## The copy flag fired on a different man (2026-12-05)
- **What happened:** in a real ch1 sf6 run, char-06's description was refused as a copy of char-07's. The same char-06
  text had passed the run before. Word similarity between the two texts was 0.52, against the 0.5 floor; to the one
  person picked ("a person", from pass 1) it was 0.12, so the rule read it as an echo.
- **Why:** the 0.5 floor exists for sf5, where the model picks a person from whole frames and may echo the card in
  `others`. A located speaker (geometry or placed) is described from a crop of one person that code chose, so there is
  no pick to echo. Wording varies between runs: char-07 came out more generic and moved just over the floor.
- **Fix:** `copied(..., located=True)` uses the 0.8 bar whatever `picked` holds; picked speakers are unchanged. Tests:
  the 0.52 pair is no copy when located and still a copy when picked; a near-identical pair (one word apart) is flagged
  either way.
- **Lesson:** a similarity threshold tuned on one prompt's failure mode does not carry over to a prompt that removes
  that failure mode; check which input each rule was written for when a prompt changes.

## Review CI: one preview URL, two files (2026-12-05)
review-js failed on every PR into feat/pass2-v2 with "?at=140 opens the video at 140 s: error 2". The media diagnostics
added in #140 showed why: one preview URL answered 8,128,746 bytes, then 8,129,268. The first request was encoded
from the source because the chapter proxy (ADR 0056) was still building in the background; a later range request
came after the proxy was done and got a stream copy cut from it. The browser joined bytes from two cuts and the
decoder failed (`FFmpegDemuxer: data source error`). Fast local runs finished the proxy first, so they never saw it.
Fix: a window that has been encoded keeps that file (and its start time); the proxy serves only windows not cut yet.
Lesson: a URL fetched in byte ranges must name immutable bytes. Changing what a URL serves needs a new URL.

## Final review of feat/pass2-v2 before main (2026-12-05)
- **What it found:** 0 blockers, 7 important, 12 minor. One important finding (character names in the repo) was
  ruled out by the maintainer, who allows names (ADR 0081, written separately); the other 6 and 11 minors are fixed.
  The "seams" review read the contracts between the worker and the review app, not each side alone; every
  important bug sat at a seam.
- **I1, click and crop on different frames:** the page showed the shot's first frame for the reviewer to click, and
  the worker cropped around the click on a frame seconds later, mid-line, where someone else could stand. The draft
  now carries each place-me candidate's frame time, and both sides use it.
- **I2, a re-click kept the old description:** after a wrong click and `--placed`, a second click on the right
  person still filled the card with the first person's description. A description is now offered only when it
  matches the current click (scene, shot, x and y).
- **I3, a re-run erased the review:** `fleet-pass2 bible` without `--placed` wrote a new draft, and every edit and
  click made on the old one (keyed by its hash) left the page. A re-run now refuses unless `--replace`, which keeps
  the old draft as `bible.draft.<hash>.json`.
- **Baseline score:** the ADR 0080 draft against ch1 gold scored precision 0.952, recall 0.714, f1 0.816, with 7/9
  speakers exact. The recall gap is one companion: 4 of 12 gold shots picked. This baseline predates the M6 fix,
  which no longer counts a place-me card's listed candidates as picks, so a re-score counts those cards differently.
- **Lesson:** two programs that share files need a test on each side of the contract, not just a matching schema.
  The hashes agreed byte for byte, but what the files meant (which frame, which click) did not. Wiring the
  real-browser listening-room check into `scripts/check.sh` (M8) found an import cycle that one of these fixes
  added. The unit tests had missed it because pytest imported the modules in a different order.

## Landing day: what got in the way (2026-12-05)
- **Green CI, but the merge was blocked:** PR #150 (feat/pass2-v2 to main) had every check passing and still showed
  `BLOCKED`. Main's ruleset also requires every review thread to be resolved, and CodeQL had opened 4 threads:
  - 3 were in test tooling (`listen-check.mjs`), and were dismissed as "used in tests";
  - 1 was a stack-trace exposure in `app.py`, dismissed as "won't fix", because the app listens on 127.0.0.1 only.

  Merge commits were also switched off for the repository, so the maintainer turned them on. A long branch now lands
  as a merge commit; it is never squashed.

  **Lesson:** "CI is green" and "mergeable" are different states. Read `mergeStateStatus` and the unresolved threads,
  not just the checks.
- **Messages to the wrong session, twice:**
  - the music-track list went to the portfolio and design-system session instead of the Metaphor session;
  - the case-study fact fixes went to the design-system session instead of the session that owns the case study.

  Both receivers said so and nothing was applied in the wrong place.

  **Lesson:** a session's name is a label, not a statement of what it owns. Before sending work, check which session
  has the target repository's open PRs.
- **The portfolio's numbers went stale within days:**
  - "54 ADRs" was really 80;
  - "2,395 tests" was really 2,695 (`pytest --collect-only` per package: broker 1,050, worker 794, review 596,
    segmenter 178, killswitch 77);
  - fleet-dash was listed as "designed" a day after it was built.

  **Lesson:** a number on a public page needs a date and a source, or it drifts silently.
- **A plan named a dependency as done when it didn't exist:** the pass 2 v2 plan's Task 8 heading says "depends on ADR
  0068 (Accepted)". There is no ADR 0068: the model spike it would record (plan Task 1) was built but never run. This
  was found only when Task 8 was about to be dispatched.

  **Lesson:** check a dependency's state against the repository (does the file exist, what does its Status line say)
  before dispatching, not against the plan's wording.

## The runner meets the data: ch1 is not ready for pass 2 (2026-12-05, night)

**What was tried:** the first real `fleet-pass2 run`, on one ch1 scene with the pinned 8B on the PC.

**What happened:** the run stopped in 2 s, before loading the model:
`ch1: skipped: bible not confirmed`. Pass 2 needs the maintainer's confirmed story bible, and ch1's review was paused
earlier that day so it could be re-run with the new inputs.

**The bible re-run:** done on current main, in the run folder (`--replace` keeps the old draft by hash), with the EVT
actors and cameras and the lore glossary. Results:

- **Time:** 51 s for 9 speakers. Prompts ran from 2,087 to 5,436 tokens, well under `num_ctx` 16,384.
- **Score against the ch1 gold:**

| Draft | Precision | Recall | F1 | Speakers exact |
|---|---|---|---|---|
| Afternoon run, rescored | 1.000 | 0.607 | 0.755 | 6/9 |
| Night re-run | 1.000 | 0.607 | 0.755 | 6/9 |

**Why the outputs are identical:** temperature 0, seed 0 and the same digest give the same answer. Tonight's fixes
changed the place-me flow, not shot picking.

**Why it now says 0.755, not the 0.816 the final review quoted:** the M6 fix stopped a place-me card's candidate
shots from counting as picks. The same draft now scores lower, and the lower score is the honest one.

**Where recall is lost:**
- 8 of the 11 missed shots are the companion's (4 of 12 found).
- 3 are the two place-me cards, which score zero until the maintainer clicks them.

**Lesson:** precision 1.000 with recall 0.6 means the model is cautious, not wrong. The cheap fix is human placing
(two clicks), not a bigger model.

**Other failures the same night:**
- **A failure hidden by `| tail -6`:** `check.sh` exited 1, but the tail showed only passing test lines. The real
  cause was one ruff rule (PLW1510, `subprocess.run` without `check=`) in a new test, at the top of the output.

  **Lesson:** save the full output to a file and read its exit status and failure lines, as the user rules say.
- **ship-pr reported failure after five successful merges** (#152, #153, #155, #156, #157). Its last step,
  `git switch main`, fails with exit 128 when the main folder has main checked out.

  **Fix (#160):** `scripts/sync-main.sh` fetches only, says where main is, and is tested in throwaway repos. Its
  first real use, #160 itself, worked.
- **A placeholder IP read as real:** a firewall example used `192.168.1.10` for "the PC". It was pasted as the
  laptop's address and timed out after 21 s.

  **Lesson:** write placeholders as `<pc-ip>`, never as plausible values. The maintainer then chose to run on the PC
  instead.

## The review app design pass, and four parallel tracks (2026-12-05 to 12-06)

**What was built:** the fleet-review design pass (ADR 0083, PR #167, held for the maintainer). All 7 pages share one
frame: a header with a status and one primary action, the work area, and a rail with a server-computed To do list.
Narrow screens put the work first (ADR 0084). Alongside it ran runner Tasks 3-7 and names Tasks 1-3, four tracks at
once.

**Numbers:**
- 6 design tasks, each with its own review, then a UI review and a whole-branch review.
- The two closing reviews found 32 more findings: 8 Important, the rest Minor. One fix round fixed 27; the scoped
  re-review sent the last 5 back for one more round.
- The design branch: about 25 files, +2,200 lines before the fixes. The fix rounds added about 1,200 lines and
  removed 450.
- Review suite 651 passed; the browser checks cover 144 + 37 + 146 steps.
- The parallel tracks finished 16 of 23 tasks in one night. The rest are blocked only on this PR.

**What went wrong, and what it taught:**
- **Briefs dropped spec items.** Tasks 4 and 5 both failed spec review on items the plan's task text had left out,
  and the bible card's frames grid was never built at all until the whole-branch review. **Lesson:** an implementer
  given only a task brief builds the brief. Point every brief at the spec sections it covers, and say "the spec wins".
- **I passed on a reviewer's misreading.** The final review said Confirm should stay *enabled* while cards are
  unsaved. I copied that into the fix brief without checking it, though the spec says *disabled*; the re-review caught
  it. **Lesson:** a review finding is a claim about the spec. Check the spec line before you turn it into a brief.
- **Edit-rule slips:** subagents edited files through Python twice, sed once and a shell heredoc once, despite the
  rule. They were all caught in the reports. **Lesson:** repeat "file tools only" in every brief; it is the one rule
  workers break under pressure.
- **A git-ignored report was force-added into a commit.** It was caught before the push and amended out.
  **Lesson:** "never `git add -f`" belongs in every brief. The pre-commit privacy hook checks content, not whether a
  file was meant to be tracked.
- **Fakes hid real bugs.** The fake broker had no URL expiry, and it signed derived results the real one refuses.
  **Lesson:** a fake must import the real rule (`s3.SIGNABLE`, `s3.PUT_SECONDS`), not copy it.
- **Per-task reviews can't see consistency.** Status words drifted between pages, two pages had two accent buttons,
  and the rail clipped text at 1440 px. Only the whole-branch and UI reviews, looking at every page at once, found
  them. **Lesson:** the final review exists for what no single task owns.

## The names page: one game-wide record, built in 8 tasks (2026-12-06)

**What was built (ADR 0070):**
- **The record.** One game-wide `names/names.json` in the log, replacing each chapter's hand-written file. A migration
  moves ch1's file into it without changing a byte of `ch1/names.json`.
- **The views.** Each captured chapter's `names.json` is regenerated from the record, so the room and pass 2 read
  what they always read.
- **The candidates.** For every speaker the page offers "someone says the name" and "their first line", from the
  script table, with a word index so a name is found in the lines that say it. Uncaptured chapters are ordered by
  event id and labelled "approximate".
- **The page.** `GET /names` in the shared frame: filters, one row open at a time, decide, edit, Undo, Next undecided,
  and a Rewrite that heals a file the log row outran. `POST /api/names` answers a stale save with 409 and a failed
  file write with a JSON 500.
- **The links.** A queue item counts the undecided speakers, and the bible's cards link to a speaker's row.
- **Task 8.** An invented demo (Wren, Pell, the Ferryman, and d1's migrated Ilse, Bram and Cass) and a 42-step real
  browser check, now one of the five in `scripts/check.sh`.

**Numbers:**
- `GET /names` on synthetic data went from **50 s to 0.27 s** once one game-wide pass indexed each casefolded word to
  its lines (`SaidIndex`) instead of scanning the lines again for every speaker. Speakers times lines is the
  multiplication that turns a page into a hang.
- Review suite 850 passed, 1 skipped; 102 Node tests; `names-check` 42 steps; the other three browser checks
  unchanged.
- The branch is about 20 commits over 8 tasks, each with its own review, then the closing reviews.

**What went wrong, and what it taught:**
- **A stale Undo ate an earlier decision.** The page's Undo button named the last change when the page loaded. If
  another tab changed the names meanwhile, clicking it reverted a change the person had never seen, losing the other
  tab's decision. The fix refuses an Undo whose change is no longer the latest (409) and says "nothing was undone".
  **Lesson:** an undo is a write too, and needs the same "based on what you saw" guard as a save.
- **Views left stale after a failed record write.** The log row was written, the record file failed, and the chapter
  views kept showing the old names, so two files disagreed silently. The fix withdraws every view when the record
  write fails and offers one action, Rewrite, that rebuilds the files from the log. **Lesson:** when two stores must
  agree, decide which is the truth (the log), and make the healing path one click, not an investigation.
- **The word index missed Turkish İ and ı, and U+0345.** The index folds words with `casefold()`, but the full scan it
  must agree with matches with `re.IGNORECASE`, and the two disagree on those characters (and on the Kelvin sign), so
  the fast path answered differently from the slow one. The index now answers only where the two rules agree and
  falls back to the scan for anything cased beyond ASCII. **Lesson:** a fast path must give the slow path's answers;
  when its fold differs, say where, and test with the awkward letters, not just ASCII.
- **"Undecided" meant two things.** The header pill counted speakers with no reveal decided, while the Undecided
  filter counted only the group of that name, so a speaker proposed as a role was counted by one and not the other.
  The review caught it as a spec gap. **Lesson:** a word on a page needs one definition in one place (`isUndecided`),
  and a browser check that compares the pill with the filter's row count pins it.
- **A global function replaced `window.history`.** `review.js` declared `function history()`. In a classic script a
  top-level function declaration becomes a property of `window`, so on every page that loads it `history.replaceState`
  threw, and the names page's filters and row links never worked. Node tests of the pure plan cannot see this; the
  first run of `names-check` in a real browser did. The function is renamed, and `js-check` now fails on a top-level
  declaration named like a browser global. **Lesson:** unit tests of the logic do not prove the page runs; a browser
  check on demo data finds what they cannot, and a bug found that way deserves a test one level down as well.
- **The demo's own seed order mattered.** Migrating the names record added a log row after the border corrections,
  and "neighbour changed" in the queue follows the latest log row of any kind, so a test of the queue's reasons lost
  one. The migration now runs before the seed. The same quirk is real for a names save, which only a queue test
  against the real log would show: noted, not changed here. (Fixed in the final fix round, review M1: the queue
  now reads the newest `border.*` row, so a names, bible or pass 2 save neither hides nor invents the item.)

## The runner: Tasks 3-8 of ADR 0069 and what the reviews caught (2026-12-05 to 12-06)

**What was built:** the code behind "Run pass 1" in fleet-review (ADR 0069, Accepted 2026-12-04). Task 3: a generic
manifest, record and result layout with pass 1 as a preset. Task 4: `fleet-enqueue --via-broker`, with upload URLs
re-signed when they get old. Task 5: `fleet-results wait` and `fetch --via-broker`. Task 6: the token reader
(Secret Manager through gcloud). Task 7: the runner, with job types registered in code. Task 8: the run panel, the
chapter-view dots and the "pass 1 not run" queue reason. Movies run like scenes (maintainer, 2026-12-06).

**Numbers:**
- Broker suite 1026 passed after Task 1, 1185 after Task 5; review suite 749 passed after the merge with the design
  pass, 797 after Task 8, plus 86 JavaScript checks for the panel logic. Task 8 alone had 22 mutations, all caught.
- Two parallel tracks: Tasks 6-7 (review package) ran beside Tasks 4-5 (broker package) in a second worktree, merged
  clean. Task 8 waited for the design pass to reach main, then merged it first.
- Review rounds: Task 4 one fix round, Task 5 two, Task 8 two; every task had a scoped re-review.
- The live run (shot count, time, MB, dead jobs) is the maintainer's; this entry gets those numbers after it.

**What went wrong, and what it taught:**
- **The fake broker had no expiry and signed derived results.** Review found the chapter failed with a misleading
  error against the real route, and that a 100-URL scene on a slow uplink would 403 after 300 s. **Lesson:** a fake
  imports the real rule (`s3.SIGNABLE`, `s3.PUT_SECONDS`) and models time (a fake clock); the fix re-signs the
  remaining files once a URL is older than 240 s.
- **An ignored report was force-added into a commit.** It could have carried local paths; the controller amended it
  out before any push. **Lesson:** never `git add -f`; the privacy hook checks content, not whether a file was meant
  to be tracked.
- **A scene id outside the ADR 0039 rule made pages return 500.** The first check was `ch\d-s\d`, but the demo uses
  `d1-s006`; later a non-conforming id reached the snapshot. **Lesson:** validate with the rule the rest of the system
  uses (`[a-z0-9][a-z0-9-]{0,62}` plus Windows device names), and test an id the demo data really has.
- **A requeue race.** A requeue and a run's own updates both changed run state, and the first lock test passed even without the lock
  (review found it vacuous); a later fix made requeue mutate state under the run lock.
  **Lesson:** mutate the lock out and watch the test fail; a test that passes without the lock tests nothing.
- **The shutdown token leak.** The review found that closing fleet-review left `fleet-results wait` polling for hours
  with the admin token in its environment, and that a step could start during shutdown. **Lesson:** a child process
  inherits your secrets; shutdown must kill the whole tree and refuse new starts under the same lock that tracks the
  live set.
- **Parked, not fixed:** a Stop button, step timeouts, `run_tree` ignoring its args, Ctrl+C under the POSIX process
  group, cleanup after a hard kill, and the POSIX reap race. They are listed in the runbook section "Running pass 1
  from fleet-review".

## The runner's first live run: one open clip through real S3 (2026-12-06)

**What ran:** the by-hand drill from the runbook, before any footage. One 10 s Creative Commons clip (the Big Buck
Bunny sample, 991 KB) as data class `open`, chapter `ch9`, scene `ch9-s001`, worker `colab2`. Enqueue through the
broker's presigned PUT, the worker's lease and presigned GET, `qwen3-vl:8b-instruct` on 5 frames, fetch. Result: "1 done,
0 pending, 0 mismatched" and a correct description (a sunlit forest, a tree whose roots form a hollow). This is the
first time the urllib PUT and GET ran against real S3; every test before used a fake broker.

**What failed first, and what it taught:**
- **The checkout was stale.** The command ran from a `main` still at the commit before the day's three merges, so
  `fleet-enqueue` had no `--via-broker` ("unrecognized arguments"). Merging a PR moves `origin/main`, not your local
  `main`; the feature work lived in worktrees, which hid it. **Lesson:** pull the checkout you run from before a drill;
  the runbook now says so.
- **The vault's admin token was stale.** The token was rotated on 2026-11-26 (Secret Manager version 1 disabled three
  minutes after it was made); the broker reads `latest`, the vault kept version 1, and the broker answered 401. Found
  by comparing the two copies without printing either. **Lesson:** a second copy of a secret drifts at the first
  rotation. That is the case for the panel's design (ADR 0069), which reads Secret Manager at run time and keeps no
  copy; the runbook now has a compare-and-refresh step for the by-hand path.
- Both failures cost nothing: arguments are checked before any upload, and a refused token registers no job.

**Numbers:** one clip, 991 KB, 10.0 s; 5 frames sampled; one result of 708 bytes. Cost: free (colab2's GPU; S3 well
inside the free plan).

**Then the panel, on footage.** One button on `ch1-s004`: signed in through Secret Manager (no vault, so no stale
copy to trip on), cut 3 shots, enqueued, colab2 ran them, "3 done, 0 pending, 0 mismatched". The enqueue said "0
uploaded, 3 already there": the broker kept clips an earlier run had sent under 7 days ago (ADR 0069), so this run
reused the upload and did not repeat it. **Lesson:** a drill can pass without exercising the step you meant to test.
Read what each step did, not only that it finished; here the open-clip run had already proved the upload.

## The names page on real data: two things 8 reviews and 42 browser steps missed (2026-12-06)

First use on the real ch1 data (`names-migrate`: 30 speakers; then a 31-speaker view under ADR 0085, rewritten from
the page). Two problems only a person using it found:

- **No way back to the page.** The only links to `/names` were the queue's names item and links inside the page. Once
  the item was gone (the rewrite cleared it), the page could be reached only by typing its address. Every review and
  the browser check tested the page while it had work, so the link was always there. Fixed: a permanent **Names**
  link beside "Next scene" on the queue, with the undecided count ("Names · 3 to decide"); the maintainer chose the
  queue header over every page's header.
- **The opened row hid under the sticky header bar.** Opening a row scrolled its top to 0, under the 52 px bar, and
  names-check passed because its "in view" test accepted `top >= 0`. Fixed for every page in `review.js`: the root's
  `scroll-padding-top` is the bar's measured height plus 8 px, so every `scrollIntoView` and `#anchor` jump stops
  below the bar; the check now requires the row's top below the bar (red on the old code: row top 0, bar bottom 52).

**Lesson:** a browser check proves what it asserts, and "in view" was the wrong assertion for a page with a sticky
header. And a page that is reached only through a to-do item disappears when the to-do list is empty: test the empty
state's navigation, not only the busy one.

Also from that session: the queue and the page seemed to disagree about "out of date". An in-memory `TestClient` run
against the real folder (printing only yes or no) showed both said yes; the warning box was there but missed, and the
rewrite and the check build the same 31-speaker view, so the warning cannot flap.

## A character called "More": one case-blind matcher, two kinds of failure (2026-12-06, ADR 0086)

The real ch1 record has a character named **More**. Every name check shares one matcher (`pass2rules._names_in`):
whole word, case-blind, which is right for "Wren" (it catches a lowercased "wren said"). For More it turned every
ordinary "more" into the name, and the four callers failed in two different ways:

- **Noise, on the safe side:** pass 2's guard and the bible checks refused any text with the word "more" as naming
  More before the reveal, and the chapter views counted More as "said" wherever the word appeared.
- **A spoiler risk:** the names page's moment finder proposes, and pre-picks, the first line where someone says the
  name. For More that was the first line holding the word "more". Accepting the default would date the reveal too
  early, and every guard after it would then let pass 2 name More before the game does.

Fix: a per-name checkbox ("Also an ordinary word: count only this exact spelling") stored as `exact_case: true` (only
when true, so every existing record and view stays byte-identical). A marked name matches only its exact spelling;
every other name stays case-blind. Sentence-start "More" still counts (fail closed); all-caps "MORE" slipping is the
accepted gap. Pass 2 honours it too, and its cache key carries `exact` only when it is not empty, so every scene with
no marked name keeps its key byte for byte (a test pins the old formula) and only chapters with one re-run once. Rejected: case-sensitive for every name (a lowercase leak would slip for everyone) and auto-detection
from the script (invisible, and changes with the data).

**Lesson:** a shared helper's one rule is right or wrong per caller. The same false match was harmless noise in a
guard and a correctness bug in a finder that pre-picks a default. When a matcher has several callers, ask what a
false positive costs in each one. Also: the worker's view reader checked the speaker keys exactly, so writing the new
field without teaching it would have made pass 2 refuse every chapter with a marked name. Reading every consumer of
the file before changing its shape found it; a worker test now pins that the field loads (and only as `true`).

## A CI job that timed out for a whole afternoon without anyone noticing (2026-12-06)

The `review-js` job (six browser and JS checks, Edge plus fleet-review on the runner) has `timeout-minutes: 10`.
On 2026-12-06, 5 of its 6 runs were **cancelled at 10 minutes**, on main and on PR branches. The one that passed took
8 minutes, and every cancelled run stopped inside the last check, `listen-check`, after the other five passed. Locally
the same checks pass. Nobody noticed until PR #174's hold script reported "CI FAILED": review-js is not a required
check, so #172 and #173 merged with it cancelled, and a cancel looks like noise rather than a failure.

Fix: `timeout-minutes: 20`. A hung browser still stops; at most 10 more free runner minutes on a public repo.
Later: find what is slow in `listen-check`, or give it its own job.

**Lesson:** a check that is not required and fails by timeout gets ignored. Look at the duration of the passes too:
8 of 10 minutes was the warning, before the cancels started.

## The exact-case checkbox could not be saved on the row it was built for (2026-12-06)

ADR 0086's design had two gaps, and the maintainer's first real use found both within minutes. The checkbox was built
for More, whose row is undecided (his reveal is in a later chapter). An undecided row saved its fields only with its
decision (ADR 0070), so the box could not be saved at all without dating the reveal wrongly. And the moment finder
still offered sentence-start lines for a marked name, because it shares the guard's fail-closed matcher.

Fix (ADR 0087, Proposed): a "Save, decide later" button on undecided name rows sends a plain "edit" (known_from stays
"unset", decided_by untouched, the row stays undecided and guarded), and the finder offers a marked name only where it
is said as a name (`_said_as_name`: exact case, and at a sentence start only when called out). Guards, bible checks
and views keep the fail-closed rule. 7 new pytest cases and 4 browser checks. One browser check first passed without
the fix: going to the same URL and hash does not reload the page, so it read the ticked box that was never saved. It
now forces a real reload.

**Lesson:** walk a design through the real row's state before building it. ADR 0086's tests used a decided row; the
row it was for was undecided. The second gap is the same lesson as 0086's: a guard's matcher and a finder's matcher
want opposite failure modes.

## The names page asks one question at a time (2026-12-06, ADR 0088)

**What was built:** a card at the top of `/names` holds the next name to decide and asks four questions, one at a
time: name or label; also an everyday word (only when another spelling occurs in the loaded script); the box text
before the reveal; from which line. Each answer saves when clicked, and Back reopens the step before. A name can wait
for later lines (`waiting: {"said": n}` on its record row, never in a view) and comes back when the finder has more
said-as-name lines than `n`. Below the card, a table of every name reads as results (before the reveal, usable from)
with one Save per open row and a count of unsaved changes. New record actions: `wait`, `unwait`, `undecide`.

**Why:** the first real session on the page (31 ch1 speakers) needed a walkthrough for nearly every action. The worst
case, More, needed a button that sat behind a question about roles, started disabled, and came with a wrong line
pre-selected.

**What was learned:**
- *A step is not state.* The record cannot tell "answered step 1" from "never asked" (most rows are names already),
  so the card stores nothing: it opens at step 1 and lights each step's current value. A save's reload carries the
  step in sessionStorage once; a refused save drops it.
- *An answer that changes nothing saves nothing.* Posting "A name" for a name would log an empty row and an Undo
  that undoes nothing; the card moves on instead.
- *Count on the server.* The page shows the said-as-name count, but `wait` stores the server's own count, so a stale
  or edited page cannot make a name return early or never.
- *Waiting is a to-do state, not a guard state.* A waiting name is still unset: guarded everywhere. The maintainer
  ruled that a waiting name that talks in a chapter is written into that chapter's view guarded all chapter
  (`shown_from: null`) instead of withholding the view, so a chapter no longer waits for it; an undecided name that is
  not waiting still withholds the view (ADR 0087).
- *Check the token before acting on a flag.* The mockups flagged the green pill at ~4.4:1, but `--done` has been
  `#386f44` (5.19:1 on paper) since #166; a test now pins every pill at 4.5:1 or better instead of a new colour.
- *The first order is not stable across an answer (a failure the browser check caught).* The card picked the next
  name by "first line that speaks or says it". A step-2 "capital only" answer moves that name's first line later, so
  the redraw jumped to a different name in the middle of its own walk. The fix: a non-final answer redraws with
  `?decide=<row id>`, and the card stays on that name until its last answer; the usual order picks a name only when a
  walk starts or finishes. The pin stays in the URL while the URL carries it, until a last answer clears it. The unit
  tests had passed: only walking the real page showed it.
- *A plan's sort key can fail its own test.* The plan ordered `card_rows` by `(not_in_table, next_key)`; the test
  written from the same plan failed. `next_key` alone, the spec's order, passes.

**Numbers:** new Python tests: 75; browser checks: 61 steps; GET /names on the synthetic 300-speaker, 30,000-line
table: 0.41 s; build time: about 1 h 53 min (18:30 to 20:23 on 2026-12-06, first to last commit); cost $0 (local
only).

A fix round followed the final whole-branch review. The page's own filter code dropped `?decide=` from the URL on every
load, so the pin it was built to keep did not survive a reload, and a double click or a held Enter reported a good save
as a conflict. It now carries the pin, blocks the buttons while a save is in flight, and refuses a blank box.

## 2026-12-06: field borders at 3:1, and two button states after a refused save (ADR 0089)

**Built:** a `--field-edge` token (light `#857d70`, dark `#7a7263`) for every border a user types into (7 of the 34
`--rule-soft` uses; the other 27 are dividers and card outlines). The settle step of `guarded()` now re-runs the
rules that decide Keep and every row's Save instead of restoring the state from before the save; the card's
shared-form box goes through `guarded()`.

**Learned:** the old border was 1.42:1 (light) and 1.37:1 (dark) on `--raised`; the new one is 3.80 / 3.50, and 3.54 /
3.84 on `--paper`. The same bug showed up twice in one function: "put it back as it was" is wrong whenever the page can
change during the wait; asking the rule again is right. Red first: the refused-save check failed (`Save` came back
enabled on a clean row) and the double click on the shared box sent 2 POSTs instead of 1.

**Numbers:** 2 new Python tests, 1 new Node unit test, 3 new browser checks (64 total); cost $0.

## 2026-12-07: one canonical set, an inventory page, and a check that holds it (ADR 0091)

**Built:** theme tokens as `light-dark()` pairs; the seven contrast failures fixed globally; canonical shared
rules with forceable states; `/styleguide` (demo only) showing every kind in both themes with the open drift cases;
`design-check.mjs` (eight rules, the seven plus `themes`, each proven red with `--mutate`); the `fleet-design` skill.

**Learned:**
- *`light-dark()` resolves per element, so it needs `color-scheme`.* The function picks its side from the
  `color-scheme` of the element it is used on. One token written as a pair replaces a light block plus a dark override
  block, and the `/styleguide` page can show both themes side by side by setting `color-scheme` on two columns.
- *WCAG 1.4.11: a fill can be the edge.* A control whose fill against the page is under 3:1 needs a border that
  is 3:1; a solid fill that is itself 3:1 against the page needs none. The contrast list has both cases.
- *A size check compares at the same viewport width.* With fluid type (`clamp()`), two copies of the same heading
  measured at different widths differ for no reason. The check measures every record at one width, then compares.
- *`aria-describedby` reads hidden text.* A reason for a disabled control must exist only while the control is
  disabled, or it describes a state the control is not in.
- *A drift sample that matches its own selector can never go stale.* The check skips samples outside the theme
  columns, so a fixed page shows up as a stale allowlist entry.

**Numbers:** `design-check`: 8 rules, a full run of about 26 s over 8,628 records. Findings on the first full run: 17
FAIL, then 12 after the first pass of reconciling the drift list with the findings, then 0 after the page fixes from
the coordinator's rulings, which applied the maintainer's approved rules and mockups (ALL PASS (8)); the DRIFT findings were A15 4, A16 2, D1 36, D19 4, D5 4. Open drift cases in `styleguide.DRIFT`: 22, of which 5
excuse a check rule (the other 17 are shown, not checked). Contrast, before to after: 1.48 to about 6, 1.32 to 3.5,
1.42 to none (the fill is the edge), 1.04 to over 10, 3.08 to over 10, 3.03 to about 6. The stage problem token
`--fleet-conflict` is 5.9:1 against `--fleet-stage` and 5.4:1 against `--fleet-stage-2`; `.stage .pill.todo` was 1.14:1. Cost $0.

**Failures along the way:**
- The images-ready wait first skipped every lazy image, and every frame image is lazy, so it waited for nothing. The
  skip had cut the run from 429 s to 25 s, which looked like a win. The fix waits for lazy images in view only: 26 s.
  Lesson: a fast check is a suspect, not a result.
- The select min-height change set it to a `calc()` (37.9 to 39.6 px, under the 40 px floor), which broke two pins
  from the canonical shared rules change. The per-task reviews ran only the narrow tests, so it surfaced at the next full pytest run. Fixed
  with `min-height: 40px` and a `height` calc.
- The first reason links were static: a hidden "no voices" note still described Save speech rate, and an enabled Save T
  was described by what it would do. The link must exist only while the control is disabled.
- The drift section's own "today" samples would have matched their own DRIFT selectors, so no case could go stale.
- `bible-check`'s lightbox click flaked once in four runs (during the global contrast fixes).
- The 12 findings no spec case named (3 accent uses, 9 disabled controls without a linked reason) stopped the run for
  a ruling; the rulings applied the approved rules and mockups.
- The final whole-branch review caught three misses every earlier check passed: stale detection covered only drift
  cases that excuse a rule (now a case whose selectors match nothing on any page is stale too); Tab on the way to Undo
  counted as the next action, so a keyboard user had about 10 s to reach it; and Undo's hover and focus turned
  `--accent` on the toast's `--ink` fill (3.2:1 light, 2.4:1 dark).

## 2026-12-07: leftover clips and a one-card queue (ADR 0090, 0092)

**Built:** leftovers (every stretch of 2 s or more that no scene covers) computed live from the shown borders on each
page build, so nothing is written until the reviewer acts; the leftover page and the queue card with four equal
choices (add to the scene before or after, make it a scene, nothing to describe here) plus Skip for now; leftover
scenes with their own ids (`<chapter>-x<NNN>`) that the segmenter skips; the queue as one card in dependency order
(Disagree, Borders, Leftovers, Describe, Check) with a stage line, a stage-change line and a toast with Undo that
survives the reload; saves that return to the queue; the chapter view's hatched leftovers, muted skipped stretches
and coverage. The browser check now walks the whole loop on the demo.

**Learned:**
- *Derive, don't store, what the log already implies.* A leftover is the complement of the shown borders inside the
  chapter's extent: one pass over tens of scenes per page build. Storing it would need an invalidation rule for every
  border save and every revert; deriving it needs none, and a revert brings the same leftover back at the same address.
  The PostgreSQL mapping is a view over the corrections table rather than a second table kept in sync by triggers.
- *A float in a URL is matched within a tolerance, not as a string.* `412.5-453.5` and `412.500-453.500` name the same
  leftover; the address is parsed and compared within `EPS` (0.5 ms).
- *Neighbours are a question about now.* Scenes were ordered by the machine's starts. A leftover scene fills time a
  moved border left, which can start after that neighbour's machine start, so the two looked like they overlapped.
  Ordering by the current start fixed it.
- *CSS specificity beats source order.* `#toast { pointer-events: none }` (an id) outranks
  `.toast.has-undo.show { pointer-events: auto }` (three classes) wherever it sits in the file. Every page's toast has
  the id, so a mouse click on Undo fell through to the page. The design-system inventory used the class only, so it
  never showed the problem.
- *An idempotent choice is a 409, not a second write.* Two tabs, or a double click, can send the same leftover choice
  twice; the second finds no leftover at that address and writes nothing.

**Numbers:** the review suite was at 1355 passed before the browser walk; the walk added 2 tests (the neighbour order,
the toast's pointer rule). `browser-check.mjs`: 166 checks before the walk, 179 after it, 26 to 28 s a run. `capture.mjs` adds 40 PNGs (5 views, 2 widths, 2 themes,
first screen and whole page) to its run. The demo has one leftover
(8 s, 128-136 s); the walk makes `d1-x002` from 5 s of it and marks the other 3 s as nothing to describe. Cost $0.

**Failures along the way:**
- The Undo click: an earlier check's mouse click on the toast's Undo did nothing, and it was put down to the toast
  still sliding in, so that check pressed `u` instead. The walk clicks only after the slide-in has finished, and the
  click still fell through. `elementFromPoint` at the button's centre returned `<html>` with `pointer-events: none`
  computed on the toast: the specificity bug above, live since the canonical toast rules. A keyboard workaround had
  hidden a mouse bug through a whole round of work.
- The walk's first "Make it a scene" turned the queue's first card into a Disagree card: the new `d1-x002` (131-136 s)
  sorted after `d1-s007`, whose machine start is 128 s but whose shown start is 136 s, so both confirmed borders
  "disagreed". The earlier check had undone its scene before looking at the queue, so it never saw this.
- The far-neighbour sentence: when a border moved, both neighbours are flagged, and the far one first read as if
  its own border should follow. It now says "You moved ch1-s002's end by +2.2 s; check that this scene still meets
  ch1-s002."
- The brief's walk did not fit the demo as written: a skip never leaves its stage, so the leftover card can only come
  first once Disagree and Borders are empty (the check confirms them through the API). The demo's Check items cannot
  all be cleared through the API (pass 2's flags are in its file), so for the all-clear page the check removes two
  inputs from its own demo folder, which every demo start rebuilds.

## 2026-12-07: the story bible, one character at a time (ADR 0092)

**Built:** the bible page shows one character: "Ilse · 1 of 5" with ← Previous, Next → and a searchable "All
characters" list (To mark first, Done folded); fixed-size frame tiles with Keep | Drop, a grease-pencil circle that
draws itself on Keep, and "Splits off"; at most 8 tiles, then "Show N more"; "Keep the rest as suggested (N)" with
Undo; a progress line; Confirm on the last character, disabled with its reason until every character is done. Each
answer is a mark (`bible.marks`, the whole map per row against the draft's hash): no schema change, and a new draft
resets them. The demo gained a lamplighter in all nine shots of d1-s001..d1-s003, so "Show 1 more" exists. The
browser check was rewritten for the new page, and five design-drift cases the old page needed (D3, D4, D12, D22, A16)
are gone.

**Learned:**
- *Every reply that carries the whole state must apply in the order it was asked for.* A mark's reply is the
  entity's whole marks map. Keep and Drop clicked quickly on one tile sent two posts; if the Keep reply arrived
  last, the tile showed an answer the server no longer held. One queue per entity (a promise chain) fixes it.
  This is the same rule as optimistic concurrency in PostgreSQL: a whole-row write needs ordering or a version check.
- *An Undo is only safe while its action is still the newest one.* "Keep the rest" writes one marks row; any later
  answer writes another row holding the whole map. Undoing the older row after that would not bring back what the
  reviewer saw. So the toast's Undo goes away at the next click anywhere else.
- *Hidden is not the same as gone.* Clearing the "Suggested: …" text after an answer let Keep | Drop slide 12px to
  the side, and hiding "Keep the rest" after the last answer pulled the fields up 53px. The text now stays in the
  layout, unseen (`visibility: hidden`), and the button's row keeps its 40px.
- *`overflow: hidden` changes how small a grid lets a box get.* A box that clips its overflow has a minimum size of
  0 in a grid, so a 200px tile squeezed Keep | Drop from 130px to 118px and cut "Drop" in half. `min-width:
  max-content` stops it. The suggestion now has its own line above the buttons, because beside them it needs about
  66px that a four-column tile does not have.

**Numbers:** on the demo's 16 frames (5 characters), answering one frame at a time takes 16 presses. With "Keep the
rest" it takes 5 presses, plus one place click and one Save for Cass. `bible-check.mjs`: 55 checks (the old page's
walk had 39), about 18 s per run: layout and contrast at 1440 and 900 in both themes, then the walk at 1440 light.
`design-check.mjs` passes with 4 open drift cases on all pages (A15, D1, D5, D19); the bible page has no findings.
js-check: 148 tests. Cost $0.

**Failures along the way:**
- The out-of-order mark replies above. A code review caught them before any check did. They are now covered by
  js-check (the queue) and bible-check (Keep then Drop in one tick, compared with a fresh GET of the page).
- A place click on Cass saved the click, but the marker never moved until a reload. The refresh repainted the tiles,
  but the marker is only drawn when a tile is built. Now a refresh that changes the place, the frames or placing
  rebuilds the tiles.
- The stale `.cand` leak: the names page's unscoped `.cand` rules (a pointer cursor, a grid) also styled the bible's
  old candidate tiles. Scoping them to `.ncard`/`.nrow` exposed one more leak: `.sg-cell figcaption` reached into
  the inventory's tile sample and dropped its caption to 2.47:1.
- The rewritten check found three layout faults in code that had passed its unit tests: the sliding Keep | Drop,
  the fields jumping up, and the clipped "Drop". A screenshot found the fourth: the first fix for the clipped
  "Drop" broke "Suggested:" in the middle of the word.

## 2026-12-07: the border editor in the design system (ADR 0093)

**Built:** the scene border editor follows its approved "After" board. An invalid pair shows one red line on the row
that caused it ("Before the start" on End, "After the end" on Start) instead of the accent line under the stage. A
disabled Save says only what blocks it ("Fix the end first", "No border moved"), and the "Save keeps it" line is
gone. Times read `1:30.00`, a move reads "6.00 s earlier", and frame numbers sit in a closed "Exact frames" fold. The
kicker is just the scene, the summary says whose borders these are, and History has no count. The rules live in a
small pure script, `borders-plan.js` (the clock, the moved words, the save state), tested in Node; the page draws
from it.

**Learned:**
- *A `summary` with `display: flex` loses its triangle* in Chromium and Edge. The "Exact frames" fold looked like a
  bold label, not something to open; the screenshots showed it and the final review named it. The fix keeps the
  summary a `list-item` and reaches 40px with padding, as the other fold on the page does.
- *Round once, from the smallest unit.* A clock built from seconds and `toFixed(2)` prints 59.999 s as `0:60.00`;
  built from rounded centiseconds it prints `1:00.00`.
- *What counts as "changed" must match what is shown.* Save was enabled by a 1 ms difference (a slider step) while
  the clock and the moved words showed nothing. Now "changed" means at least half a frame, the same threshold the
  words use.
- *Use the canonical kind, not a near copy.* The row error first got a new `.invalid` class; the inventory already
  had `.field-error` for exactly this.

**Numbers:** browser-check 200 checks (was 185 on the queue run); js-check 157 tests; review pytest 1441 passed.
`scripts/check.sh` exit 0. Three tasks and one final fix wave, each reviewed. Cost $0.

**Failures along the way:**
- The fold without a marker and the reason floating at the top of the buttons got past three task reviews that read
  the diff; the screenshots found them.

## 2026-12-07: the chapter page in the design system (ADR 0093)

**Built:** the chapter page is one list and one panel. The header names the next scene (`Review next →`), the strip
and the rows in story order share one selection, and a detail panel shows the selected scene, leftover, skipped
stretch or line (beside the list, or under the row at 390 px). Marking choices, the leftover's four choices and Skip
for now work in the panel, each with Undo; Timing details holds the alignment plot. Its own browser check,
`chapter-check.mjs`, replaces the chapter section of `browser-check.mjs`. The shared drift list lost D16 and D5.

**Learned:**
- *A click can be lost before it lands.* Pressing a dot focused the plot, the focus handler redrew the dots, and the
  dot under the pointer was gone when the mouse came up. The plot now redraws on focus only for the keyboard
  (`:focus-visible`).
- *A fixed toast needs a z-index.* The Listen links (`z-index: 1`) sat above the toast, so a click on Undo opened the
  scene's listening room instead. The check now asks which element is topmost at Undo's centre.
- *Two saves, one Undo, is a test of its own.* Undo posts the mark captured before its own save; the check marks twice
  and undoes once and reads the mark back from the API.
- *A drift entry that excuses nothing is a failure.* Deleting the chapter's two D5 selectors left D5 excusing
  nothing, so design-check failed until the whole case went.

**Numbers:** chapter-check 57 checks, 13 s; browser-check 163 checks, 27 s (was 200 with the chapter section);
design-check ALL PASS (7), 30 s; js-check green; review pytest 1454 passed. Proof the new check can fail: with the
panel's acceptance note switched off, the check for d1-s003's note failed and the rest passed; reverted.

**Failures along the way:**
- The first full run failed on the dot click and the Undo click above; both were page bugs, not check bugs.

## 2026-12-07: pass 2, one text at a time (ADR 0093)

**Built:** the pass 2 page is a list beside one large text. A verdict moves to the next text without one; keys 1/2/3,
E/D, J/K. One **Save review** sends a new `review` action (texts, importance and verdicts in one request) that writes
through `Store.add_many` in one transaction; its toast has Undo, and the page stays put. In the queue a pass 2 scene is
now one card (`pass2review.scene_cards`) whose reason lists every open part, so open and done count the same units.
Six tasks, commits 07dc006, 4e45f06, 67ce4d4, a1d61a4, 786af77 + 991a9a3, 0e4e75b, 0d1de5e (task 6 fix), then a final fix wave after the whole-branch
review; each reviewed before the next.

**Learned:**
- *SQLite autocommit needs an explicit `BEGIN`/`COMMIT` for an all-or-nothing write.* Without them each INSERT commits
  alone; the mutation that removed the transaction lines failed the atomicity tests while the happy-path test still
  passed. In PostgreSQL the same is one `BEGIN; INSERT ...; INSERT ...; COMMIT;`, and a failed statement aborts the
  whole transaction until `ROLLBACK`.
- *A pattern written against the plan's example, not the real data, drops everything.* Check the real string first.
- *A toast's Undo is global state.* Two live Undos mean a key press can target the wrong one.

**Numbers:** pass2-check 28 checks, js-check 176 (all pass), listen-check 148, design-check ALL PASS (7); pytest 1485
passed, 1 skipped after task 5; fix rounds after task 5, task 6 and the final review. pass2-check is now 33 checks
(31 before the final wave). Cost $0.

**Failures along the way:**
- The plan's flag-note pattern `(?![\w:])` would have dropped every gap-overflow note, because the real reason reads
  "line KEY: ...". The task review caught it; the fix matches per flag kind. Lesson: test with the real reason strings.
- The brief's `pass2.js` failed 5 browser checks: an earlier "Use suggested" toast's Undo stayed live, so U undid the
  wrong thing. Fixed by dismissing the open toast when a save starts.
- The brief's Node tests let two mutations survive in `pass2-plan.js`; two assertions were added to kill them.
- design-check flagged `button.lrow` as a secondary button; the list rows use the canonical row-button kind instead.
- Task 6 fix 0d1de5e: an answer changed during a save was marked saved but never sent, and focus dropped to the body
  when the shown text changed. The task review caught both; three browser checks were red first.
- Final review: `add_many` ran COMMIT outside its `try`, so a failed COMMIT left the transaction open on the app's only
  connection and every later BEGIN raised. COMMIT is now inside the try (a failed COMMIT rolls back). The same wave
  escaped `seq` in attributes (now `int()`, a bad value raises), corrected the page's agreement-score copy, kept focus
  after Save review, and kept Save off while an Undo runs. Lesson: the cleanup path must cover the last statement too.

## 2026-12-07: the listening room as a script (ADR 0093)

**Built:** the listening room is "The script": the texts in time order beside a sticky player, each with a "✓ heard"
mark and an editor that opens in place. One header primary (Play from start, then Keep listening, then Mark texts
reviewed) and one Save edits. The speech rate no longer saves by itself: after a full play with a voice, **Use this
rate** saves it, and its toast has Undo through a new `POST /api/speech-rate/undo`. Six tasks, each reviewed before the
next, plus a fix round after each of tasks 3, 4 and 5 and a final fix wave after the whole-branch review.

**Time:** about one working session, split by a stop: the branch's commits run from 13:49 to 18:06 (UTC-5, author
times), with the stop between 15:29 and 17:46, mid task 5's fix round; about two hours of build time.

**Learned:**
- *A pure rules file keeps a 450-line DOM script testable.* `listen-review.js` holds script order, heard, the primary's
  state and the answers; Node tests cover it without a browser, and the browser check only covers wiring.
- *A "heard" rule must be defined over what the schedule actually says.* Counting every text would block the primary
  at default verbosity, since a detail quiet moment is never spoken at essential. Heard counts what the mod says in
  place at the current switches; Speak and Play from here never count by the click.
- *Reuse the existing design kind.* design-check flagged the script's rows as 12.8px padding against the canonical
  8.5/12.8 of `row-button`; the page's CSS was wrong, not the rule, so the fix was one padding value.

**Failures along the way:**
- The plan's new `list-row` kind was not needed: `.rowbtn` already existed from pass 2 and chapter. Check the merged
  tree before adding a kind.
- A stopped fix round left two mutation breakages in the working tree (`if (false)` in `marks()`, a removed
  `syncRate` call). The next implementer found and undid them. Lesson: a mutation is applied and reverted inside one
  command, never left across a stop.

**Numbers:** pytest 1497 passed, 1 skipped; js-check 183 (fail 0); listen-check ALL PASS (186); design-check ALL PASS
(7) after one padding fix (after the final fix wave). Cost $0.

## 2026-12-07: Names and History in the design system (ADR 0093)

**Built:** History says "in effect" once, shows kinds as text, links back to the scene and hides record ids behind a
switch; Revert now answers with a toast whose Undo calls a new `POST /api/correction/{id}/undo`. The Undo is a new
row that copies the reverted one (the log stays append-only, no new kind), refused with 409 when the target moved on.
Names shows saved answers as pressed segments, says "Not saved" only when true, keeps one accent rule and one primary,
and answers a saved reload with a toast and Undo. A global U key presses the visible toast's Undo where a page has no
handler of its own. Two extra tasks: the chapter panel's lines show their script text (maintainer: yes), and
`capture.mjs` works again on the rebuilt chapter page and shoots names and History at 1280/390.

**Time:** the branch's commits run from 19:07 to 20:12 (UTC-5); `scripts/check.sh` took 17 min 23 s.

**Learned:**
- *Undo by copy beats undo by delete in an append-only log.* The copy needs one rule (the revert must still be the
  newest row on its scene and target), and History shows both rows, so nothing is lost and nothing is rewritten.
- *A shared key needs one owner per keypress.* Four pages already handled U; the global handler listens on `window`
  after them and skips when `defaultPrevented`, so one press never fires two Undos.
- *A default is not a saved answer.* The names card pressed "No, any spelling" for rows with no `exact_case` key; the
  final review caught it as a pre-selection, and the fix presses an answer only when it was saved.

**Failures along the way:**
- The plan was written three merges back; a refresh pass found the U key already owned by four pages, D5 already
  deleted and a test asserting the old label. Lesson: re-read shared files at the current tip before executing.
- `capture.mjs` failed twice in a row: first on the chapter's removed dot, then on a bible ready test that could never
  hold on the one-card page, hidden until then by a wait that returned false silently. Every wait now throws.
- Task 4 left names.js reading a selector the new markup no longer had, so the page threw on input until Task 5.

**Numbers:** check.sh exit 0: review pytest 1528 passed, 1 skipped; names-check 72, chapter-check 71, browser-check
171, design-check 5; js-check 185 (fail 0). Seven tasks, fix rounds after tasks 2, 3 and 7, one final fix wave (six
minors). Cost $0.

## 2026-12-07: the rebuild PR's first CI run (#180)

**Failed:** two checks that local check.sh never saw.
- chapter-check: CI's headless browser matches `(hover: none)`, and the page then shows Listen on every row on purpose. The check expected it hidden on unselected rows. It now asks the browser which case applies.
- CodeQL py/polynomial-redos on the leftover address regex (`\d+`): digits are now bounded to 7, and a test refuses an 8-digit address.

**Learned:** a check that reads computed style depends on the browser's media features; local Windows has a mouse, CI has none. The draft PR's CI ran but nobody looked at it until the merge.

## 2026-12-07: Blender render jobs on the fleet (ADR 0094)

**Built:** a second job kind, `blender-v1`: the worker downloads a pinned Blender (5.2.3) itself, takes several
kinds from one process (`FLEET_RUNNER=pass1,render`), caches render inputs by hash, and `fleet-render` submits a
`.blend` as chunked jobs and fetches hash-checked frames. No broker code changed: the result cap is configuration.

**Learned:**
- A job kind can be nothing more than a prompt version plus a "model" that means something else (the Blender
  version): the content-addressed result key did the rest, including reuse on re-submit, once job ids came from it.
- Blender runs its command-line arguments in order: `-S`, `-o`, `-s`, `-e` before `-a`, or they apply to nothing.
- tarfile's `data` filter (3.11.4+) checks links against the disk as it extracts; a name-only check misses chains.
- A lease heartbeat has to cover everything that holds the lease, not just the work: the upload and the completion
  too. Pass 1's kilobyte results hid that for months; a 512 MiB render chunk would not.
- Killing a child is three problems, not one: the timeout (kill the tree), the worker's own exit (os._exit runs no
  finally, so the exit path must do it) and a kill from outside (only the kernel can help: a Windows Job Object).

**Numbers:**
- Smoke run (real Blender, Windows, CPU): 2 passed in 30.65 s; seconds_per_frame 1.745 at 64x64, 4 samples
  (includes Blender's start-up); download + verify + extract 16.8 s; the Windows zip's hash verified.
- Linux archive: hash verified, 6546 entries, 79 symlinks (all inside), 0 hard links.
- End-to-end run on the fleet (archive size, chunk zips, wall time, per-device seconds per frame): not run yet.

**Failed / surprised:**
- download.blender.org answers automated clients with a Cloudflare 403 (even from my own shell). The pins now list
  two mirrors first and blender.org last, and the sha256 is the only trust anchor: a bad mirror can only cause a
  refusal.
- The first timeout killed only the direct child: on Windows a launcher process sat between the worker and the real
  interpreter and held the output pipe, so a 1 s timeout took 60 s. The fix kills the whole tree by PID, which
  brought its own hazard: killing a PID after the child was reaped could hit a reused PID, so the tree is killed only
  while the child still runs. The same launcher fooled the first version of the new hard-kill test (the venv's
  `python.exe` holds its own kill-on-close job), so the test now runs its stand-in worker on the base interpreter.
- An unbounded unzip of worker results (a zip bomb) was caught in review: fetch now checks declared sizes and the
  bytes actually read before writing anything.
- The final review found the heartbeat stopped before the upload: with the broker's 60 s lease, a large chunk could
  expire mid-upload and be rendered again, or go dead after three tries.

## 2026-12-08: the first render on the fleet, and a scene with no camera

The first real render batch (24 frames, chunks of 6) went to a Colab T4 worker running `RUNNER = "render"`.
Everything up to Blender worked: lease, scene download, Blender 5.2.3 started (so the `RENDER_PACKAGES` list is
enough on Colab), and Blender picked OPTIX on the T4. The test scene, a course exercise file, had no camera.

**Failed:** "Cannot render, no camera" was reported as `model_error`, so each chunk ran Blender on the GPU, again
on the CPU, and the broker re-leased it: 8 Blender runs per chunk for an error no device or retry can fix.

**Learned:** a fallback or a retry only helps a transient failure. Blender's scene errors are now `bad_input`
(not retried, no CPU rerun), matched by an allow-list of exact messages, so GPU driver and memory errors still
reach the CPU fallback (worker 0.0.12).

**Numbers:** first lease 3.4 min after the worker started; each failed attempt took about 1 s per device.

## 2026-12-08: workers update to a release the broker announces (ADR 0095)

**Built:** worker 0.0.13, the first release installed workers update to by themselves. `FLEET_RUNNER=auto` (every
job kind but the test ones; a kind that can't set up is dropped). The broker's `GET /worker-release` (worker tokens
only) serves the version and the app bundle's SHA-256 from Terraform's `worker_release`. A deterministic, attested
app bundle (`fleet-worker-app-<v>.zip`: launcher scripts, hash-pinned requirements, the wheel). A stable `start.ps1`
that, under the installer lock, downloads the announced bundle from GitHub's release hosts only, checks the hash
before unpacking, builds `venv-<v>` beside the running one, switches `current.txt`, keeps two versions and falls
back on any failure; `run.ps1` is one version's session. The Colab notebook installs the same bundle. A parity test
pins the release prefix and the version rule across the broker, the launcher, the notebook, Terraform and the
bundle builder. Eight tasks in three waves of concurrent builders, one worktree each.

**Learned:**
- A redirect is a second host. The plan's `curl -sI` on a real release asset showed GitHub now redirects to
  `release-assets.githubusercontent.com`, which the spec didn't list; without it no update would ever have
  downloaded. Every hop is checked before it is requested, and the broker call follows none (urllib forwards
  `Authorization` on a redirect).
- The trust anchor is the review gate, not a new key: new code runs only when GitHub's bytes match a hash that went
  through a reviewed plan, and the maintainer checks the attestation before copying the hash in.
- A launcher that never replaces itself needs frozen contracts: `run.ps1` returns `@{ FleetEnd = ... }`, and the lock
  is released before any prompt, because the `start.ps1` on a machine is the one its installer shipped.

**Failed:**
- #183's `start.ps1 -TestMode` crashed on main: PowerShell names are case-insensitive, so `$runner = 'smoke'` wrote
  to the `[ValidateSet]` parameter `$Runner` and threw. The tests only read the script's text, so they passed;
  Task 6 found it by running the script, and the fix moved the variable into a function scope.
- Task 5's review found three tests that survived mutation: the redirect test called `NoRedirect` directly
  (dropping it from `build_opener` survived), the cell-order tests checked string order only (`if False:` survived),
  and the 64 MiB cap was untested (`.read()` survived). The fix round made 12 of 12 mutants CAUGHT.
- The same review caught a token gap: the notebook sent `Bearer <token>` to whatever scheme `FLEET_BROKER_URL` had,
  `http` included, before the worker's own https guard ran. It now refuses a non-https broker before the request.
- Task 4's first mutation run (four copies in parallel) was killed for low memory before any verdict; it re-ran one
  mutant at a time.
- Builders corrected their briefs three times: the bundle's zip order (plain sorted, the wheel not last; nothing reads
  the order), the rate-limit test's 0.001/s (the limiter's floor is 0.01/s), and `start.ps1`'s order (the brief
  called the update before taking the lock its own test demanded).

**Numbers:**

| Task | Tests at merge | Mutation verdicts |
|---|---|---|
| 1 worker `auto` | 39 (cli + auto) | 1/1 CAUGHT |
| 2 broker endpoint | 22 endpoint, 129 with app + clearance | 1/1 CAUGHT |
| 3 bundle builder | 8 | 3 CAUGHT; `date_time` mutant SURVIVED, equivalent (zip's default is the same date) |
| 4 update functions | 209 (98 update) | 21/21 CAUGHT; fix round 10/12, SF2a/b SURVIVED on Windows (a Linux-only .NET behaviour) |
| 5 notebook | 49 | 12/12 CAUGHT after the fix round (3 SURVIVED before it) |
| 6 launcher split | 293 passed, 2 skipped | 3 CAUGHT |
| 7 infra | 55 | 1 CAUGHT (by hand) |
| 8 parity + nits | 2 parity, 4 nit tests (7 cases) | 4/4 CAUGHT (3 parity, 1 role check) |

The app bundle for 0.0.13 is 220,158 bytes (the wheel 152,793 of it); a version on disk is that plus its venv (a few
hundred MB). One day of work, 2026-12-08. Not yet measured: the real update and rollback (0.0.14 back to 0.0.13),
which fill in the runbook's "Last drilled".

## 2026-12-08: the first real pass 2 run on ch1 wrote nothing (ADR 0096)

- **What failed:** all 5 scenes. The model never saw the length caps it was checked against, so it wrote about twice the allowed length (box briefs 154-269 characters against 120). The repair note held only codes, so the second try guessed; on s008 it began copying the dialogue (`script-run`). The answer schema let it add `importance` to the orientation.
- **What helped, measured on s008:** caps in the prompt brought box briefs under 120 and box full texts from about 400 to about 230. A word budget (the cap divided by 7) brought box full texts to 213-221 against 200. Raising two caps (orientation brief 160, box full 260) then moved the failure to briefs and quoting: a deterministic model reshuffles its whole answer when its input changes.
- **The comparison:** the same four scenes, prompt, checks and repair. `qwen3-vl:8b-instruct` passed 1/4 in 9-29 s per scene, `qwen3:14b` 0/4 in 20-86 s, `gpt-oss:20b` 1/4 in 37-75 s. Bigger was slower and broke the name rule more often.
- **The lesson:** a check the model can't see is not a rule it can follow, and all-or-nothing validation throws away 20 good texts for one long one when a person reviews every text anyway. Length became soft (flagged), and spoilers and copying stay hard. ch1 went from 0 to 3 of 5 scenes written. s008 still copies dialogue; s007 is too big for the 16k context.

## 2026-12-08: ch1 pass 2 after the reboot: two crashes, one size, one repair (ADR 0098)

- **A leftover stopped the chapter.** ADR 0090's leftover scenes (kind `leftover`, no event) reached `borders.confirmed.json` once the maintainer confirmed three; pass 2 accepted only `evt` and `movie` and refused all of ch1. Leftovers are now kept apart and named as skipped. The lesson: a new value in a shared file needs every reader checked, not only the writer's tests.
- **An old cut crashed the run.** ch1-s001's `manifest.tsv` dates from 2026-12-01, before shots were split into pieces; `KeyError: 'piece'` stopped every scene after it. It is now a named skip ("cut it again").
- **s007 fits.** 21,823 estimated tokens against 12,288 free at 16384. A 32768 tier for that scene only: `ollama ps` 10 GB, 100% GPU (7.8 GB at 16384), 95 s. It then failed on content: a name on the title card, and the repair broke `importance` on all 20 silent entries while shortening them.
- **s008 passed** first try with no problems after the borders changed (8 confirmed scenes, not 5). Not a fix: a deterministic model answers a changed input differently, so the copying may come back elsewhere.

## 2026-12-08: a character appears where they are seen, not only where they speak (ADR 0097)

- **What was built:** the bible draft now suggests, from the game's event data, the scenes where a character is on screen without speaking (`seen_suggestions`, `likely` or `possible`). The bible page lists them per card; one click per scene says "On screen" or "Not here", saved as a `seen` correction with Undo. Confirm writes the accepted ones into bible.json as appearances with `via: "seen"`, and pass 2 (prompt `pass2-v4`, bundle `pass2-bundle-v3`) casts them as present and silent.
- **Why:** on ch1 the protagonist had 2 of 5 scenes in the bible because they speak in only 2. A silent person in the room is what a blind listener most needs to be told, and pass 2 could only name characters the bible placed.
- **What was learned:** keeping the review store's rows in the old shape (no `via`) and adding `via` only when bible.json is written kept merge, split and Keep/Drop unchanged. The catch: "is the bible confirmed?" compared bible.json with the cards byte for byte, so it had to compare against the cards *with* the answers applied, and read a missing `via` as spoken, or ch1's confirmed bible would have turned unconfirmed on upgrade. A test pins that, and a mutation check removing the `via` default fails it.
- **The numbers:** no model call and no footage run (tests use invented event data). Reviewer cost on ch1 is at most 9 cards x 5 scenes = 45 clicks, fewer in practice (only scenes where the event data places a character silent). Worker tests 1,008 passed; review 1,548 passed (Node checks included, 186 of them); 8 mutation checks, all caught.
- **What the review caught:** an independent review found that `via` came only from confirmed appearances, so a character speaking off camera but confirmed as seen was called silent while their lines sat in the same bundle; the builder's own test asserted exactly that. Fixed with five smaller findings (merge kept answers, long-line middle shots, unknown `via`, scoring, per-entity shots), plus a merge rule: an answer covers only the shots it was given for.

## 2026-12-08: seen suggestions beside a reviewed draft (ADR 0097 amendment)

- **What failed (on paper, before it cost anything):** ADR 0097 said the suggestions come from a new draft and that
  "the reviewed text carries over as in ADR 0080". It does not: every review row is keyed by the draft's sha256, so
  `--replace` on ch1 would have orphaned every edit, place click and Keep/Drop mark and unconfirmed the bible. ADR
  0080 never carried text across drafts; it avoided a new draft with a sidecar file. Caught before ch1 was re-drafted.
- **What was built:** `fleet-pass2 bible --seen --evt-dir DIR` computes the suggestions with the draft run's own
  function (moved out of `run` into `speaker_bible.chapter_seen`, so both paths share it) and writes
  `bible.seen.json` keyed by the draft's hash; no model call, the draft is never rewritten. The review app merges the
  file into the cards in one place (`bible_state`), ignores a file for another draft with a note, and drops any entry
  it cannot trust instead of failing.
- **What was learned:** a claim in an ADR about what carries over is a claim about keys; check what the rows are keyed
  by. And "replace the card's suggestions with the file's" would have lost a merged card's union on the next page
  load, so the file is merged in, not swapped in.
- **The numbers:** no model call and no footage run (tests use invented data). The confirmed-bible test shows a
  confirmed bible stays confirmed after the file appears and becomes unconfirmed at the first answer.

## 2026-12-08: "the protagonist" refused as a name on ch1-s004 (ADR 0085 amendment)

- **What failed:** pass 2 refused ch1-s004 descriptions with code `name` ("names someone the game has not shown yet")
  because they said "the protagonist". The guard takes every script-table speaker id, and the protagonist's id is the
  literal word `Protagonist`; the hero's reveal comes later, so the word was guarded there. Yet the bible requires
  that speaker's label to be exactly "the protagonist" (the token's stand-in from `token_fallbacks`). The review page
  and the worker's speaker bible each filtered the stand-in's words out of their own copy of the guard; pass 2's
  checks (worker and listening room) did not. Two checks, opposite answers on the same word.
- **What was built:** the filter moved into `guarded_names` itself (worker and review copies, identical), and the two
  bible-side filters now just call it. Token speakers are found through `token_fallbacks`, not a hard-coded id. The
  token `<HERO_NAME>`, its forms and a default name on the row stay guarded. Two cases in the shared golden file pin
  it for both packages.
- **What was learned:** a fix applied at one call site ("the label passes on the page") leaves every other caller of
  the same rule with the old answer. Put an exception in the function that owns the rule, and let a shared golden file
  hold every caller to it.
- **The numbers:** no model call (tests use invented data). New red tests: worker 2 failed of 5, review 3 failed of 9,
  plus one golden case red in each package; all green after the change.

## 2026-12-09: pass 2 splits a scene too big for one call into windows (ADR 0099)

- **What failed:** ch1-s001, a 106-shot movie, estimates ~46,980 tokens against 28,672 of room at the largest
  context (ADR 0098), so pass 2 skipped it. Trimming was measured and rejected: only ~7,000 of 131,245 shot characters
  repeat word for word, the JSON packaging is 20%, and even text without `appearance` leaves the scene at the limit.
- **What was built:** a scene that does not fit is cut between shot-tied entries into windows of at most 10,000
  estimated tokens; each window and then the recap is its own cached call (`pass2-v4w`), and the results join into one
  `pass2.json` checked as the whole scene. `fleet-pass2 run` chooses the path per scene and logs `windows` and
  `failed_call`; a scene that fits keeps its one call and cache key.
- **What was learned:** smaller windows won. The spike on s001 (throwaway script, each window given the previous
  window's entries):

  | Budget | Windows | Windows passing hard rules | Summary | Joined | Model time |
  |---|---|---|---|---|---|
  | 10,000 | 8 | 7 of 8 (w6 failed `extra`) | failed `name` | 25/30 entries | 121 s |
  | 20,000 | 3 | 2 of 3 (w2 no valid JSON twice) | written | 20/30 entries | 203 s |

  The card plays at the scene's start, so the recap became its own call, and the whole-scene structure check runs on
  the joined result, not on a window.
- **The numbers:** no model call for this change (tests use invented data); the GPU run on s001 is still to do.

## 2026-12-09: the scene editor makes movie scenes by hand (ADR 0100, ADR 0101)

- **What was built:**
  - Pass 2 keeps a failed scene's last answer as `pass2.failed.json`, and never touches a `pass2.json` whose
    `producer` is `"hand"` (run status `hand`).
  - A new page, `/scene/{id}/edit`, starts a draft from the model's answer, the failed answer or blank. It checks
    every entry as you type with a browser mirror of `pass2rules`, tested on the golden files the worker and the
    review app share.
  - **Use as the scene's pass 2** writes a hand-made `pass2.json`, the same document the model writes, with Undo and
    Stop using. Under 62rem a compact player stays pinned under the bar (ADR 0101).
  - The queue sends failed movie scenes to the editor.
- **What was learned:**
  - A browser mirror of a server rule stays honest only when both read the same golden files. Code lists the server
    owns (which problems refuse a Save, which only flag) now travel in the payload instead of being copied.
  - A hash guard plus Undo keeps a single-user tool safe without locks across tabs.
  - The hand-made file is the model's document, so review and export needed only a trust exception.
- **What failed (caught by reviews, each fixed with a test that failed first):**
  - The worker could overwrite a hand-made file written during its run (check, then write). It now checks again right
    before the write.
  - A deeply nested `pass2.json` aborted the backup with a RecursionError.
  - Unreadable inputs to the editor's context answered 500; they now degrade to an empty context.
  - The room linked leftover scenes to a 404.
  - The movie rule existed as three copies; now there is one predicate.
  - Integration: the demo's failed answer met the queue's new failed-scene rule, and two checks that were each green
    alone failed together.
  - The final review found that editor actions silently dropped typed text, and that without the script table Use
    skipped the copied-dialogue check. Both were fixed with a browser case and a server test.
- **The numbers:**
  - 15 tasks built by concurrent builders in separate worktrees; wall time 12:54 to 16:02 from the first to the last
    commit.
  - Tests: review 1656 → 1659, worker 1139, js-check 218, editor-check 26.
  - $0 compute (no model call; tests and the demo use invented data).

## 2026-12-09: the first Edge of the CI browser job gave up on a clock

- **What failed:** `bible-check` (always the first check to start Edge in the job) died with "Edge's debugging port did
  not answer with a page in 30 s: no DevToolsActivePort file yet". Main failed on it twice on 2026-12-09 (runs on
  `f539152`, `3261051`) and the next push was green with no related change; the same message hit PR branches on
  2026-12-05 and 2026-12-08. Of ~40 red runs in three weeks, most were real breakage (ChapterPlan not defined, ffmpeg
  missing, a rate-limit assertion); the timing flakes in `test_windows_console` and the video seek were fixed earlier (#125).
- **Cause:** the wait was a 30 s clock with Edge's output thrown away. A cold runner's first Edge start can be slow,
  and a crashed Edge looked identical to a slow one, so there was never a reason in the log.
- **Fix:** `waitForPage` waits on the condition: a dead browser fails at once with its exit code and last stderr; a
  live one gets 120 s. Three js-check cases use a stand-in browser (crash, slow start, never opens a port).
- **The numbers:** a crashed browser used to take the whole limit to fail (20 s in the red run), now 0.2 s. The runner's
  failure could not be reproduced locally (the one local bible-check run passed), so the true rate is about 2 in the 12 main
  runs of 2026-12-08/09; whether the cause is slowness or a crash will show on the next failure.

## 2026-12-09: can pass 1 see fast action? Nine ways tried (ADR 0103)

- **The problem:** in s006 the scene editor's shot notes never mentioned the monster. Pass 1 sends one frame per 2 s
  (2-8 per shot) to the local 8B model, and its notes describe poses.
- **How it was measured:** 19 shots from four chapter 1 scenes, scored against a hand-made answer key of 24 events
  built from 8 fps contact sheets. With so few events, a difference under 3 is noise.
- **What was tried, and what failed** (events caught; false claims):

  | Try | Events | False | Fast events (of 4) | s/shot | Verdict |
  |---|---|---|---|---|---|
  | A: today's pass 1 | 56% | 2 | 0 | 6.5 | baseline |
  | B: motion-picked frames, event and creature lists | 63% | 6 | 0 | 9.7 | the model ignored the lists |
  | C: generic prompt + bible cast list | 67-73% | 7-13 | 0 | 6.6 | pasted bible looks onto the wrong person |
  | C without the bible | 63% | 9 | 0.5 | 7.5 | keeps most recall, no wrong-person claims |
  | D: one question per motion peak | A + 1 event | +3 | 0.5 | +3.1 | the camera moves, so peaks miss the moments |
  | Dense 360p frames, context shots, "Shot N" | 69% | 9 | 0.5 | 37.7 | +0.5 event for 5.7x the time; 3 of 19 looped |
  | Two runs, keep what agrees | -14% recall | -27% | 0.5 | 2x | the surviving errors are the blind spots |
  | Qwen3-VL 30B-A3B (partial offload) | 58% | 12 | 1.5 | 56 | worse than the 8B on close-ups |
  | Propose (Gemini events), 8B confirms yes/no | 69% | 5 of 20 accepted | 2.5 | 27 | the only local shape that recovered fast events |
  | Gemini 3.5 Flash on Vertex, video with sound, 4 fps | 79% | 1 | 2 + 2 partial | API | best; $0.006 a shot |

- **What was learned:**
  - The 8B model can't produce fast actions even from hand-picked frames (0 of 4), but answers yes/no about them well
    (15 of 16). A model checking its own claims passes about half the false ones: it shares their blind spots.
  - Sound onsets don't mark the events: about 4 a second, and the narration's speech mask hides them. Fine-motion
    benchmarks agree (FAVOR-Bench 2025: 7-8B models 35-44%, the best about 50%), so the fast moments go to the
    scene editor as flags rather than being guessed.
  - Long image prompts at temperature 0 can loop to the token limit; a repetition guard is needed.
- **The numbers:**
  - Local GPU time: about 2.5 hours across the tests on the RX 9070.
  - Gemini: four 19-shot runs for $0.24, then one chapter 1 reference run (189 shots, 4 fps, with sound) for $1.08,
    from the Google Cloud credits (ADR 0103: once, before they expire on 2026-12-25).
  - That run produced 264 candidate events for a larger answer key. The plan's next tests wait for the maintainer to
    correct them.

## 2026-12-10: the model, not the input, limits event descriptions

- **The question:** after nine tries on 2026-12-09, could anything local close the gap to Gemini? Measured on a larger,
  maintainer-checked answer key: 150 real events in chapter 1, with an action subset of 64 events in 40 shots.
- **What failed, locally** (recall on the subset; prompt C is 59%):
  - few-shot examples 58%;
  - "what changed?" per frame pair 31%;
  - the 8B proposing and confirming its own events 61%;
  - sound-event tags 8% relevant;
  - native video through llama.cpp at 9 frames 41% and at 4-8 fps 45%;
  - Qwen3-VL in transformers bf16 on ROCm for Windows 52%, at 79 s a shot.
- **The control that settled it:** the same 220 frames and the same instruction went to Claude (a one-off test), then
  were judged blind. Opus 5.5 got 83% (3 false claims), Sonnet 5.5 75% (1), Haiku 5.5 67% (8), against the local
  8B's 56% (12).
- **What was learned:**
  - Better frames, more data and self-checks don't make a small model see fast action. A stronger model does.
  - llama.cpp caps Qwen3-VL video at 2 fps in code. Stretching the clip's clock with ffmpeg `-itsscale` gets around it.
  - PyTorch for ROCm now installs on Windows for the RX 9070, but a bf16 8B needs CPU offload on 16 GB.
- **The numbers:**
  - About 1.1 h of local GPU time and about 19 GB of downloads.
  - API cost per chapter, estimated from published prices: Sonnet about $1.70 and Haiku about $0.09 through the Batch
    API. Local remains $0.
- **Full write-up:** `docs/research/2026-12-10-pass1-model-comparison.md`. The model choice waits on the maintainer and
  an ADR.

## 2026-12-10 (later): descriptions by Sonnet through Claude Code, shipped as v1 (ADR 0104)

- **What was built:** `fleet-describe` (one isolated `claude -p --model sonnet` call per shot piece, Read tool only,
  dense frames at 4 per second, at most 16, 1280 px). It checks that every frame was read before it writes a
  description, stops at a usage limit and resumes on re-run, and drops descriptions made from an older cut. Pass 2 v5
  and the review app's Describe step read the result. Plan: `docs/superpowers/plans/2026-12-10-pass1-v3-prose-description.md`.
- **The measured run (v1):** 155 of 155 pieces in 27 minutes, no failures, no usage-limit stop. 1,558 frames. Cache
  reads 4.72 million tokens (about 30,000 a piece), new input 4.24 million, output 0.19 million.
- **The scores** (blind, a fresh judge each round, 64 events in the action subset):
  - s001 validation scene (86 events): 79% recall, 1 false claim. The earlier tuning run on the same scene scored 79% with
    5 false claims.
  - s006 and s007 (64 events): 73% recall, 3 false claims. **This misses the ship rule** (at least 78%). The tuning run's
    texts scored 81% on the same events, under a different judge, so the gap may be partly the judge.
- **What failed, and why it is kept:**
  - **Reading one frame per turn (v2):** 76% against v1's 71% on the same judge, p = 0.12, with about 11 times the cached
    input (16 million against 1.5 million for the same 49 pieces). Not shipped.
  - **Reading four frames per turn (v3):** 70% against v1's 73%, p = 0.23. Not shipped.
  - **Batching shots in one agent:** 3 of 154 texts described a neighbouring shot, so each piece is now its own call.
  - **The first stream check** counted Read requests, not frames the model received. Final review found it, and it now
    counts only reads that returned without error, from the main thread.
  - **A stale description could survive a re-cut** because the writer stored a hash that no reader checked. Now both
    readers compare it with the manifest.
- **What I learned:**
  - The model, not the number of frames, was the limit: each extra turn of reading cost about ten times the cached
    input for no clear gain.
  - Judges differ by about 5 points on identical text, so only comparisons within one judge hold. Two of the numbers
    above came from different judges, and the portfolio must say so.
- **Still open:** pass 2 v5 has not run. The laptop's Ollama is not reachable, and running it on the PC needs an
  explicit OK (ADR 0063). ADR 0104 is Accepted (2026-12-10). Its pull request is held for the maintainer to merge after
  these results are read.

## 2026-12-11: five fix loops on pass 2 (v6, ADR 0105 Proposed)

- **What was built:** pass 2 v6. Each entry carries its own shots' descriptions, the dialogue words are hidden, a window
  re-asks single entries, importance is soft, and long texts are trimmed to whole sentences.
- **The numbers** (chapter 1, blind judges, v6 with simulated trimming against v5, 91 pairs): v6 preferred 64 to 23, 4
  ties. Entries that describe the wrong shot: 53% to 2%. Over the length cap: 58% to 18%. The 2% and 18% come from 7
  scenes, because s001 failed in that run.
- **What failed, and what it taught:**
  - **Each fix exposed the next failure.** s003 failed four different ways in a row (missing entry, no importance, a
    duplicate id, not JSON).
  - **The first retry fix missed the windows.** Windows repair on a separate path from single-call scenes.
  - **Trimming created a new hard failure:** a short trimmed full could end up shorter than its brief (s007).
  - **"Lead with the action" in the prompt did nothing measurable:** 15 to 9 with 37 ties, p = 0.31. Not adopted.
  - **Hiding the dialogue did not change quality** (26 to 25, 40 ties). It only stopped the copied script lines.
  - **The word-overlap check rewards copying**, so it finds wrong shots but cannot rank quality.
  - **Windows memory pressure killed long background runs,** so no chapter run has yet covered all the fixes.
- **The limit now:** only about 5 to 8 of 61 texts state the key action. A preference between two texts cannot show
  that, so the next measure is how many hand-checked events reach the final text.

## 2026-12-15: where the key events get lost, and Sonnet as the pass 2 writer

- **What was measured:** how many of 150 hand-checked events in s001, s006 and s007 reach the final texts, and how many of
  48 entries open with a key action. Blind judges, one judge per comparison.
- **Pass 2 is the bottleneck.** The shot descriptions state 84% of the events. v6 keeps 21% in its brief texts and 13% in
  its full texts. 14 of the 150 events are in shots that have no entry, so about 91% is the most pass 2 could reach.
- **v6 failed its merge rule as written.** The rule needed v6 at least level with v5 on both measures, and v5's full texts
  scored 23%. They were about twice as long. Trimmed to the same caps, v5 scores 14% and v6 15% (a second judge).
- **Sonnet in place of the 8B** (same input, prompt, schema, checks and trimming; one call per scene, no windows):

  | Second judge | v6 brief | Sonnet brief | v6 full | Sonnet full |
  |---|---|---|---|---|
  | Events stated | 22% | 32% | 15% | 56% |
  | Opens with a key action | 42% | 67% | 23% | 67% |
  | False claims | 3 | 1 | 1 | 1 |

  Three of three scenes were written on the first try, with no text over its cap. s001 took 74 seconds, against 6m48s on
  the local GPU. The three scenes used about 377,000 tokens, cache reads included.
- **What it taught:**
  - A preference judge hid the problem: it preferred v6 by 64 to 23 while most events were missing.
  - Compare texts at equal length. A longer text states more events only because it is longer.
  - The "lead with the action" change did nothing for the 8B. Sonnet led with the action under the unchanged prompt.
- **Limits:** one run, three scenes, one judge per table. The test changed the model and removed the windows together, so
  it does not show how much each one gave.

## 2026-12-15 (later): the Sonnet pass 2 writer, built (ADR 0106)

- **What was built:** `fleet-pass2 run` writes with Sonnet through Claude Code, one call per scene. `--writer local` keeps
  the 8B, and `--out` writes a run to another folder.
- **The numbers:** chapter 1, 8 of 8 scenes, 91 entries, 2m09s, about 562,000 tokens. Three texts of 174 over the cap. No
  entry of 83 describes the wrong shot. Blind pairs on the five scenes with no event key: 34 to 0, 1 tie.
- **What failed, and what it taught:**
  - **"The dialogue is hidden" was only true of one field.** Pass 1's notes repeated game lines, so the test sent two of
    them out. Check everything that crosses the boundary, not the field the rule was written for.
  - **The first filter missed short pieces.** A subtitle split over two items slipped under the 6-word test: 11 of 32
    on-screen texts. An independent reviewer found it by running the filter on the real data.
  - **The filter had a test, but its use did not.** Deleting the call left every test green. Test the path, not only the
    function.

## 2026-12-15 (evening): the pass 2 page, redesigned on real scenes (ADR 0107)

- **What was built:** the video and a strip of shots beside the text, a list that filters to what is left, and Save at any
  time through a draft.
- **The numbers:** of chapter 1's 91 texts, 79 need an importance and 20 a verdict; the old page asked for 91 verdicts. A
  text with 16 shots made the old page 4,108 px tall.
- **What failed, and what it taught:**
  - **The demo hid the problems.** Its one scene has 3 texts with one shot each, so every check passed on a page that did not
    work for 30. Test data needs one case at the real size.
  - **The fixture leaked between runs.** The check passed once and failed on the second run, because the long scene stayed in
    the demo folder and changed the sample. Run a check twice before trusting it.
  - **A row style leaked from another page** through a shared class name; only the design check saw it.
  - **A draft can leak through its neighbour.** The draft's text was hidden from the export, but its Correct verdict was not,
    so the old, Wrong text would have been exported. An independent reviewer found it by calling the export; the test named
    "never reaches the export" never did.
  - **Patching each path did not end the leak.** Holding the verdict in the draft fixed one path; a second reviewer found two
    more. Recording which wording a verdict judged, and checking it where it is read, closed all three.
  - **Three review rounds, and each found a new order of steps that leaked.** The third reviewer generated random orders of
    saves and undos. That test is now in the suite: 40 seeds of 14 steps, checked against one sentence ("the export never
    holds a wording last called Wrong").

## 2026-12-15 (later): the HashiCorp attack, checked against this repo (ADR 0108)

- **What happened:** HashiCorp's build systems were attacked on 2026-12-05. Nothing we run was affected: our versions are
  older, our state is in our own bucket, and CI's Terraform job has no cloud credentials.
- **What the check found anyway:** CI downloaded the latest Terraform on every run, and one module without a lock file took
  a newer AWS provider than the stacks use.
- **What it taught:** `a && b` in a loop hides a failed `a`: `bash -e` ignores a failure left of `&&`. A failed
  `terraform init` had been passing CI in every folder but the last.

## 2026-12-15 (night): getting chapter 2 ready to segment (ADR 0109)

- **What the check found before any run:** chapter 2 could not have started. The script table stopped at chapter 1, one of
  its 8 scenes was of a kind the segmenter refused, and the timing it needs is measured from scenes it had not placed yet.
- **What was built:** a new chapter borrows the nearest chapter's timing and says so; script-only scenes are placed by voice.
- **What it taught:** a tool tried on one chapter has only met that chapter's data. Loading the next chapter's table took
  seconds and found two stops that a recorded run would have hit on camera.
- **Mutation checks earned their time:** the first tests passed with three of the new rules broken (a chapter's own failed
  timing, the tie between two chapters, a scene folder taken for a chapter). Each now has a test.

## 2026-12-15 (night): running a chapter from the site (ADR 0110)

- **What was built:** an API that takes a chapter from a video to its export in nine steps, with Stop, Retry, and progress.
- **Where the progress comes from:** files where each item leaves one, the broker for pass 1, and one printed line per item
  for work that leaves nothing until the end, such as listening to the audio.
- **What real data found that 45 passing tests did not:** chapter 1 showed "Describe shots, 210 of 231" and would have been
  stuck there. The other 21 shots are leftover scenes that pass 2 never reads.
- **The gates were not in the order first assumed:** the cast draft needs the chapter's names confirmed before it, so that
  step is the person, then the machine, then the person again.
- **Idempotent is not the same as retried:** queuing a batch again keeps its job ids, so a dead job stays dead. Retry has to
  put it back in the queue.
- **The numbers:** one status read took 458 ms the first time and about 110 ms after that, for 11 scenes and 231 shots.
- **What an independent review found:** seven real problems behind a green test run. A moved border did not reopen pass 1,
  though the ADR said it would; a skipped scene left its step stuck with no reason; one cancelled job kept every scene's
  results from coming home; and six rules could be broken without a test failing. Each has a fix and a test now.
- **Exit code 0 is not "all done":** two of the commands skip a scene and still exit 0. A runner has to read what they say
  they left out.
- **What 47 passing browser checks did not see:** the done tick was a black blob, invisible in the dark theme. Only the
  screenshots showed it. A check that reads text and counts elements says nothing about how a page looks.
- **A simulation only tests what its author imagined:** the browser check never sent "Cutting shots" or "Fetching results".
  With the real runner, pass 1 would have fallen from 231 of 231 to 0 and dropped every picture as reading ended. A
  reviewer comparing the page with the real answers found that, and three more like it.
- **Finding a chapter's end by voice:** chapter 2's last scene has no match in 3 h 40 min of transcript. Six single lines
  matched, hours apart, which is what chance looks like; a real scene gave 4 to 28 lines within minutes.
- **The first real step through the page:** a 25-minute mp4 to eight placed scenes in 2 min 36 s on the CPU (2 min of it
  listening). Two came out with high confidence and six low; the last is the missing scene, stretched over nine minutes.
- **The first chapter through to export, one 20-second scene with one shot:** describe 18 s, cast draft 7 s, pass 2 10 s,
  export 1 s. Pass 1 took 24 s with the worker's own code and the local model, but **not through the broker**: the
  worker's vault needs a password, so the queue, the upload and the fetch are still unrehearsed. The borders, names, cast
  and review were stand-in answers.
- **A dead end only a small scene shows:** one shot gives only an opening description, whose importance is fixed. The
  page rightly had no importance to set, and the export refused the scene because none was confirmed. Every chapter 1
  scene had other texts, so nothing had hit it. Two places each held half of one rule; now both ask the same function.
- **A choice stored as a place in a list:** the video picker kept the row number. A video added meanwhile moved the rows,
  and the page would have recorded another file for good. It keeps the name now. A second review found it, in the round
  that fixed the first review's findings: a fix round needs its own review.
- **Pass 1 through the broker, with a Colab T4:** one shot took 276 s from Start to result, most of it probably the first
  model load. The rehearsal also found that fleet-review had no `FLEET_BROKER_URL`, so pass 1 could not have started.
- **A decision accepted and then forgotten:** chapter 2 introduced Gallica again in full. ADR 0075 had settled it eleven
  days earlier, "built when a second chapter's bible runs", but nothing pointed back to it when that day came.
- **What the review of that fix found:** 13 tests passed, yet a confirmed label could be replaced, a merged character split
  in two again, and pass 2 could stay Done after an earlier cast was drafted again. The tests had one speaker, one earlier
  chapter and no merges, so none of it could fail. A second review found six more and a third two
  more. Among them: one located scene dropped the shots of every other scene, the limit of 12 shots could drop the located
  ones, and a merge was forgotten after a chapter where only one of its names speaks. "Who is the same person" was the
  hard part: it was right only once it was worked out for all names together, not one name at a time.

## 2026-12-16: Claude usage rings on the Pipeline page (ADR 0111)
- **Built:** describe and pass 2 show a tokens ring (their share of the chapter's Claude tokens) and, while running, the
  5-hour and weekly rings. Counts come from files (describe's saved `usage`, every Claude row of `pass2-runs.jsonl`);
  limits come from `rate_limit_event` lines in the stream, printed by the worker as `::limits` and kept in memory.
- **Learned:** a field Claude Code does not document (`unifiedWindows`) can still be used if it is treated as untrusted
  and its loss costs only a ring. Counting every pass 2 run, not the latest, answers "what was spent". Pass 2 had to
  switch from `json` to `stream-json` to get events at all; one real call on an invented scene showed its result event
  carries the same fields. Splitting that stream with `splitlines()` would have broken on U+2028 inside an answer.
- **Numbers:** measured so far, only pass 2 on chapter 1: about 562,000 tokens (ADR 0106). Describe's total and the
  real share are for the first real run to show; the mockup's 3.3M and 96% were invented. No cost, no extra Claude call.

## 2026-12-16: a flag nobody could clear
- **Found by the maintainer:** chapter 1's s003 was reviewed, yet the queue still said "Pass 2 flagged this scene". The
  flags were read from pass 2's file, which a review never changes, so no action on the page could remove them.
- **Also found:** the page never showed a timing flag beside a quiet moment, so the queue named a problem without a place.
- **Fixed:** the review answers the flags, and one rule (brief longer than `fits_chars`) now drives the queue and a live note
  on the page. It gives the same answer as all 26 timing flags pass 2 wrote in chapter 1.
- **Learned:** a to-do item needs a way to be done. Derive it from state the user's action changes, not from the input file.

## 2026-12-16: the main characters had no name in the movies (ADR 0112)
- **Found by the maintainer:** texts said "orange-haired fairy" and "blue-haired youth". The names were allowed; the cast
  just did not say the two were there. ADR 0097 had recorded that movies get no suggestions, and the cost only showed here.
- **Built:** one Claude call per movie matches the cast's looks with the shot descriptions; the reviewer answers.
- **Numbers:** four movies, 25 s, about 84,000 tokens. Right on both main characters, and it found Gallica in the satchel
  in s001, which nobody had marked. Wrong once while "sure", on two men with grey hair and cat ears.
- **What did not help:** telling the prompt that different clothes mean unsure. In words, a plum robe and a dark purple cape
  are too alike. Text matching needs the reviewer behind it.

## 2026-12-16: chapter 1 exported, and the mod could not have played any of it (ADR 0113)
- **Found by the maintainer asking** whether the output had been agreed with the mod. Both repos documented `scene-card-v2`,
  but reading an exported file with the mod's own parser showed 8 of 8 scenes under the wrong name and 64 movie
  descriptions of a type it skips.
- **Built:** the export also writes a folder in the mod's layout. It refuses two scenes of one event.
- **Movie times checked:** the game's files hold each subtitle's time. All four movies start within about 0.2 s of our cuts.
- **What that check found:** one scene covered 8 s of a 78 s movie; the rest had been kept as a leftover. Joined, its 18 clips
  were byte-identical to clips already analysed, so no GPU time. Our audio match had placed 6 of its 9 lines, two starts
  about 9 s early.
- **What the review found:** the first version only added files, so a renamed scene's old card would still reach the mod.
- **Learned:** a shared format name is not a contract. Test one real file through the consumer before scaling to a chapter.

## 2026-12-16: a save that Windows sometimes refuses
- **Found by** one failed test in a full check. It failed 8 times in 60 runs of a branch and 0 in 60 of main, which looked like
  the branch's fault. Swapping code and environments showed main's code failing too, 2 times in 30.
- **Cause:** we write a temporary file and swap it in. Windows refuses the swap while another program has the file open.
  Which program was not confirmed (a virus scanner or the indexer, most likely).
- **Built:** one `files.replace` for the review app, with five tries over 1 s. The same test then passed 60 times in 60. The
  worker and the broker already did this in two places; a test now keeps a bare `os.replace` out of the app.
- **Learned:** a flaky test can be a real fault. The same refusal could have hit a reviewer's save.

## 2026-12-18: movie cues that are whole sentences and fit their gap (ADR 0114)
- **Found by the maintainer listening in game:** cues were too terse to follow. Of 69 exported cues, 27 were fragments,
  and 25 of those sat in gaps under 2.5 s.
- **Built:** a cue whose gap fits fewer than 25 characters gives its shots to the nearest cue with room. Prompt v7 asks for
  one full sentence per cue. A fragment, or a brief longer than its gap allows (`fits`), is asked for once more and
  then flagged, never failed.
- **Numbers (Sonnet, three movie scenes, v6 → v7 run 1 → run 2 → run 3):** cues 53 → 38 → 38 → 38; fragments 16 → 3 →
  0 → 0; cues over their gap 4 → 4 → 4 → 0. Worst slack in run 3 is 0.0 s, so every cue ends before the next line.
  Run 3 took 117 s for the three scenes; the extra asks cost two scenes one call each.
- **What did not work:** a prompt fix alone. Run 2 told the writer that fitting comes first and cut the worst overrun
  from 3.6 s to 1.2 s, but s006's four cues were still 8-18 characters over. Telling it the exact count after it
  answered worked where asking up front did not.
- **What the review found:** the new code missed one of six places that sort problems into "fail" and "flag". A scene
  whose first answer was broken JSON would then have failed on an id the writer could have been asked for. The same gap
  existed for fragments before this change.
- **Learned:** a model counts characters badly before writing and well when shown its own count. Check in code, then
  repair with the number.

## 2026-12-18: pass 2 v8, cues at their shot (ADR 0115, Accepted)
- **Built:** a movie cue now sits at the start of the shot it describes (or at the end of the spoken line playing
  then), carries `shot_at` and `silence_after`, and has no gap limit; the v7 merge is off; the card and an event's
  orientation are the setup only, checked in code at two sentences.
- **Learned:** once the mod pauses the movie, a limit that existed for the dialogue gap (and the repair built on it) has
  no reason left; removing it was a larger change than adding it, because six places read the old fields.
- **The re-run (chapter 1, all 8 scenes, Sonnet through Claude Code, 2026-12-18):** 69 movie cues, against 38 for v7
  after its merge; 0 merges, 0 fragments, 0 cues over speech, every cue one sentence. Four briefs were 3-10 characters
  over the 100-character cap (a soft flag). Per scene (cues waiting past their shot's start, with the longest wait):

  | Scene | Kind | Cues | Card sentences | Waiting past shot start | Flags | Wall time |
  |---|---|---|---|---|---|---|
  | s001 | movie | 28 | 2 | 9 of 28 (5.8 s) | join-low | 36 s |
  | s002 | event | 0 | 2 | - | choice-unknown | 17 s |
  | s003 | movie | 16 | 2 | 13 of 16 (16.6 s) | join-low, over-cap | 18 s |
  | s004 | event | 0 | 2 | - | choice-unknown | 5 s |
  | s005 | event | 1 | 2 | - | choice-unknown, over-cap | 7 s |
  | s006 | movie | 6 | 1 | 2 of 6 (4.0 s) | none | 25 s |
  | s007 | movie | 19 | 2 | 3 of 19 (5.8 s) | join-low, over-cap | 42 s |
  | s008 | event | 0 | 2 | - | choice-unknown | 9 s |

- **What went wrong first:** the first attempt was killed by the operating system running low on memory before it wrote
  anything. Other programs held about 25 GB. After they were closed the re-run finished.
- **The maintainer's verdict (2026-12-18):** very happy with chapter 1's output descriptions; they are generally good
  and accurate.
- **Still open:** s003 has 13 of 16 cues waiting past their shot, up to 16.6 s. ADR 0115 says `at` lags
  `shot_at` wherever speech covers the shot's start; we did not check each wait against that. Whether the by-ear test
  finds the 69 pauses tiring is the revisit condition in the ADR.
- **Found by ear afterwards:** s006 called the protagonist by his looks. His on-screen answer for s006 covered 6 shots;
  a later suggestion run added 4, so the answer no longer counted (ADR 0112 by design) and pass 2 was never told he was
  there. A check of all 20 on-screen suggestions found 7 without a valid answer (s002, s004, s006, s007, s008). An
  earlier check had counted only 1, because it treated a person who speaks in a scene as answered there; a speaking
  line and a silent on-screen answer are separate records. After the answers and Confirm, the s006 re-run named him
  everywhere he appears. Nothing warned before pass 2 ran on a scene with open suggestions.

## 2026-12-19: how many agents fit on the desktop (ADR 0120, Proposed)

Built: per-process memory in Alloy and a "Fleet PC capacity" dashboard; `scripts/measure-step.ps1`, a 2 s sampler of
one step's process tree and the whole PC; `review/tools/measure-chart.mjs`, which draws its CSVs. The idea is AWS
target tracking: a metric, a target (free memory above a reserve), and scale-out (the laptop worker).

- **Claude itself is cheap:** 15 claude processes held 1.9 GB of working set; one laptop agent job peaked at 250 MB
  for its whole tree, and at 1,081 MB while it ran a 6-process `dotnet` build.
- **The full gpu-fleet check (`scripts/check.sh`):** 26 min 28 s on the desktop, CPU 15% on average and 91% at the
  peak. Free memory fell from 9.3 GB to 6.8 GB at the lowest, so the check costs about **2.4 GB** (2,495 MB). Docker's Postgres VM
  was 2.1 GB of it, outside the step's own process tree.
- **The C# build of the Metaphor mod could not be measured here:** MSBuild started 16 nodes (one per logical CPU, about
  130 MB each) plus a 631 MB compiler server, free memory ran critically low, and Claude Code killed the run. The 16
  nodes stayed resident after the kill (`nodeReuse`) until stopped by id; free memory went from 5.6 GB back to 7.6 GB.
- **Why "3 agents" felt like the limit:** about 9 GB free and a 4 GB reserve leave about 5 GB; two full checks fit, a
  third does not, and one uncapped build is enough on its own. The heavy steps collide, not the agents.
- **What went wrong first:**
  - The sampler summed committed memory (private bytes) against physical free memory: the chart showed 29.8 GB of
    programs plus 7.1 GB free on a 31.2 GB PC. It now uses the private working set, the same number Alloy sends.
  - Under Git Bash, MSYS breaks Windows' parent links, so the step's own tree read near zero for 17 minutes while
    tests ran. The drop in the PC's free memory is the reliable cost, and it is what the phase-2 gate will read.
  - Two `test_backup_tf_state` cases for Windows PowerShell 5.1 failed (a BOM) only when the check was started from
    pwsh 7; run from Git Bash they pass 32 of 32. The test should not depend on its parent shell.
- **The C# build capped at 4 nodes** (`-m:4 -nodeReuse:false`, no shared compiler): all tests passed in 63 s, and free memory
  fell by 2,357 MB (2.3 GB); its own processes peaked at 1.8 GB, with none left running afterwards. It was probably an
  incremental build, because the killed run had compiled part of it.
- **Clean C# builds (all 13,388 tests passed each time):** laptop default nodes 3.8 GB in 1 min 40 s; laptop 4 nodes
  with the shared compiler off 3.2 GB in 4 min 11 s; desktop 4 nodes with the shared compiler on 3.0 GB in 2 min 09 s.
  Lesson: the first capped run changed two settings at once, so its 2.5x slowdown could not be pinned on either; the
  third run changed one, and the shared compiler turned out to cost time, not memory. The incremental 2.3 GB above had
  undercounted the real cost.
- **Failure:** `pwsh -File measure-step.ps1 ... -- <command>` fails with "parameter name '' is ambiguous": under `-File`
  PowerShell hands `--` to the script as a parameter. Run it from a pwsh prompt or with `-Command`.
- **Done:** the gate (ADR 0122) merged as #246; the guard hook blocked a real unwrapped `dotnet build` on the desktop.
- **Failure:** the first gated-cost measurement of the mod's own `check.sh full` on the laptop stopped after 13 s
  (`npm: command not found`). The laptop was onboarded, but Windows had no Node: the mod's onboarding calls Node optional
  ("only the docs tools need it"), while `check.sh full`, which every agent hand-back needs, has installed the docs
  tools on each local run since 2026-11-19. Three lessons: our preflight list was written one failure at a time instead
  of read from the mod's own tool list; two files declared what a contributor needs and drifted; and after onboarding we
  checked the preflight, not the real job command. Proposed to the mod: Node required, an `onboard.ps1 -Check` mode the
  preflight runs, and a test that keeps onboarding in step with `check.sh full`.
- **Failure:** CI failed the gate PR on ruff EXE001 (a shebang without the executable bit): Windows has no x bit, so it
  passed locally. Guard: the `check-shebang-scripts-are-executable` pre-commit hook for Python files reads the git mode.

## 2026-12-20: the first agent job that went all the way (ADR 0123)

Built: the preflight also runs at worker start (ADR 0123, #249); the mod's own full check is a gated step of its own
(5.0 GB, #248); `fleet-agent list` shows recent agent jobs from the desktop without asking the laptop (#250). The
Metaphor mod made Node required and added `onboard.ps1 -Check` (its #2316, PR #2318), which the laptop's preflight now
runs.

- **Job 2 failed, correctly.** The brief asked the agent to stop if the module had nothing to dispose; it found
  nothing and stopped after about a minute, with no commits. ADR 0119 labelled it `failed: not_delivered`, not a false
  `done`, and the structured fields (unchanged head commit, no denied calls, the worker's one-line check note) told
  "stopped by design" apart from "crashed" without reading the agent's prose. The issue was closed as not planned.
- **Job 3 went all the way:** a fix, the mod's full check on the laptop, and a pull request with auto-merge on, in
  19 min 16 s of agent time; the check itself ran about 13 min. Free memory fell from 20.2 GB to 17.3 GB at the lowest
  (about 2.9 GB, during the check's WSL stage), below the 4.1 GB measured before the mod capped its own build at 4
  nodes. One sample, and a smoke test overlapped part of it, so the gate keeps 5.0 GB until a clean re-measure.
- **Failure caught before it shipped:** to make the new tools check safe on jobs based on older commits (whose
  `onboard.ps1` has no `-Check`), the preflight step searches the script for the switch first. My pattern
  `\[switch\]\$Check` missed the space in `[switch] $Check`, so the step would have skipped on every job: a check that
  never runs looks exactly like one that passes. The smoke run on a current commit caught it; the pattern is now
  `\[switch\]\s*\$Check`. Lesson: smoke-test a guard on the case where it must fire, not only where it must skip.
- **Failure, three times:** builders edited files through `sed -i` or inline Python despite the rule and the briefs.
  Repeating the rule did not stop it, so a user-level hook now refuses in-place `sed`/`perl` edits and inline Python
  that writes files, with 30 allow and deny cases (text that only mentions `sed -i`, such as a commit message, passes).
- **Leftover process:** the job's build left a C# compiler server (`VBCSCompiler`) running; `-nodeReuse:false` stops
  MSBuild's nodes, not that server. Next: a per-profile clean-up step after each job (ADR 0124).

## 2026-12-20: sessions queue their own jobs, and the laptop runs two at once (ADRs 0128-0131)

Built: a local relay that submits agent jobs for Claude sessions (ADR 0128, #262); jobs that stop to ask a question
and report progress every 5 min (ADR 0129, #264); admission by predicted memory plus `after` dependencies between jobs
(ADR 0130, #265, broker revision 00043); and laptop jobs that read the local game install at a pinned build (ADR 0131,
#267). Job 6 was the first job a session queued by itself; it merged as mod PR #2371.

- **Numbers:** the laptop has 32.4 GB, 19.7 GB free at idle. After the 4 GB reserve and 5.25 GB per job (the mod's
  full check plus the agent's own processes), two jobs fit and a third waits; the worker admitted its first job at
  18.5 GB free. The game is about 86 GB; the build is held by Steam's "only update when I launch" setting and checked
  by build id at every job, which is cheaper than hashing the 340 MB exe.
- **Failure: a test that passed on Windows and failed on Linux CI.** A fake pre-commit hook that should reject a
  commit was written without the executable bit; git on Linux silently skips such a hook, so the commit went through.
  Fixed with `chmod 0o755`, and builder briefs now say so. Lesson: a hook that is not executable is a hook that does
  not exist, and nothing says so.
- **Failure, twice: a bad merge fused two rows of the ADR index into one line.** One reached main. A check now fails
  on conflict markers and on any index line holding more than one ADR link.
- **Failure: a worker restart dropped a running job.** The first Ctrl+C waits for running jobs, silently, for up to
  20 minutes; that looks hung, so a second Ctrl+C followed and abandoned the job. The broker re-offered it when its
  lease expired, under the same id, so no duplicate. The first Ctrl+C now names the jobs it waits for and warns that a
  second one abandons them (#268). Lesson: a safe slow path has to say that it is slow.
- **Failure caught in review of my own follow-up list: a guard that failed open.** Before pushing work for a decision,
  the worker asks gh whether the job has a PR. `gh pr view` answers "nothing" both for "no PR" and for a gh error, so
  an outage read as "no PR", and the work-in-progress commit could land on a branch whose PR has auto-merge on. An
  empty answer is now confirmed by a query that tells the two apart; when gh cannot say, the question still goes out
  and nothing is pushed. Lesson: a lookup that returns "nothing" on error makes every guard built on it fail open.

## 2026-12-21: a bar before a whole-chapter run, and the first score (ADRs 0134-0136)

Built: a versioned reference set of maintainer-approved scenes, a Sonnet judge that scores drafts against it, the
maintainer's spot checks of the judge, and a gate that refuses a whole-chapter pass 2 run until a scored run passes
(ADR 0134, #276); a guard for pass 1 list loops (ADR 0135, #277); the scene editor for in-engine scenes (ADR 0136,
#278). Built task by task with a review after each and a final whole-branch review on the most capable model.

- **Numbers, first score (reference v1: three chapter 1 movies, one Sonnet judge call per scene):** coverage 0.93,
  0.94 and 0.95 against the bar of 0.90; no false claims; no gap or fragment problems; timely 5 of 5 on all three;
  concise 4, 3 and 4 against the bar of 4. Not passed: one scene fails on concision alone. The three drafts took
  53 s, 28 s and 23 s of Sonnet time on the subscription.
- **Numbers, review:** the final whole-branch review found 4 important and 6 minor problems that four per-task reviews
  had passed, each sitting between tasks (the gate trusted run files that trusted the reference). One fix wave, 26 new
  or changed tests that failed first, 11 of 12 mutants caught (the survivor is an equivalent guard).
- **Failure: a gate that could never open.** The documented workflow approves a scene (making it hand-made), then
  drafts it into a trial folder. An older rule (ADR 0100) skips hand-made scenes in every run, so no draft was ever
  written and the gate stayed shut. It failed safe, which is why no test noticed. Found by the final re-review tracing
  the runbook end to end. A named-scene trial run may now draft a hand-made scene into its trial folder.
- **Failure: a design step the app could not do.** ADR 0134 asked the maintainer to approve three in-engine scenes with
  the scene editor's Use, but the editor was movie-only (ADR 0100). The tests made hand-made files directly, so they
  never went through the editor. Guard: a test that every scene kind the reference set holds can be approved through
  Use. Lesson, twice in one night: walk the documented steps once as the user, against the real app, before calling a
  feature done; fixtures skip exactly the boundaries where two decisions meet.
- **Failure: pass 1 list loops, caught by eye.** The local vision model (greedy decoding) sometimes repeated one item
  until the schema cap of 20; 8 chapter 1 shots had one entry 12 to 20 times, shown in the scene editor and fed to
  pass 2. The schema cap turned an endless loop into a "valid" answer. Pass 1 now retries a looping shot once with a
  repeat penalty, and old results drop repeats when read. Not for on-screen text, where a sign can really repeat.
  Lesson: a schema guarantees shape, not sense.
- **Failure of mine: proposing work that was already done.** Asked what would move the descriptions forward, I offered
  an answer key and an alignment step from stale memory notes; both existed. Caught before acting. Memory now says to
  check the repository and issues before proposing pipeline work.
- **Failure: a prompt change made to fix noise.** One scene scored 3 of 5 on concision, so a new writer prompt (v9) asked
  for shorter movie cues. That scene's median cue went from 8.5 words to 10 (the approved text has 5.5), and it scored 3
  again. Then the old draft, the same file, was judged a second time and got 4. The score had moved by a point with
  nothing changed. v9 was dropped unmerged, and the bar moved to 3 (ADR 0143). Two guesses at the cause were tested with
  counts before building on them, and both were wrong: the pace of the cues (correlation near 0) and long character
  labels (that scene has none). Lesson: judge the same draft twice before treating one score as a finding.
- **Numbers, all six scenes (reference v2, prompt v8):** coverage 0.93, 1.0, 1.0, 1.0, 0.875 and 0.98; concise 4, 3, 4, 4,
  4 and 4; timely 4 or 5. Five of six pass the new bar. s002 fails on one claim judged false, the same entry in both
  prompt versions. Six judge calls took about a minute.
- **Failure of mine: reading a reason into a yes/no answer.** The maintainer answered "no" to that false claim, and I
  reported it as "the claim is accurate". They meant "true, but irrelevant". The answer also changed nothing: the gate
  kept the judge's verdict. A no now names the right verdict, and that verdict decides (ADR 0144). Lesson: when a
  person's answer has more than two possible reasons, record the reason, not a yes or no.

## 2026-12-22: cues that speak before the picture (ADR 0145)

- **What was heard:** the maintainer played chapter 1 scene 1 in the game and judged 4 of the first 6 cues early. A cue
  sat at the start of its first shot (ADR 0115), and what it named often appeared later in that shot or the next one.
- **What was built:** `fleet-pass2 timing`. Sonnet says in which frame each thing first shows, code turns that into a
  time, a second look confirms a change, and a cue that cannot wait is reworded and looked at again.
- **Numbers, trial on all 69 chapter 1 movie cues:** 21 fine; 22 could simply move; 22 whose later time falls past their
  shots, next to the following cue or more than 5 s away; 4 naming something never found. Of 22 moves looked at twice,
  one pair differed by 3 s and one second look found nothing, so one look is not enough.
- **Failure: the whole cast's looks were sent with a cue.** People were matched on any word of their label, and a word
  such as "with" matched everyone. Looks now go only for a person the text names, by script name or the whole label, and
  with the name, without which the model cannot tell which look is whose.
- **One answer the maintainer first disputed was right.** For one cue the maintainer said it was early; on the frames,
  where three looks gave the same answer, the character is visible from the cut, and the maintainer confirmed it. A
  by-ear verdict and a frame verdict can differ: check the frames before changing a cue.
- **The built step on real footage** (a copy of two scenes as they were before any fix): scene 6, 6 cues in 2 min 37 s:
  2 kept, 2 moved, 2 reworded. Scene 1, 28 cues: 7 kept, 11 moved, 7 reworded, 3 flagged `cue-early`. Of the 4 cues the
  maintainer had heard as early in scene 1, it moved one, reworded one, flagged one, and kept the one the maintainer
  later confirmed on the frames. A second run on scene 6 made no calls.
- **Not done yet:** the second listen in the game. Until then the new times are only the model's reading of frames.
- **What an independent review caught, with every test green:** a move also removed the notes about the cue's text; two
  looks that saw the same moment could disagree only because one time was pushed past speech; long shots got frames
  seconds apart under a 0.6 s limit; one timeout threw away a whole scene's calls; the pipeline could make a saved review
  stale; and the docs said no game line is sent, although frames can show subtitles. Lesson: tests written by the author
  of a step check what the author thought of; the review asked what a failure, a rerun and a long shot do.
- **What the second review caught in those fixes:** widening the limit for long shots also widened it for the coarse
  frames of the next shots, so looks 8 s apart counted as agreeing and could start a rewording. Now only the cue's own
  shots widen it. Lesson: review the fix round too; a fix is new code.

## 2026-12-22: a cue on a cut freezes the shot before (ADR 0145 margin, ADR 0146)

- **Failure heard in the game:** cues placed exactly on a camera cut still sounded early. The game's movie cuts 1-2
  frames (0.03 to 0.07 s) after our cut times and the mod stops 0.01 to 0.04 s after a cue's time, so the movie froze on
  the last frame of the shot before. A time that is right on the file is not right in the player.
- **Numbers:** 39 of 71 chapter 1 cues sat under 0.2 s after a cut.
- **Failure: a rewording silently dropped a thing that mattered to the story.** Nothing compared the new words with the
  old ones.
- **Trial of a judge on the frames:** given only the current shot's frames, it called things missing that had shown in the
  cue's earlier shots: 18 false or mixed failures of 71. Frames now come from all the cue's own shots. It also varied
  between runs on 1-2 cues, so a judged failure needs two calls. Flash cuts make shots of 0.03 to 0.3 s.
- **What was built:** the margin in `fleet-pass2 timing`, and `fleet-pass2 check`, which the export requires for a movie
  card, plus a note of what a new wording dropped.
- **What an independent review found in it** (11 points, each now with a test that failed first): an acceptance outlived
  a re-cut of the footage; going past a line could cross a flash shot and leave the next cut unchecked, so a second run
  moved the cue again; a jump out of a short shot moved a cue 8.2 s; a failed comparison call lost the texts it was to
  compare with. Lesson: a rule applied once, then another, is not both rules holding. A seeded test over 4000 generated
  cut and line layouts now asks for the same answer twice. A mutation that survived also showed a helper returning the
  last shot for a time before the first cut.
- **First real run of the check** (copies of the four chapter 1 movies, 72 cues with the margin and new wordings): 69
  passed and 3 failed. All 3 were real: two pauses came as the action was only starting, and one landed on a blink.
  Moves of 0.2 to 0.5 s fixed them, and then all 72 passed. An earlier trial judge had passed all three. A scene of 6
  cues took 31 s, and 0.4 s when nothing had changed.
- **First real run of the margin** (copies of two movies with their first wordings, 34 cues): 3 kept, 19 given a new
  time only, 9 reworded, 3 left flagged for the maintainer. One cue is under 0.2 s after its cut (0.15 s). A second run
  changed nothing.
- **Two lock tests failed in two full runs and passed alone.** The local run splits the script tests into two parallel
  lanes, and the installer tests in both lanes take the same lock for the whole Windows user. They now share one lane (in a local runner script that is not in the repo; `scripts/check.sh` has no lanes).
  Lesson: the same failure twice is a cause, not bad luck.
- **Failure: the check looked at the picture and not at the speech.** A cue added by hand stops the movie inside a spoken
  line; it was put in a pause on purpose, but nothing said so to the maintainer before the save, and the session that
  installs the cards found it. The check now warns about an essential cue inside a line: 1 of 72 in chapter 1's movies.
- **What a second review found:** the seeded test's layouts are on whole hundredths of a second, so it could not see two
  rounding faults (a time rounded back into the line before it, and one a float's hair from a cut that moved again on a
  second run). Lesson: a generated test only covers the grid it is generated on.
- **The timing step on the other two movies** (2026-12-23; `--report` on copies of ch1-s003 and s007 as they were before
  the hand corrections, 35 cues): 32 got exactly the time the maintainer later saved, and one was 0.05 s off. The other
  two were saved 0.75 s and 0.52 s later than the step put them: it asked to reword the first, and gave the second only
  its margin. The four movies have now all been through it at least once.
- **Failure: correcting a scene's file by hand left its old draft in the scene editor**, still called "in use". One edit,
  Save and Use there would bring the old wording and times back. Found by reading the code for a design note
  (`docs/superpowers/specs/2026-12-23-corrected-scenes-in-the-editor-design.md`), which proposes the guard. Lesson: a
  script that writes a file a page also writes must leave the page's copy right too.
- **What a third review found:** the second round guarded two of the four files the check reads back. In the other two, a
  damaged kept answer (an empty list) counted as a pass without asking the judge, and a damaged result crashed
  `--accept`. Two more rounding faults, each under a thousandth of a second or 2 in 55,216 generated cases, are fixed
  too. Lesson: fix a kind of fault everywhere it can occur, not only where it was reported; and what is read back must
  pass the same test as when it was first accepted.
- **What a fourth review found:** the fix for one of those rounding faults restarted the calculation from the moved time,
  so the 5 s limit counted from there: a cue could move 9.5 s. The limits now count from where the cue was. All five
  saved files go through one loader, so a new kind of damage is handled in one place. Lesson: a fix needs a review as
  much as the code it fixes.
- **Heard in the game** (2026-12-23): the maintainer accepted chapter 1's cards to ship and reported no cue early or late.
  In the scene measured, essential stops came 0.00 to 0.04 s after their times. Not answered: whether the one stop inside
  a spoken line cuts a word.

## 2026-12-24: two designs that guessed which version was newer, and the one that does not (ADR 0147)

- **The problem:** an old draft in the scene editor could be put over a corrected `pass2.json`.
- **Failed, round 1:** Use remembered what it last wrote and refused other bytes. 2102 tests passed. A review by reading
  found 6 ways around it: Stop using, corrections saved on the Pass 2 page, a file with no record, a file that did not
  parse, and more.
- **Failed, round 2:** one function ranked the file, the page's corrections and the set-aside files. 2152 tests passed,
  1,828 lines were added, and a review by reading found 7 more. Its random sequence test had passed because it worked
  out what should happen the same way the code did. A test that copies the logic agrees with its bugs.
- **Built:** stop ranking. Keep one small description of the scene as the draft saw it, and ask when today's differs.
- **Concept: optimistic locking.** Read a version, and write only if it is still the current one, else make the person
  look again. It is DynamoDB's conditional write and S3's `If-Match`, and in PostgreSQL
  `UPDATE ... WHERE version = $seen` with a check that one row changed. It never has to know who changed what, so a new
  route that changes a file is covered without a new rule.
- **Why it is simpler:** one comparison replaces the ranking rules, one function changes `pass2.json` for Use, Stop
  using, Put back and their Undos, and one Undo rule replaces three. The price is that it asks more often than needed.
- **The test that counts:** the random test now only remembers what it did from outside (a flag set on each change) and
  which bytes existed. With the comparison broken to look at the file alone, it fails on seed 3 after 12 steps.
- **Lesson:** when each review finds another route around a rule, the rule is about the wrong thing. State it about the
  data ("is it still what you saw?"), not about the routes.
- **Third review:** 9 findings, none in the comparison itself. They were around it: what the record belongs to (the
  draft too), a save landing between read and write, what an Undo brings back, the backup, and what the page says.

## 2026-12-25: a job that was right to open no PR (ADR 0148)

- **Failed:** a measuring job ran 4297.6 s on the laptop, returned a full report and read `failed: not_delivered`.
  ADR 0119 had listed this gap when the rule was written.
- **Built:** `--report-only` on submit. The submitter says what delivery means; the agent does not get to.
- **The trap:** "done with no PR" met a cleanup rule that keeps a `done` worktree without a PR for a person. Every
  report-only job would have left a worktree for ever. A new ending of a job needs a look at everything that reads the
  outcome.
- **Concept: three answers, not two.** "There is no PR" and "I could not ask" are different, and only the first may
  count as success (`pr_unknown` otherwise). It is the same rule as a health check: a timeout is not a pass.
- **Review catch:** "no PR" was asked about the running attempt's branch only, so a rerun could read `done` while the
  first attempt's PR was open. A retried job's side effects belong to the job, not to the attempt.

## 2026-12-25: a test that failed once in 2371

- **Failed:** one full check of ADR 0148 stopped on `PermissionError [WinError 5]` when the worker renamed its new job
  registry over the old one. The same test then passed 5 times alone, and the whole suite passed on a second run.
- **Not just the test:** the worker saves its real registry the same way. The error is not a job failure there, so a
  short hold could stop the whole worker once its running jobs finish (found in review; not seen on a real worker).
  What held the file that time was not found; a new test that keeps it open for 0.2 s failed without the fix.
- **Fixed:** the rename is tried 5 times over 1 s, as the review app already did. A hold that stays is still an error,
  and the old registry is untouched.
- **Concept: atomic is not the same as always allowed.** Writing a temporary file and renaming it protects the old
  file from a half-finished write. Linux allows the rename while another program reads the file; Windows usually
  refuses, so there it needs a retry.

## 2026-12-28: six clicks on "Looks right", six saves

- **Failed:** the maintainer clicked "Looks right" six times, 1 to 4 s apart, and each click saved the same borders
  again. Nothing on the page changed while it waited: the save's reply first built the whole queue, then the queue's
  page built it again (the front page took 4.3 s on a copy of the real data with the full game's script table, with a
  test suite running alongside).
- **Fixed:** both buttons turn off at the click, beside "Saving…" then "Saved, loading…" (the scene card's too). One
  request now computes the names model once (it was three times) and reads the script table once for all hand-made
  scenes (it was once per scene), and a save's reply no longer builds a queue the page did not follow.
- **Numbers** (in-process, invented data: 60,000 table rows, 40 scenes, 16 hand-made): the front page 3.25 s to 0.75 s,
  a borders save 2.52 s to 0.03 s. On the copy of the real data, both timed one after the other: 2.1 s to 0.6 s.
- **Found in review:** a border moved while the save was in flight was lost and shown as saved (an older bug), and the
  new disabled buttons had no way back when the next page never came. Nothing moves during a save now, and everything
  comes back after 15 s.
- **Concept: a click must be answered before the work is.** Acknowledge it in the page at once and refuse repeats
  there; speed only shortens the window. Sharing a result within one request needs no invalidation; keeping it between
  requests would, because other processes write the same files.

## 2026-12-28: chapter 2 begins, and three guards that said no

- **Chapter 2 (7 scenes, 49 clips):** local notes and Sonnet shot descriptions 49 of 49; Sonnet used 3,421,494 tokens.
  The cast draft took 47.5 s on the desktop: 9 speakers, 2 carried over from chapter 1, 1 rejected.
- **Failed: Pass 2 would not start** ("reference gate: no score run"). The gate looked only in the chapter's own folder,
  and a new chapter has no approved scenes to score against. ADR 0149 lets it use chapter 1's score while the writer's
  model and prompt are the same.
- **Failed: one speaker's card came back blank.** The model's label used "nobleman", and two later scenes have a speaker
  called exactly that, so the name guard refused it four times. At temperature 0 a retry gives the same answer; one
  changed word passed.
- **Failed: the names page crashed** after a wrongly placed scene was removed by hand from `borders.json` but not from
  `lines.json`, which still pointed at it.
- **Failed: a speaker was named at their first line,** which the maintainer called a spoiler. The name rule allows it
  from that line on. The name is now on hold for the chapter and the scene was written again (24,480 tokens). A rule
  that the first note describes and only later notes name is still to be built.
- **Failed: a card said the scene opened with minus 162.8 s of silence.** The first line had been matched to a moment
  almost 3 minutes before the scene, with a score of 0.5; its only silent cue was placed 160 s after that line. The time
  was corrected by hand to 1.9 s and the cue removed. A check that every line falls inside its scene is still to be
  built.
- **Concept: a gate should ask the question its evidence answers.** The score says whether this writer prompt is good
  enough. Tying it to the chapter asked something the first run of any chapter can never answer.

## 2026-12-30: the review app was running, and nothing could reach it

- **Failed: the app stopped answering in the middle of a review.** Its process was alive and its window showed only
  `ConnectionResetError` traces, but nothing was listening on its port. The traces had been called harmless that same
  day; they are, but they come from the same dropped connections.
- **Cause:** asyncio's default loop on Windows (proactor) treats an error while accepting one connection as an error of
  the listening socket, and closes it. A browser that drops a video request at the wrong moment is enough.
- **Fix:** `serve` runs uvicorn on the selector loop, which drops that one connection and keeps listening. What we give
  up is asyncio's own subprocesses, which the app does not use.
- **Numbers:** the test resets 10 connections while the server is busy. Before: refused within 1 s. After: 4 runs of 4
  passed, 5 rounds each. The first version of the test took 85 s to fail, because it kept knocking on a closed port.
- **Concept: alive is not the same as reachable.** A process check said the app was up. Only asking it for a page showed
  the truth, which is why health checks make a request.

## 2026-12-30: a scene can be marked "Don't describe" (ADR 0150)

- **Built:** one button on the scene page. The scene leaves the queue, export and Pass 2; Undo or Bring back restores
  it. Before, 14 scenes had been removed by script, each with a backup and a copy test.
- **Failed on the way: Bring back could not be clicked.** The list row's link stretches over the whole row and covered
  the button. The server tests passed; only the browser check, which clicks by position, saw it.
- **Concept: a soft delete is a fact every reader must honour.** The row itself took a few lines. The work was the
  readers: names and the story bible also had to learn that a scene can be there and not be described.
- **Failed in review: changing what one side writes left the other side behind.** The app moved a reveal out of a
  dropped scene only when `names.json` was next written, so until then the worker read a name as never shown. Fixed on
  the reading side: dropped scenes stay in the story order. Export also deleted a `card.json` it could not rebuild.
- **Concept: fix a derived view where it is read.** A rewrite would have changed a file other scenes are hashed from;
  reading it differently changes nothing already written.

## 2026-12-30: a border that loses a line says so (ADR 0151)

- **Built:** red notes while a border moves, "Save anyway", a shut Pass 2 step that names the scene, and weak lines
  outside the borders kept out of Pass 2's timing.
- **Failed on the way: the filter alone would have rewritten finished work.** Pass 2's cache key is a hash of what it
  sends. Leaving a line out changed it, so a reviewed scene would have been asked again and its review marked stale.
  The test that showed it came first; a current file is now recognised under either key.
- **Concept: a content-addressed cache makes every input rule a migration.** Change how the input is built and every
  old entry misses, unless the old key is still accepted.
- **Failed in review: the gate checked fewer scenes than the run wrote.** It looked at the scenes still to write, and
  the command wrote the whole chapter. The test used a hand-made file, which the worker skips anyway, so it passed. The
  run now names its scenes with `--scene`, and the test uses a machine-written one.
- **Concept: a check and the action it guards must be handed the same set.** Two lists worked out apart drift.

## 2026-12-30: transcription failed and said nothing

- **Failed: Whisper returned one segment of up to about 295 s holding about 6 words,** where people were talking. It was
  cached as a normal result, so the scenes in it were never found.
- **Numbers:** 35 stretches, about 75 minutes of the 22-hour video. Five of them had been redone by hand.
- **Fix:** a segment over 40 s with under 0.2 words a second is transcribed again in 28 s pieces (ADR 0152).
- **Concept: a successful call is not a good result.** Check what a model returned before caching it as the answer.

## 2026-12-30: missed scenes are found by their speech (ADR 0153)

- **Failed first: finding cutscenes by the hidden on-screen display.** The search learnt its "display" from the gaps.
  A control on the 27 confirmed scenes showed it had learnt the dialogue box: it read 21 of 27 cutscenes as gameplay. A
  second mark, with the box ruled out, showed in none of the 27, but it is 8 pixels at quarter size, and a second way of
  learning it picked up the box again.
- **What the control showed:** a detector learnt only from unlabelled time can learn something true about that time and
  wrong for the question. Run it on known answers before believing it.
- **Built instead:** each event's lines searched on their own over the whole transcript, and one click to move the
  scene there. By hand this had found three removed scenes: 16 of 22 lines over 94 s, 7 of 8 over 55 s, 9 of 9 over
  42 s. Single matches against the whole script had pointed at unrelated events, hence 3 lines.
- **Concept: keep a person's change beside a machine's output, not inside it.** The new line times live in their own
  file: a segmenter re-run cannot undo them, and no other scene's cache key changes.
- **Failed in review: a new overlay reached only some readers.** The queue applied the moves; the names writer loaded
  the scenes without the log, so it could hide a known name again or withhold the whole file. Now one loader serves
  every names caller.
- **Failed in review: Undo was exact from the toast and not from History.** A move is three rows and History reverted
  one. And an Undo of a revert copies a row, so the copy looked newer than a drop made after the original.
- **Failed in review: the guard compared one direction and one caller.** Export held back a card made at the old place;
  the pipeline step did not know why, and a card made at the new place went out after the move was reverted.
- **Concept: what a person does as one action must be undone as one, and a copied row keeps the age of its original.**
