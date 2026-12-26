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
- **Keep AWS when the free plan closes?** The account closes about late January 2027, and it holds the Terraform state
  of every remote stack, the results bucket and the broker's federated S3 access. Chosen: upgrade to the paid plan in
  the first week of January 2027 and add a second budget of $5 a month (alerts on actual and forecast spend), beside the
  existing $30 one (Q14). Napkin: roughly $0.10 to $1.50 a month, so $5 is about 3x the high estimate: it catches a
  mistake without being noisy. Until the upgrade, the state is backed up before each apply and weekly. Rejected: moving
  state and results to Google Cloud Storage (free inside the credits, but it ends the AWS side the maintainer set out to
  learn; rejected for that reason, not for cost) and letting the account close and recreating later (loses the state
  bucket). The Google kill switch does not cover AWS. [0062](adr/0062-keep-aws-on-the-paid-plan.md)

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
- **Where do a person's corrections live?** Chosen: a localhost review app (FastAPI, plain HTML, no build step) over an
  append-only SQLite table of `set`, `confirm` and `revert` rows, each carrying the hash of the machine output it
  corrects; current state is derived and the pipeline reads exported files, never the database. Footage and derived text
  stay on the maintainer's machines (Q150), so it cannot be hosted. Rejected: editing files by hand (no history, no
  queue), JSONL (no transactions, no append-only enforcement), Gradio (fights the custom slider and the localhost
  token), a React SPA (Node and a second test stack) and Cloud Run (footage and derived text on a public endpoint).
  SQLite rather than the broker's PostgreSQL: one person, one machine. [0046](adr/0046-local-review-app-and-corrections-log.md)
- **When does a confirmed border go stale?** Chosen: a scene's hash covers exactly `scene`, `event`, `kind`, `start`
  and `end`; `reasons`, `explain`, `cuts` and `confidence` are explanation and are not hashed. Otherwise every
  recalibration of the segmenter would invalidate every confirmation, since its reasons carry numbers. Existing
  confirmations go stale once on upgrade. Rejected: moving the explanation to a sibling file (one scene's output over
  two files kept in step) and hashing the whole entry (each re-fit discards all human work). Amends 0046.
  [0050](adr/0050-review-staleness-from-border-fields.md)
- **How are a cutscene's start and end found in the longplay video?** Chosen: a `segmenter/` package on the
  maintainer's PC only. faster-whisper `small` (CPU, int8) transcribes and one order-keeping alignment places the
  chapter's lines. A start is the first line's onset minus its EVT offset minus a calibrated voice delay (the median
  once there are three confirmed scenes), snapped to a fade or cut within ±1 s; the end is searched after the last
  line (EVT tail + 4 s), a fade preferred. Only a well-aligned scene with a snapped start and a fade end is `high`
  confidence; the rest go to the review queue with their reasons. Why: before a scene's first line nothing waits for
  the player, so timing predicts the start; after it the player's clicks stretch the scene, so the end cannot be
  predicted. Rejected: picture only, a HUD classifier over all shots, `large-v3` and CUDA GPUs (no ROCm build, so no
  local GPU), PySceneDetect on the whole video, and anchoring on the first well-heard box instead of the first text
  box. Silent scenes are unsupported, and calibration rested on two confirmed scenes at first. Real accuracy is
  measured by acceptance and review, never by tests. [0048](adr/0048-segmenter-voice-anchors-evt-timing-picture-snap.md)
- **Where does the script and heard text show up, and what is the per-game contract?** Chosen: a chapter page in
  fleet-review (a strip of scenes, an acceptance row of frames moved against a ±2-frame band, an alignment plot on one
  shared axis, hand-built SVG). The segmenter also writes `heard.json` and `report.json`, each tied to `borders.json`
  by `source_sha256`; `lines.json` stays text-free, and text is served one line per request, never in the page
  payload, the demo or a capture. The script table's two JSONL files are documented as the integration point for
  another game. Rejected: three separate views, d3 or another chart library, a number-only panel (the maintainer
  would need the game open to know which line a weak dot is), and a per-game plugin layer.
  [0051](adr/0051-chapter-view-and-script-table-contract.md)
- **How do confirmed borders become pass 1 results on the PC?** Chosen: three rerunnable commands. `fleet-segment
  shots` re-detects cuts inside the confirmed window, numbers shots from 1 per scene, splits shots over 30 s into
  30 s pieces with 1 s overlap and writes a manifest; `fleet-enqueue --manifest` enqueues one job per row and records
  each job's result key beside the clips; `fleet-results fetch` downloads results with the caller's own AWS
  credentials and checks each against its record. No broker or IAM change. A recut deletes the stale `pass1-jobs.json`
  and `pass1/`, so pass 2 never reads results of shots that no longer exist. Accepted limitation: job ids hash clip,
  model and prompt version, not the scene, so one clip in two scenes is one broker job. Rejected: a broker route
  serving result bodies (the broker on the data path, new auth) and cutting by hand.
  [0052](adr/0052-chapter-to-pass1-shots-enqueue-results.md)
