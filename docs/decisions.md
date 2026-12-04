# Decisions

The design choices behind the fleet, by theme. Each entry gives the question, the alternatives, the choice and the
reason, with a link to the ADR that holds the detail. Numbers marked "napkin" are back-of-the-envelope estimates.
Prices, quotas and free-tier limits not stated in the linked ADR come from the
[phase research notes](research/phase-4.md) or the code's constants, checked on the date noted there; some vendor
rates are still marked UNVERIFIED in those notes.

To check a claim rather than read about it: [evidence.md](evidence.md) (claim, proof, date, how to re-check),
[runbook.md](runbook.md) (operations and their last drill) and [workstation.md](workstation.md) (what lives outside the repo).

## How decisions are made here

A decision starts as a numbered question (the Q-numbers below) put to the maintainer in a "grill round": a short
list, each with options, a recommendation and the cost of being wrong. Researched facts are tagged UNVERIFIED until
an official page or a measurement confirms them ([research notes](research/phase-4.md)). The answer is recorded as
an ADR in the same pull request as the code ([ADR 0001](adr/0001-record-decisions.md), index in
[docs/adr](adr/README.md)); a changed decision gets a new ADR that supersedes the old one. Security-relevant changes
get an independent review before they apply, and the dangerous paths are drilled for real (the kill switch has been
fired twice, see [ADR 0024](adr/0024-budget-kill-switch.md)). Behaviour changes need a test that fails without them,
checked by mutation testing.

## Security

- **Who holds cloud keys?** Workers, or nobody? Chosen: nobody. Workers pull jobs over HTTPS and get per-object
  presigned URLs; the broker reaches AWS by federation, never a stored key. A leaked worker token cannot touch cloud
  accounts. [0002](adr/0002-pull-based-broker.md), [0019](adr/0019-public-broker-on-cloud-run.md),
  [0025](adr/0025-presigned-urls-and-aws-federation.md)
- **How does Google Cloud get into AWS?** Stored AWS keys vs web identity federation. Chosen: the broker's Google ID
  token for `AssumeRoleWithWebIdentity`, trust pinned to its service account's unique ID and our own audience, 1 h
  sessions. A stolen token is useless after an hour and to anyone else (Q40, Q78). [0019](adr/0019-public-broker-on-cloud-run.md),
  [0025](adr/0025-presigned-urls-and-aws-federation.md)
- **Which footage may leave the maintainer's machines?** Chosen: every job states a data class; clearance belongs to
  the broker's configuration, capabilities come from the worker, and all three are checked in the one atomic claim.
  Volunteers get `open` only. [0015](adr/0015-data-class-clearance-capabilities.md)
- **One token or two?** Chosen: separate worker and admin tokens, 32+ characters, compared in constant time, strict
  request models, no public API docs; rotation accepts a `*_PREVIOUS` token. A worker token cannot add jobs.
  [0011](adr/0011-broker-auth-hardening.md)
- **Public broker with app tokens, or private behind Google IAM?** Chosen: public with app tokens, since notebooks
  and volunteers cannot easily mint Google ID tokens (Kaggle has no supported route); private deferred to phase 10
  (Q39, Q65). [0019](adr/0019-public-broker-on-cloud-run.md), [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md)
- **What stops a flood from spending money?** Chosen: three layers. An instance cap bounds compute; a kill switch
  removes public access at 100% of $20 gross spend (hours of lag); a 4xx-rate alert trips the same switch within
  minutes. The switch only removes access, the safe direction, and `terraform apply` restores it. It was fired for
  real: public 403 about 2 minutes after the billing notification. [0024](adr/0024-budget-kill-switch.md),
  [0028](adr/0028-phase4-security-review.md)
- **Could a replayed or forged alert undo a manual restore?** Chosen: a strict parser per message shape, only open
  incidents of the named policy, and a one-hour replay window. Undatable messages are ignored on purpose.
  [0028](adr/0028-phase4-security-review.md)
- **Can an over-broad identity in the AWS account read the data?** Chosen: an explicit bucket-policy Deny of
  `s3:*Object*` on `inputs/*` and `results/*` for everyone but the broker role and the admin principal; bucket
  management stays reachable so Terraform cannot lock itself out. Rejected: `NotPrincipal`, which misbehaves with role
  sessions (Q94). [0028](adr/0028-phase4-security-review.md)
- **Can a worker complete job A with job B's result?** Chosen: the broker recomputes the result key and answers 422 to a
  mismatch, so the worker stops instead of retrying a formula bug. [0023](adr/0023-broker-verifies-result-keys.md)
- **Can a read of the database take over leases?** Chosen: the store holds the SHA-256 of the lease token, and the
  token (128 random bits) is ownership. [0006](adr/0006-lease-lifecycle.md)