- **How does pass 2 turn shot descriptions into text the mod can use?** Chosen: code joins shots to lines (in-engine
  scenes snap forward with T = 1.0 s; movies use the line before the gap), then one local model call per scene
  (`fleet-pass2 run`, `qwen3-vl:8b-instruct`, text only, `pass2-v1`) fills a summary and per-line descriptions. Code
  rejects missing or extra keys, text over its cap, a name the game has not shown yet, and 6 or more consecutive script
  words, with one repair retry. The maintainer confirms speaker names per chapter, and no confirmed list means no
  names. `join-low` and `gap-overflow` are flags that rank the scene in the review queue, not blocks. It runs locally
  because derived text cannot go through the cloud broker yet (ADR 0043). Rejected: a fleet job, one call per line, the
  model choosing anchors (they would drift; code owns the keys), one entry per shot, and trusting the table for names.
  [0053](adr/0053-pass2-scene-summary-and-line-descriptions.md)
- **Could pass 2 become a fleet job after all?** Asked again on 2026-12-05, once the v2 runner existed. Still no,
  for now. The known route is to encrypt each scene bundle with `age` to the maintainer's own workers before upload:
  the broker then signs links to bytes it cannot read, and ADR 0043 holds. That brings leases, retries and the
  dashboard, but adds key handling on three machines. The maintainer kept the local command. No ADR, because nothing
  changed.
- **Which model writes pass 2 v2, before the spike that compares them?** Chosen: `qwen3-vl:8b-instruct`, pinned by
  digest in `pass2/models.lock` (`num_ctx` 16384, `num_predict` 4096), provisionally. The runner refuses any other
  build and any Thinking edition. Rejected: waiting for the 8B against 30B spike before building the runner, which
  would have held all the work behind a measurement. Cost if wrong: re-running the chapters once the spike picks
  another model. Results are keyed by model digest, so nothing stale is reused.
  [0068](adr/0068-pass2-model-8b-provisional.md)
- **Where are game-wide name reveals decided?** Chosen: one names page for the whole game. Each name gets a
  `known_from` scene, and the chapter `names.json` files are generated from it. Roles ("Soldier") carry no guard and
  are listed in an optional `roles` key that the readers exclude. The speaker shown in the box can't be derived from
  the game files, because labels switch on story flags at run time, so each name keeps two candidates. Rejected:
  deciding names per chapter (a reveal in chapter 3 would have to be repeated in every later file) and deriving the
  speaker from the game files. [0070](adr/0070-names-page-game-wide-reveals.md)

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
  portfolio snapshot; the token stays in a local process and only allow-listed fields leave. One `fleet-dash` command in
  the broker package: `serve` is a local server on 127.0.0.1 that holds the viewer token and polls the broker every 5 s,
  and `snapshot` writes one self-contained HTML file with unlabelled workers anonymized and times relative to the batch
  start. One hand-written SVG renderer, no build step, in the portfolio's tokens; no broker change. Rejected: a page in
  fleet-review (the footage tool, with no broker credentials), charts built in the portfolio (written twice), Grafana
  (cannot take the portfolio's look or export a static page), a deny-list instead of the allow-list, Observable Plot
  or D3, and server-sent events. [0057](adr/0057-fleet-dash-live-page-and-snapshot.md)
- **Who tells the maintainer when something is wrong?** Chosen: email. A batch ran with the fastest worker absent and
  nobody was told, because the Grafana rules had no contact point (Q17). Google Cloud gets an uptime check on `/health`,
  a 5xx alert (more than 5 errors in a 5-minute window), Cloud SQL down and Cloud SQL CPU above 80% for 15 minutes, all
  to one email channel. The uptime check signs as Google's monitoring agent, which is granted `roles/run.invoker`, and
  accepts only 2xx, so removing public access (the kill switch) does not page as an outage: it announces itself through
  the budget or flood email and the IAM-change email. The Grafana contact point's address is read from the environment
  in an opt-in file. Not built because no metric exists: "no worker heartbeat during a batch" (a heartbeat-age gauge is
  the follow-up). Cost: the 6 conditions come to about $2.25 a month, the uptime check about $0, from Google's pricing
  examples. Rejected: a channel per severity, accepting 403 as alive, a Terraform-managed Grafana Cloud contact point
  (it needs an alerting-write token, a standing credential for a one-off), a new broker 5xx counter, Slack or push
  notifications, and alerting from the worker side. [0061](adr/0061-alerts-reach-the-maintainer.md)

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
- **How does a registry change reach the running broker?** Chosen: the live stack pins the registry's Secret Manager
  version in `scripts/tf-fleet.ps1`, so an invite or a revocation is a new version, a one-line pin change, a reviewed
  plan, an apply and a PR. Why: the earlier gcloud roll left drift after each change, and the Windows Sandbox drill
  of 2026-12-02 alone made three registry changes. The cost is minutes for a revocation instead of about a minute (16 s
  from the new revision serving to the 401 in the earlier drill); an urgent revocation plans with a `-var` override and
  disables older versions right after the apply, and a break-glass gcloud command exists. Rejected: the broker
  re-reading the registry every 60 s (about $0.15 a month and new code), `ignore_changes` on the container's env (it
  would hide every env change) and keeping the roll. Supersedes the roll in 0029's amendment.
  [0045](adr/0045-pin-the-worker-registry-version.md)
- **How is a registry change made safely?** Chosen: `scripts/registry.ps1 add|remove`, because doing it by hand went wrong
  twice on 2026-12-03 before anything was applied: the vault copy was stale (listing `pc` while the live registry had
  seven entries, so applying it would have revoked six workers), and a plan without the three image variables planned to
  destroy the broker, the kill switch and `fleet-job`. It starts from the registry the broker serves (the pinned
  version), never the vault copy, refuses duplicates, unknown names and removing the last entry, checks the live
  broker serves the pinned version, and exits non-zero unless the plan's only change is the broker's registry
  version. It plans and never applies. Every `tf-fleet.ps1 plan` now also reads the three live image digests and
  refuses when one is missing (Q16), and `fleet-job` has `deletion_protection = true`. The cost is a working gcloud
  login, and a false refusal costs a `git pull`. Rejected: keeping the vault as the source, a Python tool, an
  `-Apply` flag, grepping `plan -detailed-exitcode`, and a Terraform-side "keep what runs" default.
  [0058](adr/0058-registry-script.md)
- **Does the PC worker run by default?** Chosen: no. The logon task (ADR 0059: a per-user Scheduled Task with an
  interactive token, no admin, no stored password) stays installed but disabled, and is enabled and started for a test
  or a batch, because the PC's compute is needed for other work (2026-12-04). The cost is the failure 0059 fixed: 0 of
  21 jobs ran on the PC on 2026-12-03 because nobody had started it. Rejected: starting at every logon, uninstalling
  the task, and running only when the PC is idle. Stopping mid-job loses only the work done, since the lease expires and
  another worker takes the job. Supersedes 0059. [0063](adr/0063-pc-worker-on-demand.md), [0059](adr/0059-pc-worker-at-logon.md)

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
- **How does the review app look, and how is its script checked?** Chosen: the portfolio's base tokens in one stylesheet,
  with the video stage in the palette "Night film" (red means a problem and nothing else), and OFL-licensed fonts
  bundled in the package (about 175 KB) instead of fetched. `fleet-review demo` builds a throwaway folder with a test
  pattern and made-up scenes, and portfolio images are taken only from it, so nothing can show the game. Browser
  checks are Node scripts driving the installed Edge over the DevTools protocol (no npm packages), run locally and not
  in CI yet, since seven script faults on real data passed HTML unit tests. Rejected: a CSS framework or bundler, fonts
  from a CDN (a third party seeing each page load) and Playwright (a dependency the maintainer declined).
  [0047](adr/0047-review-app-look-demo-and-browser-check.md)
- **How do scene previews stay fast?** Chosen: one 540p proxy per (source hash, chapter), built in a background thread
  at `serve` start, with previews stream-copied from it (0.06 s for a 30 s cut, against re-encoding 30 s from the proxy
  in 1.3 s); the window start snaps to the proxy's 0.5 s keyframe grid and the page is told the snapped start. Cost:
  about 1 min of CPU and about 170 MB of disk per 15 min chapter. The proxy re-encodes at about 17x real time. Until it
  exists, previews fall back to a 540p re-encode. `/frame` stills stay full resolution, and pass 1 still cuts from
  the source. Rejected: a GPU (AMF) encode (measured no faster, 2.2 s against 2.0 s, and 1.8x larger), a per-scene
  re-encode from the source and serving the whole proxy with a page-side offset (where frame-exactness bugs would come
  from). Amends 0046. [0056](adr/0056-review-chapter-proxy.md)
- **How do we make every decision's cost visible?** Chosen: every ADR carries a Trade-offs table (Chosen, Rejected,
  What we give up, Revisit when), backfilled for ADRs 0001-0047 on 2026-12-03, and `scripts/decision_map.py` (standard
  library only) generates an offline HTML decision graph from the ADRs on demand. A cost no source supports is written
  `[NEEDS VERIFICATION]` rather than guessed. Rejected: leaving trade-offs in prose, a hand-maintained diagram (it
  drifts), a docs-site generator (a dependency, a build step, a hosting question) and committing the generated page
  (every parallel ADR branch would conflict on it). [0049](adr/0049-adr-trade-offs-and-decision-map.md)
- **How is the AWS stack run?** Chosen: `scripts/tf-aws.ps1` runs Terraform under `with-secrets.ps1` with the stack's
  three vault values and adds `-input=false`, so a missing value fails instead of stopping at a prompt. The repository
  check and the apply and destroy gates (a saved plan only, at most 30 minutes old; no `destroy -auto-approve`, in
  any spelling) moved into `scripts/tf-wrapper.ps1`, shared with `tf-fleet.ps1`; a change to a gate now changes both
  stacks. Rejected: documented bare commands (nothing gated the apply), one generic `tf.ps1 <stack>` (the stack name is one
  more argument to get wrong on a destructive command) and a copy of tf-fleet (the gates drift).
  [0064](adr/0064-aws-stack-wrapper.md)