- **Are containers and CI tools trusted?** Chosen: read-only, capability-free containers; hooks pinned to commit SHAs;
  CI tools installed by hash; actions pinned to SHAs; 7-day Dependabot cooldown; `pip-audit` on every lockfile.
  [0009](adr/0009-ci-supply-chain.md), [0022](adr/0022-container-hardening-and-pinned-ci-tools.md),
  [0028](adr/0028-phase4-security-review.md)
- **One worker token for every machine, or one per machine?** Chosen: named tokens in a registry of SHA-256 hashes,
  each with its own clearance, compared in constant time; telemetry carries `token=<name>`. One device can be revoked
  without touching the others: drilled live, the revoked token got 401 16 s after the revision roll while the other
  kept working. Rejected: one broker per clearance (double the infrastructure), plaintext tokens, worker-declared
  clearance, and JWTs (still need a deny list; the signing key becomes the target) (Q102).
  [0029](adr/0029-named-worker-tokens.md)
- **What may a notebook install, and where does its token live?** Chosen: only pinned bytes. A wheel built and
  attested by CI from a tag only an admin can create, verified locally and pinned by SHA-256; dependencies from a
  hash-locked file that is itself hashed; Ollama from a pinned archive checked before extracting; all in a fresh
  virtualenv with no build scripts. The token sits in Colab Secrets and reaches only the worker process, never
  `os.environ` or the installers (Q98-Q101, Q103, Q104). [0030](adr/0030-colab-notebook-workers.md)
- **What may the Cloud Run job see, and how does the kill switch stop it?** Chosen:
  - **Data scope:** `open` jobs only, with its own `gpujob` token. Only the job's account can read that token's
    secret, and the account has no project roles.
  - **The kill switch:** reaches the job through the worker. Removing public access makes every worker request a
    403, and the worker treats it as fatal and exits, which ends the task. A test makes the 403 exit a contract,
    checked by mutation.

  Rejected: letting the kill switch cancel executions. It needs a new IAM permission and more code, to save at most
  one task timeout, about $1 on an L4 (Q107, Q110, Q113). [0033](adr/0033-cloud-run-job-backend.md)
- **How do secrets stay out of state and git?** Chosen: login-based AWS access (no access keys), a local vault, sops
  plus age for anything committed, and Terraform containers whose secret versions the maintainer adds by hand.
  [0017](adr/0017-terraform-aws-layout-and-state.md), [0027](adr/0027-telemetry-destination.md)
- **What may the autoscaler see?** Chosen: a `scaler` token role that reads `GET /queue` and nothing else, counting
  only what the token's own clearance could claim. Scaler tokens get 401 on worker routes, and worker tokens get 401
  on `/queue`. Rejected: giving KEDA a worker token (a leak would let a thief lease jobs and read their inputs) and a
  `?clearance=` parameter (a scaler could probe other data classes) (Q116, Q119).
  [0034](adr/0034-kubernetes-workers-scaled-by-keda.md)
- **How is the GKE control plane reached?** Chosen: only through its DNS endpoint, which IAM checks on every request;
  the IP endpoint is off, so there is no allow-list to keep current. Nodes run as their own account with the minimal
  node role plus read access to the one image repository. Rejected: a public IP with authorized networks (it breaks
  when the home IP changes, and leaves an API server on the internet behind an allowlist) and a public IP open to all
  with IAM only (the whole internet can reach the API server) (Q121).
  [0035](adr/0035-gke-autopilot-per-session.md)
- **One token per backend, or shared?** Chosen: each cluster gets its own worker and scaler tokens (`kind`,
  `kind-scaler`, `gke`, `gke-scaler`), so one is revoked without touching the other and the broker's metrics tell
  them apart. Rejected: reusing kind's tokens on GKE (one leak exposes both; every job looks like kind's) (Q122).
  [0035](adr/0035-gke-autopilot-per-session.md) The `kind` and `kind-scaler` tokens left the registry on 2026-12-01,
  after the kind cluster was deleted (a phase 9 drill found it still taking jobs).