- **How does CI pin Terraform and its providers?** Chosen: one named Terraform version and a committed lock file per
  module, with `-lockfile=readonly`, so a provider with no lock entry fails the check. Give up: fixes arrive only when
  someone bumps the version (Dependabot does not track it). Rejected: the latest release on each run. Revisit when a
  bump is forgotten for long. [0108](adr/0108-ci-pins-terraform-and-its-providers.md)

## Pass 2, the review app and the export

Added 2026-12-18 for ADRs 0054-0115 (0065 was never written; 0095 is still Proposed). Each entry names what we give
up. Pass 2 is the second step of the audio-description pipeline: it turns pass 1's shot notes and the script into
the texts the mod speaks. Only the maintainer's accepted ADRs are listed as decided; a status other than Accepted is
named in the entry.

### Who may see what

- **Which text may be committed?** Chosen: character names may be committed; dialogue, script-table text and derived
  output may not. Give up: a search of the public repo finds the game's character names, and the publisher could ask.
  Rejected: ids and counts only, and scrubbing the branch. [0081](adr/0081-character-names-may-be-committed.md)
- **Where may pass 2 send frames and dialogue?** Chosen: only to a local model host, checked against an allow-list of
  local host forms, unless `--allow-remote-model` is given. Give up: bare LAN names and IPv6-only hosts need the flag.
  Rejected: no check, and resolving the name to an address. [0082](adr/0082-pass2-model-url-local-hosts-only.md)
- **Do descriptions go to Anthropic?** Chosen: only these exceptions, all through Claude Code on the subscription: Sonnet
  writes shot descriptions from frames (0104), writes pass 2 one call per scene (0106), matches the cast with a movie
  scene's shot descriptions (0112), times movie cues from frames, the cue's text, the looks of the people it names and, to
  reword it, the shot descriptions (0145), checks them before export from frames, the text and those looks, and
  compares a movie scene's old and new cue texts for lost details (both 0146). The reference set's judge also
  sends a scene's reference and draft texts with its shot descriptions (0134). Give up: derived text leaves the maintainer's machines for those steps, a
  seed, and, on a limit, the chapter does not finish (no automatic fallback to the 8B). Chosen over: the local 8B (58%
  at best on the answer key) and the metered API. Opus (83%) was rejected for now: about 8 points of recall for the
  limits. [0104](adr/0104-shot-descriptions-by-sonnet-through-claude-code.md),
  [0106](adr/0106-pass2-written-by-sonnet-through-claude-code.md),
  [0112](adr/0112-claude-suggests-who-is-in-a-movie-scene.md)
- **Is Gemini part of the pipeline?** Chosen: no. Gemini on Vertex AI runs once, before the credits expire (2026-12-25),
  for a chapter 1 reference and a larger answer key, capped at $5 (expected about $1-2). Give up: Gemini's better
  recall in steady state (79% against 56% at the time). Revisit when the local pipeline cannot get near the reference.
  [0103](adr/0103-gemini-once-for-a-reference.md)
- **How are backups of the review data kept?** Chosen: restic, encrypted on the PC, to an SFTP-only container on the
  homelab pool (the video once, to the pool only) and the small files also to a private GCS bucket through an
  impersonated service account. Give up: a fire or theft that takes the homelab and the PC loses the video (about
  43 GB; re-capture needed). Rejected: an SMB share (malware on the PC could overwrite it), Proxmox Backup Server, a
  tarball with `age`. [0060](adr/0060-review-backups-restic-tank-gcs.md)

### What counts as good enough

- **When is the first release ready?** Chosen: the fixed per-scene-type checklist is met, with a private alpha of
  blind testers as the gate; essential descriptions play automatically. Give up: months with no public release.
  Rejected: shipping the baseline and improving. [0066](adr/0066-first-release-meets-the-north-star.md)
- **How is the story bible scored?** Chosen: against the maintainer's confirmed `bible.json`, per speaker, at shot level
  (`fleet-pass2 bible-score`). Give up: gold and product share one review, so an accepted wrong pick is baked into
  the key. Rejected: a separate labelled test set. [0073](adr/0073-bible-scored-against-the-maintainers-confirmed-bible.md)

### Pass 2 design

- **What does pass 2 write?** Chosen (v2): typed entries per moment (orientation, box, silent, choice, card, recap),
  dialogue as input with a code check against copying, a model-proposed importance the maintainer confirms, and a
  rolling bible. Give up: the script reaches the model, so its runtime must be one of the maintainer's backends, and a
  larger schema. Rejected: a model blind to the dialogue (v1) and a summary plus line entries.
  [0067](adr/0067-pass2-v2-typed-entries-dialogue-importance-bible.md)
- **Where do pass 2's rules live?** Chosen: in fleet-review first (Python and a JS join), copied by pass 2 and pinned by
  shared golden files, one case per file. Give up: two copies to keep in step and a second implementation of the join in
  JS for the slider. Rejected: a shared package. Revisit when a third user of the rules appears.
  [0055](adr/0055-pass2-rules-shared-with-the-listening-room.md)
- **How is the listening room built?** Chosen: a room that plays a scene's recording with the mod's speech simulated
  from a cited player model, pacing modes, an overlap strip and hand drafts. Give up: a sample can disagree with the
  game's voice, close times are estimates and the player model is a copy that can drift. Rejected: NVDA through its
  DLL and pre-rendered WAVs. [0054](adr/0054-listening-room.md)
- **Which model does pass 2 use locally?** Chosen: the 8B, pinned by digest, provisionally, with a startup probe that
  lets a thinking-capable model pass if a short `think: false` prompt answers without reasoning. Give up: a possibly
  better 14B or 20B model, and one extra model load per start; a flaky server blocks the start. Rejected: an allow-list
  of hybrid model names. [0068](adr/0068-pass2-model-8b-provisional.md),
  [0071](adr/0071-thinking-capable-models-pass-a-think-off-probe.md)
- **Are length caps hard?** Chosen (pass2-v3): the model is told each entry's caps and a word budget, repairs with the
  problem messages, and over-long text is flagged for the reviewer. Give up: texts are not export-ready on their own.
  Rejected: failing the scene, a decoder `maxLength` (it cuts mid-sentence) and trimming in code.
  [0096](adr/0096-pass2-tells-the-model-its-caps-and-length-is-soft.md)
- **What if a scene is too big for one call?** Chosen: first a larger context size for that scene only (32768, the
  largest that leaves headroom on the 16 GB card); then windows of 10,000 tokens cut between shot-tied entries, with an
  opening call for the card and orientation and the previous window's entries as context. Give up: about 2.4 GB more
  VRAM for one scene; more calls per split scene; each window sees less. Rejected: raising the size for every scene,
  20,000-token windows (slower, broke its JSON twice). [0098](adr/0098-pass2-larger-context-tier-for-big-scenes.md),
  [0099](adr/0099-pass2-splits-a-scene-too-big-for-one-call.md)
- **How do descriptions reach each entry?** Chosen (v6): each entry carries its own shots' descriptions, dialogue words
  are hidden, and a window retries single entries; a missing importance is soft. Give up: bigger prompts and more
  windows, and the model no longer sees what a line says. Rejected: lookup by id, failing the window.
  [0105](adr/0105-pass2-v6-entry-descriptions-hidden-dialogue-entry-retries.md)
- **Movie cues (v7, then v8).** Chosen in v7: a cue is one full sentence, and a cue too small for one (under 25
  characters of gap) joins the nearest cue with room. Superseded in part by v8 after the maintainer listened in game:
  a cue sits at its shot (or at the end of the line speaking then), one cue per moment with no gap limit, no merge,
  and the card and an event's orientation are the setup only. Give up in v8: each cue is a pause in the screen-reader
  path (about 69 cues in chapter 1 against 38), a long cue is no longer asked to be shorter, and "never ahead of a
  reveal" stays a review judgement. Rejected: ducking the dialogue, dropping detail cues, a code rule for reveals.
  [0114](adr/0114-pass2-v7-movie-cues-are-full-sentences-and-a-cue-too-small-for-one-joins-its-neighbour.md),
  [0115](adr/0115-pass2-v8-movie-cues-at-their-shot-one-per-moment-setup-only-cards.md)
- **When is a movie cue spoken?** Chosen: a step after pass 2 looks at the frames, the model names the frame
  where each thing shows, code sets the time, a second look confirms a change, and a cue that cannot wait is reworded.
  Give up: frame calls per cue, and a cue the first look wrongly keeps is not asked again. Rejected: shot starts only,
  one look, moving however far it takes. Every cue also sits at least 0.2 s after its cut, because the game cuts a little
  after our cut times; give up that 0.2 s. [0145](adr/0145-a-movie-cue-is-timed-by-what-is-on-screen.md)
- **What must hold before a movie card reaches the mod?** Chosen: a check of the card as exported: the frames
  around each cue in one shot, Sonnet finding what the short text names, a second call before a failure, and the
  maintainer may accept a failed cue (for that cue on that footage only). Give up: a second command and a second
  export, and no card until it has run.
  Rejected: warn and export anyway, checking inside the timing step (it never sees edits or hand-made cues).
  [0146](adr/0146-a-movie-card-reaches-the-mod-once-its-cues-passed-a-check.md)
- **Can a scene be made by hand?** Chosen: a scene editor starts from the model's draft (or blank) with live checks, a
  hand-made scene is never overwritten, and use records a hash of the scene's skeleton so the queue flags it when
  today's differs. Give up: model wording can anchor the maintainer's, a better model does not improve hand-made
  scenes, and bible changes do not count as stale. [0100](adr/0100-scene-editor-and-hand-made-pass2.md),
  [0102](adr/0102-flag-a-stale-hand-made-pass2.md)
- **What does the maintainer's verdict judge?** Chosen: unfinished work is saved as a draft in the corrections log, and
  a verdict judges the edited text, counting only for its wording. Give up: every reader of the log must know to
  ignore drafts, and an edited text asks again. Rejected: browser localStorage.
  [0107](adr/0107-pass2-page-video-beside-the-text-and-draft-saves.md)

### The story bible

- **Where does the cast come from?** Chosen: the script's speakers, with candidate shots from line timing; the model
  only picks the person per shot and describes. Give up: silent characters are not in the bible, and shots where the
  speaker is visible but silent are not candidates. Rejected: a model that proposes the cast from sightings.
  [0072](adr/0072-speaker-first-story-bible.md)