- **How does Ansible log in to the homelab VMs?** Chosen: one ed25519 key with a passphrase, made for the fleet and
  kept in WSL, and an `ansible` user with sudo that cloud-init creates with that key and no password. Host keys are
  trusted on first contact and refused if they change. The private half never leaves WSL (Q129). [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How does Terraform trust the Proxmox API?** Chosen: TLS verified at 1.3 or above, through a free Tailscale (Let's
  Encrypt) certificate for the host's tailnet name, which a weekly timer renews. Rejected: trusting Proxmox's CA on
  Windows (a compromised host could then impersonate any site to the PC), and `insecure = true` (anyone on the LAN
  could read the token in transit) (Q135).
  [0036](adr/0036-homelab-workers-on-proxmox.md)
- **Who may watch a batch?** Chosen: a `viewer` registry role that may call `GET /batches` and `GET /batches/{id}` and
  nothing else, with its own rate limit. It sees only counts, names and times, and only for jobs inside its clearance: a
  batch with no visible job is a 404, so a viewer cannot learn that hidden footage exists. Rejected: letting worker or
  admin tokens read the view (a leaked worker token should not gain a view of the fleet) (Q143, Q148).
  [0038](adr/0038-batches-and-progress-view.md)
- **Which machines may receive footage?** Chosen: only `pc` and the maintainer's own Colab session, `colab2`. The rule
  is who *controls* the machine, not who owns the hardware: a rented GPU or a volunteer's machine gets none (Q150). On
  Colab, clips go to `/tmp` only, are deleted after each job and never touch Drive; `colab2` got `footage` and
  `derived` clearance by a registry roll (Q157). [0039](adr/0039-pass-1-footage-jobs.md)
- **May a worker kill a job?** Chosen: only for `bad_input`, and only from a token with `footage` clearance; any other
  non-retryable `/fail` is treated as retryable. A machine the maintainer does not fully control must not be able to
  kill a job, and only a bad input is a verdict a second try cannot change. A dead job comes back with an admin
  `requeue` that resets its attempts (Q161). [0039](adr/0039-pass-1-footage-jobs.md)
- **Whose failure text is stored?** Chosen: `/fail` takes a reason code plus up to 200 printable ASCII characters of
  detail (codes and counts, never model text); the detail is kept only from `footage`-cleared tokens, and any other
  token's `last_error` is the reason code alone. Rejected: free text truncated, which would print model output about
  copyrighted footage on a terminal (Q151, Q162). [0039](adr/0039-pass-1-footage-jobs.md)
- **May the cloud broker's AWS role sign footage links?** Chosen: yes, `footage` only: Get `inputs/footage/*` and
  `results/footage/*`, Put `results/footage/*`; never `derived`. The first trial's 89 jobs all failed with S3 403,
  because the role was still `open`-only (Q82) while ADR 0039 routed footage through this broker. Who receives
  footage stays decided by the broker's clearance and the token registry. Rejected: a separate footage-only role
  (splits the blast radius, but needs a second federation and broker code) (Q167).
  [0043](adr/0043-broker-role-signs-footage.md)
- **How does someone outside the maintainer's machines contribute a GPU?** Chosen: a small trusted circle, `open`
  jobs only. An invite file holds an `open`-only token capped at one lease (`max_leases`, counted in the claim's
  SQL under a per-token lock). A Windows PowerShell installer adds a private, hash-pinned Ollama on loopback.
  Each token gets its own rate buckets, and the worker stops after 3 failed jobs in a row. The maintainer builds
  the zip after each release and sends it privately, because it carries the broker URL. Quarantine and
  second-worker agreement wait for explicit triggers. Rejected: a tray app, an unsigned `.exe`, the contributor's
  own Ollama, pasted tokens, building the zip in CI (Q168). [0044](adr/0044-contributor-mode.md)

## Cost

- **Where does compute run?** Chosen: $0 compute (local GPU, free notebooks, Google Cloud credits); AWS only
  coordinates (S3). Cloud capacity scales from the backlog, so no idle cloud workers. [0002](adr/0002-pull-based-broker.md),
  [0008](adr/0008-short-polling-with-backoff.md)
- **Request-based or always-on Cloud Run billing?** Chosen: request-based, scale to zero. Instance-based 24x7 is about
  $44 a month (napkin); idle workers back off to 60 s, so 10 of them make about 0.43M requests a month against 2M
  free (Q65). [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md)
- **Which database tier?** Chosen: Cloud SQL `db-f1-micro` with 10 GB, about $9 a month in all (read from the console
  form), over `db-g1-small` at about $29. It is the only fixed cost, and the kill switch cannot stop it.
  [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md), [0024](adr/0024-budget-kill-switch.md)
- **Public IP or private IP for the database?** Chosen: public IP with connectors required, TLS only and no
  authorized networks; private IP (Direct VPC egress, private services access) rejected for now as more to learn and pay
  for. [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md)
- **What counts toward the $20 budget?** Chosen: gross of credits. Net of the roughly $296 credits the figure would
  stay near $0 and never fire. Normal running is about $10-11. [0024](adr/0024-budget-kill-switch.md)
- **Cloud Armor or an app-level limit?** Chosen: a token bucket per role and a body limit in the app. Cloud Armor
  needs a load balancer, about $18 a month (Q46). [0019](adr/0019-public-broker-on-cloud-run.md)
- **A Cloud Function or our own service for the kill switch?** Chosen: our own container (about 100 lines); a function
  drags in Cloud Build, Artifact Registry builds and Eventarc. [0024](adr/0024-budget-kill-switch.md)
- **Always-on CPU for telemetry export?** Rejected: about 5M vCPU-seconds a month against 180k free. Chosen: a
  Scheduler call each minute (43,200 requests, about 26k vCPU-seconds napkin, inside the free tier). Secret Manager
  adds about $0.06 a month (7 versions against 6 free). [0027](adr/0027-telemetry-destination.md)
- **Which notebook GPUs?** Chosen: Colab Pro with a unit balance only, in a private notebook, as attended batches (Pro
  has no background execution). 600 units at about 1.87 an hour is about 320 T4-hours. Rejected: Colab's free
  runtimes (their FAQ rules out workers without a unit balance) and Kaggle (GPU access needs photo-ID verification,
  a privacy cost the maintainer declined) (Q96, Q97, Q99). [0030](adr/0030-colab-notebook-workers.md)
- **When does a notebook worker stop paying?** Chosen: `--idle-exit 15m` (about 0.47 units of waiting, against up to
  about 22 for a forgotten tab) and `--stop-claiming-after 11h` (finishes inside the 12 h runtime cap), plus releasing
  the runtime when the worker exits: the first real run showed Colab bills the connected runtime, not the process
  (Q105). [0030](adr/0030-colab-notebook-workers.md), [0031](adr/0031-fleet-enqueue-upload-inputs.md)
- **When does a Cloud Run job stop paying?** Chosen: three exits per task:
  - `--idle-exit 2m`
  - `--stop-claiming-after 50m`
  - a 1 h timeout, the only exit that does not depend on the worker behaving

  One task at a time, with no Cloud Run retries, since the broker already retries jobs. Zonal redundancy is off.
  The plan itself refuses a GPU for a runner that cannot use it, and a stop-claiming value past the timeout. The first
  execution did 20 jobs and exited after 2 minutes idle: 3.4 minutes, under a cent (Q109, Q111).
  [0033](adr/0033-cloud-run-job-backend.md)
- **What if the GPU is refused?** Chosen: CPU first. Google refused a request for 1 L4 on a new account, so the job
  runs `echo` on 1 vCPU, and the GPU is one variable to flip. The quota is to be asked for again with billing history.
  The model-in-the-job step (how the weights get in) waits for the GPU as step 6b, since its answer depends on GPU
  cold starts. Rejected: Compute Engine GPU VMs (also 0 quota, and they don't exit by themselves) and asking for 3
  GPUs (less likely to be approved; a quota of 1 also refuses a second execution started by mistake) (Q112, Q114).
  [0033](adr/0033-cloud-run-job-backend.md)
- **Keep a GKE cluster, or create one per session?** Chosen: Terraform creates it for a session and
  `scripts/gke-up.ps1` destroys it at the end. The first session's workers were Spot pods for about 3 minutes, a
  fraction of a cent; KEDA's own pods cost about $0.015 an hour while the cluster exists, and the cluster fee falls
  inside GKE's monthly free-tier credit. The destroy is refused while a load balancer or disk would outlive the
  cluster, since Terraform never sees those. Rejected: a standing cluster (about $11 a month in KEDA alone, plus the
  fee past the free tier) (Q118). [0035](adr/0035-gke-autopilot-per-session.md)

## Data

- **What do we store, and under which key?** Chosen: results are content-addressed by input hash, model, prompt
  version and (when present) context hash, in JSON so field boundaries are unambiguous. The same work is never done
  twice, and a result is stored before the job is completed. [0003](adr/0003-content-addressed-results.md),
  [0012](adr/0012-context-hash-in-result-key.md)
- **SQLite or PostgreSQL?** Chosen: SQLite with an atomic claim for the local phases, then PostgreSQL (psycopg pool
  capped at 4, `SKIP LOCKED` claim, advisory-locked migrations, 503 on connection errors) once the broker was
  networked. [0005](adr/0005-sqlite-job-store.md), [0016](adr/0016-sqlite-busy-handling.md), [0020](adr/0020-postgres-job-store.md)
- **How are schema changes made?** Chosen: add-only nullable columns (expand before contract), so old rows and old
  keys stay valid. [0012](adr/0012-context-hash-in-result-key.md)
- **How do bytes move?** Chosen: one bucket, `inputs/<hash>` and `results/<key>`; the input URL rides in `/lease`
  (10 min), the result URL comes from `/upload-url` (5 min, lease token required), 10 MB cap. S3 was measured
  enforcing the signed length, SHA-256 and no-overwrite (403, 400, 412); `/complete` HEADs the object before accepting.
  [0025](adr/0025-presigned-urls-and-aws-federation.md)
- **Who puts a job's input in S3, and when?** Chosen: `fleet-enqueue --upload-inputs`, with the caller's own
  credentials, before any job is registered; existing inputs are skipped, and if any upload fails nothing is
  registered. Rejected: uploading through the broker (bulk bytes and write access on the public service) and
  registering first (a worker can lease a job whose input is missing, which happened on the first Colab run).
  [0031](adr/0031-fleet-enqueue-upload-inputs.md)
- **How does Terraform state stay safe?** Chosen: two AWS stacks (bootstrap and fleet), S3 state with native locking
  (no DynamoDB), versioned with 90-day expiry, and the Google stack's state in the same bucket.
  [0017](adr/0017-terraform-aws-layout-and-state.md), [0019](adr/0019-public-broker-on-cloud-run.md)
  The homelab stack has its own key in the same bucket (`homelab/fleet/terraform.tfstate`), so a mistake there
  cannot lock or overwrite the cloud stacks (Q132). [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How are jobs grouped into a run?** Chosen: a first-class nullable `batch` column (`^[a-z0-9][a-z0-9-]{0,62}$`) with
  a partial index on `(batch, state)`, set by `fleet-enqueue --batch`; old rows stay NULL, with no backfill. The
  broker records `leased_by` and `done_by` as registry token names from the authenticated request, never from what
  the worker sends. Rejected: parsing the job id prefix (a naming habit, not data) (Q141, Q144, Q147).
  [0038](adr/0038-batches-and-progress-view.md)
- **Can a job id carry content?** Chosen: no. The view lists dead job ids, so ids come from a counter or a hash, never a
  scene name, file name or title. A pass 1 id is `<batch>-<16 hex>` of `SHA-256("<input sha256>|<model>|<prompt
  version>")`: hashing the whole content address means a re-run under a new prompt version gets new ids instead of
  being silently dropped by the idempotent insert. [0038](adr/0038-batches-and-progress-view.md),
  [0039](adr/0039-pass-1-footage-jobs.md)
- **How long does footage stay in S3?** Chosen: objects under `inputs/footage/` expire after 14 days, through a prefix
  rule on the bucket module; results (the cache) and `derived` and `open` inputs are kept. Every enqueue re-uploads
  the file, because the expiry counts from the write time. Rejected: an S3 tag or a separate footage bucket (a prefix
  rule needs no change to keys or broker) (Q149). Applied and checked on the live bucket 2026-12-01.
  [0039](adr/0039-pass-1-footage-jobs.md)
- **What is a pass 1 job's input and output?** Chosen: one shot's mp4 per job; the worker samples it with PyAV (1 frame
  per 2 s, 2 to 8 frames, long side at most 1280 px, `num_ctx` 12288) and returns one schema-checked JSON, with one
  repair retry before `/fail bad_output`. Prompt, schema and sampling are versioned together as `pass1-v1`, which is
  part of the result key, and `qwen3-vl:8b` is pinned by Ollama digest in `models.lock` (Q152-Q155). Why one shot per
  job (napkin): 8 frames are about 8K tokens and 1.2 GB of KV cache; a 15-shot cutscene in one request would be about
  120K tokens and 18 GB, more than the 16 GB GPU. [0039](adr/0039-pass-1-footage-jobs.md)
- **How was the draft prompt replaced?** Chosen: as a new version, `pass1-v2`, with v1 removed from the runner. A worker
  declares the versions it runs when it asks for a lease, so a 0.0.3 worker (draft only) can never claim a v2 job.
  The prompt takes the checklist's visual rules (present tense and third person, seen not meant, the general term for
  what it cannot identify, an altered image described literally, never called a flashback), and leaves sound,
  dialogue and naming to pass 2. People are described by visible traits; race and ethnicity are never stated, and
  gender only as "appears to be" when visually clear (Q163, Q164). Rejected: rewriting v1 in place (a 0.0.3 worker would
  answer v1 jobs with the draft under the same key) and no gender at all (pass 2 loses a cue for matching characters).
  [0040](adr/0040-final-pass-1-prompt.md)
- **Where do a shot's scene and order live?** Chosen: optional `scene` (a counter id such as `ch1-s007`, never a title)
  and `shot` columns, outside the result key; a job's first enqueue keeps them. Pass 1 is order-free; first appearance, ordering and names belong to pass 2 (Q158). [0039](adr/0039-pass-1-footage-jobs.md)
- **Which model runs pass 1?** Chosen: `qwen3-vl:8b-instruct`, pinned by digest; the worker refuses to start on a model
  whose `/api/show` capabilities list `thinking`. Ollama's `qwen3-vl:8b` is the Thinking edition and ignores
  `"think": false`: on 28 real shots 11 were cut off with the token budget spent on reasoning, while Instruct finished
  28 of 28 at a mean of 8.3 s (Q166). Rejected: raising `num_predict` (every shot pays for reasoning). Supersedes the
  model line of Q155. [0042](adr/0042-pass-1-instruct-model.md)

## Observability

- **Which telemetry standard?** Chosen: OpenTelemetry for metrics, logs and traces, with a local Grafana LGTM stack for
  development. The code instruments once and the destination is configuration. No job IDs on metric labels, and no
  tokens or content in logs. [0018](adr/0018-observability-opentelemetry.md)
- **How do we see a job nobody can run?** Chosen: a `fleet.jobs.unclaimable` gauge (jobs whose model and prompt
  version no recent lease request declared) with an alert, a worker start line stating what it can run, and a cancel
  endpoint. This came from a real silent failure (Q84-Q86). [0026](adr/0026-telemetry-signals.md)
- **How is a worker identified?** Chosen: a random install ID stored in the user profile, never derived from hardware;
  friendly names live only in dashboard value mappings; volunteers get per-job numbers only (Q69, Q87).
  [0026](adr/0026-telemetry-signals.md)
- **Where does telemetry go?** Chosen: Grafana Cloud Free (10k series, 14-day retention, no card) over OTLP, one
  write-only token per source with 90-day expiry. A leak adds noise to our quota and nothing else. Rejected: reading
  Cloud Monitoring from Grafana (needs a stored key); platform metrics stay in the Google console (Q88-Q92).
  [0027](adr/0027-telemetry-destination.md)
- **How do the PC's metrics get there?** Chosen: Grafana Alloy as a Windows service with the embedded Windows exporter
  (CPU, memory, disk, network, GPU) and its own token in a protected file (Q91). [0027](adr/0027-telemetry-destination.md)
- **How far along is a run?** Chosen: `GET /batches/{id}` and `fleet-progress BATCH --watch`: counts by state, data
  class and model, throughput over 15 minutes with an ETA, jobs done per worker, and stuck signals (2 or more attempts,
  dead jobs with their last error, workers whose lease ran out). "Went quiet" is derived from expired leases, with no
  heartbeat table. Rejected: Grafana only (a per-batch label is unbounded cardinality) and a heartbeat table (a write
  per heartbeat for what lease expiry already shows) (Q142, Q146). A static status page waits until the CLI feels
  limiting (Q143). [0038](adr/0038-batches-and-progress-view.md) Its first live drill showed the phase 7 kind cluster
  had done 11 of 12 jobs: it was still running after phase 7 closed, restarted by Docker Desktop on boot.
- **How does a worker report a failure?** Chosen: in 9a none could; a dead job read "N attempts, last held by X, lease
  expired" (Q145). 9b added `POST /fail` with five reason codes and a `last_error` column, so a `bad_output` frees a
  job in seconds instead of after three lease timeouts, plus a `fleet.jobs.failed` counter labelled by reason, outcome
  and token (Q151). [0038](adr/0038-batches-and-progress-view.md), [0039](adr/0039-pass-1-footage-jobs.md)
- **How long does a worker take per job, and who ran what when?** Chosen: the broker stores `leased_at` (latest lease
  start), records a `fleet.job.service_time` histogram (lease to done) labelled by worker token, and serves
  `GET /batches/{batch}/timeline` (one row per job with names and times) for a swimlane chart. The broker measures it
  because the Colab worker installs without telemetry, and the rows outlive Grafana's 14-day retention. Rejected: a
  lease history table (every attempt kept) until retries are worth studying (Q165). [0041](adr/0041-job-timeline.md)
- **How do I watch a batch on a page, or show it on the portfolio?** Chosen: fleet-dash shows a batch live or as a
  portfolio snapshot; the token stays in a local process and only allow-listed fields leave.
  [0057](adr/0057-fleet-dash-live-page-and-snapshot.md)

## Operations

- **Push or pull for work?** Chosen: pull. Workers poll `/lease` with exponential backoff and full jitter (cap about
  60 s); a busy worker asks again at once. [0002](adr/0002-pull-based-broker.md), [0008](adr/0008-short-polling-with-backoff.md)
- **How long is a lease, and whose clock counts?** Chosen: the broker sends a duration, never a deadline; the worker
  times it with a monotonic clock and renews at two thirds of the TTL. [0004](adr/0004-lease-durations-and-clocks.md)
- **What happens to a job whose worker dies?** Chosen: lazy expiry (no reaper), an attempt counter, dead letters after
  `max_attempts`, and an idempotent complete. [0006](adr/0006-lease-lifecycle.md)
- **How should a worker react to each failure?** Chosen: status codes encode the reaction (409 lost lease, 422
  rejected result, 401 stop loudly, 5xx retry); invalid output is never stored. [0007](adr/0007-http-contract-and-auth.md)
  (its auth was accepted for local use, then hardened for the public broker in 0011 and 0028),
  [0010](adr/0010-worker-failure-handling.md)
- **Where does the broker run, and how does it log in to its database?** Chosen: Cloud Run with a Cloud SQL Auth Proxy
  sidecar and IAM login, no password (Q56). Kubernetes is a backend, not the control layer.
  [0002](adr/0002-pull-based-broker.md), [0021](adr/0021-cloud-run-and-cloud-sql-deployment.md)
- **How are images built and run?** Chosen: a worker image without a model runtime (the model server is separate),
  digest-pinned non-root bases, Compose for local runs. [0014](adr/0014-container-images-and-compose.md)
- **How is service restored after a kill-switch trip?** Chosen: a reviewed `terraform apply`; the plan showing the
  public binding "to add" is the signal. A `check` warns at plan time. Drilled: 404 again about 5 minutes after the
  budget drill's 403, with a flood-path drill showing about 90 s of IAM propagation. [0024](adr/0024-budget-kill-switch.md)
- **What is the health route called?** Chosen: `/health`. Cloud Run's front end reserves some paths ending in "z", so
  `/healthz` on the public URL returned Google's 404; a test now asserts no route ends in "z" (Q106).
  [0029](adr/0029-named-worker-tokens.md)
- **How does a plan of the live stack get the right flags?** Chosen: one wrapper, `scripts/tf-fleet.ps1`, that always
  passes them, never on a saved plan, and refuses `destroy -auto-approve`. Two flags default to off so a fresh clone
  can plan; a plan that forgot them showed 8 destroys, caught in review. Rejected: defaults of true, a committed
  `.tfvars`, and `prevent_destroy` (blocks deliberate teardowns). [0032](adr/0032-live-stack-flags-in-one-wrapper.md)
- **How is a worker token revoked?** Chosen: a new registry version, then a revision roll, because Cloud Run resolves
  secret environment variables when an instance starts; then the old version is disabled and destroyed. Drilled
  2026-11-29 ([runbook.md](runbook.md)). [0029](adr/0029-named-worker-tokens.md)
- **How is a Cloud Run job started?** Chosen: by hand, `gcloud run jobs execute fleet-job`, once per batch, like an
  attended Colab run. The job's definition is in Terraform, applied in two reviewed plans, so the token's secret is
  filled before the job that reads it exists. Rejected: starting jobs from the backlog (Scheduler or Eventarc), which
  is phase 7's autoscaling (Q108). [0033](adr/0033-cloud-run-job-backend.md)
- **How do Kubernetes workers find the queue?** Chosen: the pods use the cloud broker over HTTPS like any other
  worker; Kubernetes is one more backend, not the control layer (Q115).
  [0034](adr/0034-kubernetes-workers-scaled-by-keda.md)
- **What scales them?** Chosen: a KEDA ScaledJob on `GET /queue`: one Kubernetes Job per worker, at most 3, which
  exits when the queue is empty, so the cluster goes back to zero pods. Rejected: a ScaledObject over a Deployment
  (it restarts a worker that exits when idle, and a scale-down kills a pod mid-job), and KEDA's Postgres scaler (it
  gives the cluster database access and bypasses the broker) (Q117). [0034](adr/0034-kubernetes-workers-scaled-by-keda.md)
- **Which GKE release channel?** Chosen: Stable (Kubernetes 1.35), because KEDA 2.21 is tested on 1.34-1.36 and Regular
  was already on 1.37. Rejected: Regular for its newer features (Q120). [0035](adr/0035-gke-autopilot-per-session.md)
- **Where do the always-on workers run?** Chosen: two small VMs (1 GB, 1 vCPU) on the maintainer's Proxmox host,
  created by Terraform (bpg/proxmox, API only) after one VM by hand. Rejected: Hyper-V on the desktop (the
  maintainer already runs Proxmox, and Hyper-V VMs sit on a different virtual switch from WSL) (Q123, Q127, Q128). [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How much can the Proxmox token do?** Chosen: a privilege-separated token for a `terraform@pve` user, with a
  custom role on one pool, two storages and the bridge, no Sys.Modify, and an expiry of one year. The VMs are proven
  by a live apply with no 403 (Q131). [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How do the workers get onto the VMs?** Chosen: Ansible from WSL. The pip package goes in a venv, under a
  hardened systemd unit, from the attested release wheel pinned by SHA-256 with hash-pinned dependencies. The unit
  uses Restart=on-failure with a start limit (5 in 10 minutes). The inventory comes from Terraform's output, never a
  file (Q124, Q136-Q138). [0036](adr/0036-homelab-workers-on-proxmox.md)
- **What may reach the VMs?** Chosen: nftables (`inet`), inbound traffic dropped except SSH and ping from the LAN
  over IPv4, and a guard that refuses to apply the rules from outside that LAN (Q130).
  [0036](adr/0036-homelab-workers-on-proxmox.md)
- **Which token, and where does it live?** Chosen: their own named `homelab` token (open clearance), read from the
  vault at run time into one root-only 0600 file. No Ansible Vault file is committed (Q125, Q139).
  [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How are the VMs laid out and addressed?** Chosen: IDs 810-811 named `fleet-hl-1/2` on `local-lvm` (never the
  data pool), static addresses outside the router's DHCP range set by cloud-init, the router as their DNS server,
  and no guest agent (the provider would wait for it after every start; this revises Q133's plan to install it)
  (Q128, Q133). Rejected: cloud-init snippets to install the agent, which need SFTP and a sudo rule on the Proxmox
  host, far more access than creating VMs. Found live: without a nameserver, Proxmox hands the VMs the host's
  Tailscale resolver, which they cannot reach. [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How is the real Metaphor run staged?** Chosen: in three parts. 9a the progress view, 9b the fleet side of pass 1
  proven on hand-cut chapter 1 clips, 9c the full run once the Metaphor pieces (script table, alignment, drafts,
  reference set) exist (Q140). Trial clips follow shot boundaries, at most 30 s (longer shots split with 1 s of
  overlap), audio removed, 720p (Q156). The trial is one complete chapter 1 cutscene, then a pass 2 dry run by hand
  judged against the published audio description guides, whose copies and a cited checklist go into the Metaphor
  repo before the pass 1 prompt is final (Q159, Q160). [0039](adr/0039-pass-1-footage-jobs.md)

## Tooling

- **How are decisions recorded?** Chosen: ADRs in the same PR as the change, Proposed until approved.
  [0001](adr/0001-record-decisions.md)
- **What is "good enough to commit"?** Chosen: one command, `scripts/check.sh` (pre-commit plus every package's tests),
  which CI runs too so they cannot drift; `scripts/ship-pr.sh` ships; `scripts/mutate.py` proves tests catch bugs.
  [0013](adr/0013-dev-tooling-scripts.md)
- **How is the supply chain pinned?** See Security: SHA-pinned actions and hooks, hash-pinned CI tools, locked installs,
  Dependabot with a cooldown, and the oldest supported Python in CI. [0009](adr/0009-ci-supply-chain.md),
  [0022](adr/0022-container-hardening-and-pinned-ci-tools.md)
- **Which Ansible, and how is it checked?** Chosen: ansible-core 2.22.1 in WSL Debian from Debian's `pipx` (not an
  install script piped to a shell), built-in modules only, so no collections. CI runs a syntax check and
  ansible-lint's production profile from hash-pinned requirements (Q126).
  [0036](adr/0036-homelab-workers-on-proxmox.md)
- **How is the playbook proven before it reaches the VMs?** Chosen: a CI job, `ansible-e2e`, that runs
  `ansible/site.yml` unchanged, twice, over SSH against a Debian 13 container with systemd as PID 1. Run 2 must report
  `changed=0`, and 15 s later the worker must be active with no restarts, even with the broker unreachable on purpose.
  The judging lives in shell functions that tests feed canned output, and mutation testing showed each check fails a
  test when neutralised. The container runs `--privileged` (systemd and nftables need it) on a throwaway
  GitHub-hosted VM, with no secrets. Why: three phase 8 bugs passed the text tests, lint and syntax check and only
  showed on a real Debian 13 machine with systemd (#74, #76, and a missing `python3-packaging`). Rejected: text tests
  and lint only (what the bugs got through), a QEMU VM in CI (no guaranteed nested virtualisation, minutes to boot), a
  container without systemd (the service and its restart policy are what broke), and Molecule (one more framework
  for one playbook). Limits: no cloud-init, real boot or Proxmox, so the first VM run after such changes still needs
  the maintainer. [0037](adr/0037-ansible-converge-test-in-ci.md)
- **How do Windows-held secrets reach Terraform and Ansible?** Chosen: Terraform for the homelab runs on Windows
  through `scripts/tf-homelab.ps1`, which reads the vault. `scripts/ansible-fleet.ps1` passes Terraform's outputs and
  two vault values into WSL for one run through `WSLENV` (Windows to WSL only), and restores the environment
  afterwards (Q134). [0036](adr/0036-homelab-workers-on-proxmox.md)