- **How does the bible pick a speaker?** Chosen: one mid-line frame per candidate, 448 px, sent to a vision model; where
  code cannot locate a speaker, the reviewer clicks them once and the model only describes the crop. Give up: mouth
  movement is judged from one still, and an unplaced speaker costs one click. Rejected: a clip, a drawn box, and the
  model picking from a whole frame. [0074](adr/0074-bible-picks-the-speaker-from-the-frames.md),
  [0080](adr/0080-reviewer-places-speakers-code-cannot-locate.md)
- **Which other ways to pick were tried on paper and rejected?** A `speaking` field in pass 1 (0077), a second model
  that marks each pick agreed or disputed (0078), and image embeddings for "same person across shots" (0079), all
  Rejected 2026-12-05. Each would cost a pass 1 re-run, a second model's time or a detector to keep working, and 0074
  alone was to reach the gold target. [0077](adr/0077-pass1-marks-who-is-speaking.md),
  [0078](adr/0078-two-models-agree-or-the-reviewer-decides.md),
  [0079](adr/0079-image-embeddings-match-people-across-shots.md)
- **Does a confirmed character carry to the next chapter?** Chosen: a confirmed speaker keeps its description and only
  its shots are re-picked. Give up: a look that changes is not re-detected, and chapters must be confirmed in order to
  benefit. Rejected: re-describing every speaker, and carrying drafts. [0075](adr/0075-confirmed-cast-carries-across-chapters.md)
- **Can the game's event data help?** Chosen: investigate first, then use actor lists as a filter and a hint, not the
  only answer; a bible appearance is `spoken` or `seen`, code suggests `seen` shots and the reviewer confirms once per
  scene. Give up: movie scenes stay uncovered and a missed silent appearance stays missed. Rejected: accepting event
  data unreviewed and matching people by looks. [0076](adr/0076-game-event-data-as-bible-ground-truth.md),
  [0097](adr/0097-bible-appearances-spoken-and-seen.md)
- **Which names may a text use?** Chosen: the names page holds one game-wide record of when the player first knows each
  name; every chapter guards every name not yet revealed there. A name that is an ordinary word can be marked
  exact-case. Undecided names save without a decision, and a card asks one question at a time. Give up: pass 2 re-runs
  of earlier chapters when a reveal is decided, a person must notice each clash, and a shouted name in all caps can
  slip. Rejected: guarding only the characters who talk, auto-detecting clashes. [0070](adr/0070-names-page-game-wide-reveals.md),
  [0085](adr/0085-guard-every-unrevealed-name-in-every-chapter.md),
  [0086](adr/0086-exact-case-names-for-ordinary-words.md),
  [0087](adr/0087-save-undecided-names-and-a-strict-finder.md),
  [0088](adr/0088-names-page-guided-card.md)

### The review app

- **How does a chapter run?** Chosen: two admin-only broker routes sign uploads and result downloads, so the PC needs
  no AWS login; then nine fixed steps run from fleet-review one at a time, with state read from disk and progress read
  from one printed line. Give up: the broker role also writes `inputs/`, a restart loses the live view, and one call
  can sign up to 100 uploads of 200 MB (no rate limit; budgets only alert). Rejected: the maintainer's `aws login`,
  steps side by side, a saved "done". [0069](adr/0069-runner-broker-signed-admin-transfers.md),
  [0110](adr/0110-a-chapter-runs-from-fleet-review-one-step-at-a-time.md)
- **How does a new chapter start?** Chosen: it borrows the nearest chapter's calibration and says so; scenes with lines
  but no event file are placed as in-engine scenes; time covered by no scene (2 s or longer) becomes a leftover clip
  the reviewer decides. Give up: a delay measured on another chapter, and a click per leftover. Rejected: hand-cutting
  two scenes first, a third scene kind, extending neighbours automatically.
  [0109](adr/0109-a-new-chapter-borrows-calibration-and-places-script-only-scenes.md),
  [0090](adr/0090-leftover-clips-cover-the-whole-chapter.md)
- **What is the page frame?** Chosen: one frame for every page (status and one primary action, the work area, a rail),
  work first and the rail below on narrow screens, a compact pinned player under 62rem, and one canonical component
  set with one meaning per colour. Give up: a bigger diff page by page, the To do list below the fold on narrow
  windows, and every component maintained by us. Rejected: a component library, Storybook, Jinja templates for now.
  [0083](adr/0083-one-page-frame-review-where-heard.md), [0084](adr/0084-narrow-screens-work-first.md),
  [0091](adr/0091-fleet-review-design-system-inventory-and-rules.md),
  [0101](adr/0101-compact-pinned-player-on-narrow-screens.md)
- **How are fields kept readable?** Chosen: a separate `--field-edge` token at 3:1 or better on both backgrounds. Give
  up: a thin margin (3.50 is the lowest), and a palette change can drop it below 3. Rejected: darkening `--rule-soft`
  for everything. [0089](adr/0089-form-control-edges-meet-3-to-1.md)
- **What does the queue show?** Chosen: one card at a time in dependency order (disagree, borders, leftovers, describe;
  chapter order inside each), the bible one character at a time, the listening room as a script beside a sticky player,
  and pass 2 one text at a time. Give up: seeing every item at once and comparing neighbours. Rejected: an urgency
  rank, a triage inbox, a timeline, a sheet. [0092](adr/0092-queue-one-card-in-dependency-order-and-bible-one-character.md),
  [0093](adr/0093-listen-script-view-pass2-one-text-and-page-fixes.md)
- **Does the Pipeline page show Claude usage?** Chosen: small rings for a step's Claude tokens and the 5-hour and weekly
  windows, only on describe and pass 2, read from the worker's own stream. Give up: no reading between runs and no
  way to say how much of the allowance a chapter takes. Rejected: the `/usage` endpoint and Claude credentials.
  [0111](adr/0111-claude-usage-rings-on-the-pipeline-page.md)
- **What if a scene changed since its draft?** Chosen: keep one small record of the state the draft saw, ask before Use
  when today's differs, and change `pass2.json` in one way only, which sets aside what is there. Give up: questions after
  changes that would have been harmless, and numbered copies piling up in a scene folder. Rejected: working out which
  version is newer (two designs, each with routes around it) and comparing file dates.
  [0147](adr/0147-use-asks-when-the-scene-changed.md)
- **What does the export write?** Chosen: also a folder `<chapter>/scene-cards/<event>/`, named and typed the way the
  mod reads it, and two scenes of one event are refused. Give up: a second file per scene that can differ in date, and
  such a scene has no descriptions until merged. Rejected: the mod learning our ids, joining the two scenes.
  [0113](adr/0113-the-export-writes-a-folder-the-mod-can-read.md)

### Workers

- **Blender render jobs.** Chosen: `blender-v1` jobs (`open` data, frame-range chunks, default 10) on the maintainer's
  machines; the worker downloads a pinned Blender and one worker can offer several kinds. Give up: a download per
  machine and Colab session, and no control over which kind a machine takes next. Rejected: per-backend installs, a
  container image, one kind per process. [0094](adr/0094-blender-render-jobs-and-multi-kind-workers.md)
- **How do installed workers update?** Proposed, not Accepted: update on start to the release the broker announces
  (version and bundle hash from a reviewed Terraform variable), with `auto` as the runner default. Give up: an apply
  per release, a broker compromise could force a downgrade to an older real release, and a long-running worker stays
  on the old version until restarted. Rejected: following the latest GitHub release and a background updater.
  [0095](adr/0095-worker-updates-from-a-broker-announced-release.md)

## Agent jobs and capacity

Added 2026-12-20 for ADRs 0117-0124.
The trigger: on 2026-12-18 the desktop's free memory fell to about 4 GB of 31 GB while several Claude Code agents
worked beside the game and the browser, and Claude Code killed background jobs twice. The answer is in two parts:
move agent work to the laptop as fleet jobs, and admit the heavy steps only when measured memory allows. Numbers
come from the [learning log](learning-log.md) (2026-12-19 and 2026-12-20) and the ADRs. Each entry names what we give up.

### Agent jobs

- **Where do agent briefs run?** Chosen: a new `agent-brief` job type, leased like any job, run on the laptop as
  headless Claude Code in auto mode with the project's own config, in a named worktree. The brief and the hand-back
  are `derived` text, so they cross the tailnet by SSH and the broker holds only hashes. Give up: the desktop must be on
  to hand a job over or take its hand-back, a job type and a worker loop to build, and a Ghidra rebuild of about 10
  minutes per machine after a build-script change. Claude usage does not move, since all
  machines share one subscription. Rejected: a laptop session taking briefs by message, SSH from the main session,
  homelab or cloud machines first, code-only jobs (3 of 16 recent agents, too little relief).
  [0117](adr/0117-claude-agent-briefs-run-as-fleet-jobs.md)
- **What if the agent fails after it ran?** Chosen: the job completes with a failed hand-back and a reason code,
  not a broker failure. A `derived`-only token cannot end a job at the broker, so every broker failure would rerun the
  agent on a new branch, up to three times, each able to open an auto-merge PR. Give up: the broker's own view of the
  failure, since the job reads `done` there. Rejected: `/fail` with retries, and letting a `derived` token end a job.
  [0117](adr/0117-claude-agent-briefs-run-as-fleet-jobs.md)
- **When is an agent job done?** Chosen: `done` only with a PR for the branch and a passed check; otherwise `failed`
  with `not_delivered` or `check_failed`. A profile preflight (short probe commands, 60 s each) fails a job in seconds
  with `setup` when a tool is missing. The first real job ran 22 minutes and delivered nothing, yet read `done`.
  Give up: a job that rightly ends without a PR reads as failed, and a setup fault is not retried elsewhere by itself.
  Rejected: `done` on the hand-back stamp alone, a broker retry on another worker.
  [0119](adr/0119-a-job-is-done-only-when-it-delivered-and-a-preflight-checks-the-machine.md)
- **What about a job that should open no PR?** Proposed, not Accepted: the submitter marks it report-only. It is `done`
  with a report, a passed check and a confirmed "no PR", the worker pushes nothing for it, and its follow-ups stay
  report-only. A measuring job ran 72 minutes, returned its report and read `not_delivered`. Give up: a forgotten flag
  still reads as failed, and its worktree goes after 7 days with any uncommitted files. Rejected: the agent deciding
  that no PR was needed (a job that delivered nothing could excuse itself), and leaving it as is.
  [0148](adr/0148-a-job-can-be-report-only.md)
- **When does the preflight run?** Chosen: also once at worker start and after a profile reload, in the profile's
  repo, as warnings only. A stale PATH then shows in the start-up log within seconds, not when the first job arrives
  hours later. Give up: a broken profile does not stop the worker, the start-up run uses the checkout rather than a
  fresh worktree, and only the last 200 characters of one output line are logged. Rejected: exiting on a failure
  (a restart costs the vault password), and per-job checks only.
  [0123](adr/0123-preflight-also-runs-at-worker-start.md)
- **Does an edited profile need a restart?** Chosen: the worker checks the file's stat at each job start, re-reads
  it on change and keeps the last good set on a bad edit, with one warning. Give up: a change to the set of
  profiles, their holds or the token still needs a restart, because the broker routes by what was advertised at
  start. Rejected: a file-watcher thread, a reload signal (Windows has none), reloading the token.
  [0121](adr/0121-agent-profile-edits-apply-from-the-next-job.md)
- **Where is a worker token made?** Chosen: on the worker's own machine; the desktop registers only its SHA-256
  (`registry.ps1 add -Sha256`). The secret never crosses machines, chat or network, and the hash is not secret. Give
  up: the desktop cannot check that a hash belongs to a real token, so a typo costs one failed worker start.
  Rejected: making the token on the desktop and copying it over.
  [0118](adr/0118-a-worker-token-is-made-on-its-own-machine.md)
- **What cleans up after a job?** A job's C# build left a compiler server running on the laptop, holding memory the
  next job needs. Chosen: an optional `after_job` list in each profile (for Metaphor, `dotnet build-server shutdown`),
  run in order, 30 s each, after the hand-back is delivered. A failure only warns and never changes the outcome. The
  commands are skipped if another agent job is running. Run after delivery, not before: before, a worker that dies
  mid-clean-up loses a finished job of up to 2 hours and re-leases it, possibly opening a duplicate PR. Give up: the
  next lease waits up to 30 s per command, a broken clean-up is easy to miss in the log, each profile names its own
  clean-up, and a server may outlive a job until the last overlapping job ends. Rejected: worker code that knows .NET,
  failing the job when clean-up fails, killing `dotnet.exe` by name (it would kill the maintainer's own builds), and
  an agent-side build flag (the agent can run any command). [0124](adr/0124-agent-profiles-clean-up-after-each-job.md)

### Capacity

- **How many agents fit on the desktop?** Chosen: limit by measured free memory, not a fixed count. Phase 1 measures
  with a 2 s local sampler (the private working set by program family), our own charts, and per-process metrics in
  Alloy. Findings: Claude itself is cheap (15 processes held 1.9 GB); the heavy steps are the problem. The full
  `check.sh` cost about 2.5 GB (2,495 MB) over 26 min 28 s; a clean C# build cost 3.0 to 3.8 GB; an uncapped build started one
  node per core (16) and ran the PC out of memory. Give up: one more phase before agents are limited, and charts we
  maintain. Rejected: gating on a guessed cost, screenshots of Grafana Cloud, all-process metrics, a 5 s scrape.
  [0120](adr/0120-agent-concurrency-follows-measured-memory.md)
- **What decides whether a heavy step starts?** Chosen: a gate, `scripts/heavy`. It admits a step when free memory
  minus a 4 GB reserve minus the cost of steps still warming up covers the step's measured cost plus 20%. It reads the
  local counter (Grafana is a minute late), waits up to 20 minutes, then exits 75 and suggests the laptop. C# builds
  get `-m:4 -nodeReuse:false`. A user-level hook denies unwrapped heavy commands. The shape is CloudWatch target
  tracking with a warm-up and a cooldown. Give up: a step can be refused on a day with more room; a late-peaking step
  can dip into the reserve; the cap costs some speed on an idle PC (2 min 09 s against 1 min 40 s, on different
  machines); one more hook to keep. Rejected: a fixed count, a Windows Job Object limit, automatic overflow to the
  laptop, gating inside the worker only. [0122](adr/0122-heavy-steps-wait-for-free-memory.md)
- **Why is every gated step measured first?** Chosen: costs live in one file, and an unknown step is refused. The mod's
  own full check on the laptop was measured at 4,130 MB over 919 s (5.0 GB with margin); a later job saw about
  2.9 GB, one sample, so 5.0 GB stays until a clean re-measure. Give up: a new heavy step waits for a measurement
  before it can run. Rejected: reserving the full cost for the whole run, and a Windows Job Object limit per step (a
  hard cap kills the step instead of waiting, and measured costs vary by up to 20%).
  [0122](adr/0122-heavy-steps-wait-for-free-memory.md)
