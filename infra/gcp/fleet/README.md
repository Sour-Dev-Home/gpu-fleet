# infra/gcp/fleet

The broker on Google Cloud (ADR 0021): Artifact Registry, a Cloud SQL for PostgreSQL instance, empty Secret
Manager secrets, a service account, the Cloud Run service, a request-log exclusion and a 4xx alert. State is in
the AWS state bucket (`gcp/fleet/terraform.tfstate`). No tfvars: the project ID and the alert email come from the
vault and are never committed.

Run order matters: the service needs an image, the image needs the registry, and the broker's database user needs
its grant before the first revision starts. So: apply, tokens, password, grant, push, apply.

**Who may run it.** A project Owner can do everything below. Otherwise the deploying user needs: Service Usage
Admin, Project IAM Admin, Cloud Run Admin, Cloud SQL Admin, Artifact Registry Admin, Secret Manager Admin,
Logs Configuration Writer, Monitoring Editor, Service Account Admin, and Service Account User on `fleet-broker`.

## 1. Sign in (no keys)

```powershell
gcloud auth login
gcloud auth application-default login     # what Terraform's google provider reads
aws login --profile fleet                 # the state bucket is in AWS, as in infra/aws/README.md
$env:AWS_PROFILE = "fleet"
```

## 2. The project ID and alert email, from the vault

```powershell
Set-Secret -Vault fleet -Name TF_VAR_project_id     # prompts; paste the project ID
Set-Secret -Vault fleet -Name TF_VAR_alert_email    # prompts
Set-Secret -Vault fleet -Name TF_VAR_billing_account   # prompts; the billing account ID (kill switch)
cd infra/gcp/fleet
../../../scripts/with-secrets.ps1 -Names TF_VAR_project_id -- pwsh -NoProfile -Command 'gcloud auth application-default set-quota-project $env:TF_VAR_project_id'
../../../scripts/with-secrets.ps1 -Names TF_VAR_project_id,TF_VAR_alert_email,TF_VAR_billing_account -- terraform init
```

(The quota project makes Application Default Credentials bill API calls to this project, not a Google default.)
**A bare `terraform plan` here plans a teardown of the live Grafana export and token registry** (the live stack is applied
with `grafana_export=true` and `worker_token_registry=true`, both defaulting to false; ADR 0032). Every Terraform command
below runs through the wrapper `../../../scripts/tf-fleet.ps1 <subcommand> ...` (it adds the live flags and the five vault
secrets to plan, apply, destroy and import), shortened to `tf`. Steps 3 and 8 of a from-scratch build can't use it: the
Grafana vault entries and the registry don't exist yet, so those blocks use the bare three-name `with-secrets.ps1` form.
Switch to `tf` once they exist. `gcloud` commands that need the ID run under `with-secrets` too, or use `gcloud config set project` once.

## 3. First apply (no image)

```powershell
# bare form, not `tf`: the wrapper's live flags need the Grafana vault entries and the registry, which don't exist yet
$names = "TF_VAR_project_id,TF_VAR_alert_email,TF_VAR_billing_account"
../../../scripts/with-secrets.ps1 -Names $names -- terraform plan "-out=tfplan"   # review: the infra-reviewer agent, then you (CLAUDE.md)
../../../scripts/with-secrets.ps1 -Names $names -- terraform apply tfplan         # about 10 minutes: the Cloud SQL instance is the slow part
```

This makes everything except the Cloud Run service (`broker_image` is null).

## 4. The two broker tokens (new ones for the cloud)

Generate NEW tokens (not the local ones; docs/secrets.md) straight into the vault under cloud names, then add them as
secret versions. Python reads the variable itself and hands the exact bytes to gcloud on its stdin, so the token
appears on no command line. Do NOT pipe it from PowerShell (`python ... | gcloud ... --data-file=-`): that stored the
token plus "\r\n" (46 bytes, measured), even on PowerShell 7.6.

```powershell
foreach ($n in 'FLEET_CLOUD_WORKER_TOKEN','FLEET_CLOUD_ADMIN_TOKEN') {
  Set-Secret -Vault fleet -Name $n -Secret ([Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
}
$add = "import os,shutil,subprocess,sys; subprocess.run([shutil.which('gcloud'),'secrets','versions','add',sys.argv[2],'--data-file=-'],input=os.environ[sys.argv[1]].encode(),check=True)"
../../../scripts/with-secrets.ps1 -Names FLEET_CLOUD_WORKER_TOKEN -- python -c $add FLEET_CLOUD_WORKER_TOKEN fleet-worker-token
../../../scripts/with-secrets.ps1 -Names FLEET_CLOUD_ADMIN_TOKEN -- python -c $add FLEET_CLOUD_ADMIN_TOKEN fleet-admin-token
```

Check the STORED bytes, never the value. Printing to stdout adds its own newline, so write to a file, measure it and
delete it (a base64 token of 32 bytes is 44 bytes, with no whitespace at either end). Expect `44 True`:

```powershell
$f = Join-Path $env:TEMP "fleet-secret-check"
try {
  gcloud secrets versions access latest --secret=fleet-worker-token --out-file=$f
  python -c "import sys;b=open(sys.argv[1],'rb').read();print(len(b),b==b.strip())" $f
} finally {
  Remove-Item $f -ErrorAction SilentlyContinue   # always, even if gcloud or python failed
}
```

A different number (45 or 46) means a stray newline got in, and the broker would reject its own workers.
The broker serves the version pinned in `scripts/tf-fleet.ps1` (`worker_registry_version`, ADR 0045), read when an
instance starts. After adding a version, set the pin to its number, then plan and apply with `scripts/tf-fleet.ps1`:
the only change should be the registry's `version` on `fleet-broker`, and the apply starts a revision that reads it.
No `gcloud run services update`, so no drift. An urgent revoke can plan before the pin's PR with
`-var worker_registry_version=<n>` (a later `-var` wins); record the number in the wrapper afterwards.

## 5. The `postgres` password (never in Terraform, never on a command line)

```powershell
Set-Secret -Vault fleet -Name FLEET_CLOUDSQL_POSTGRES_PASSWORD -Secret ([Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
$set = "import json,os,subprocess,shutil,urllib.request as u; g=shutil.which('gcloud'); p=subprocess.check_output([g,'config','get-value','project'],text=True).strip(); t=subprocess.check_output([g,'auth','print-access-token'],text=True).strip(); r=u.Request(f'https://sqladmin.googleapis.com/v1/projects/{p}/instances/fleet/users?name=postgres',data=json.dumps({'password':os.environ['FLEET_CLOUDSQL_POSTGRES_PASSWORD']}).encode(),method='PUT',headers={'Authorization':'Bearer '+t,'Content-Type':'application/json'}); print(u.urlopen(r,timeout=60).status)"
../../../scripts/with-secrets.ps1 -Names FLEET_CLOUDSQL_POSTGRES_PASSWORD -- python -c $set
```

The value goes from the vault into Python's environment and from there into the Cloud SQL Admin API request body
(`users.update`): never the clipboard (Windows clipboard history and cloud sync keep it), never a command line
(`gcloud sql users set-password` has only `--password=` and an interactive prompt, no file or stdin option, and gcloud records its command
line in its logs). **UNVERIFIED:** this call is written against the API reference and has not been run; expect
`200` (or `204`), and check the first run before relying on it. The access token is short-lived and is in argv of
nothing: it is read from `gcloud auth print-access-token` inside Python.

## 6. One-time bootstrap: let the IAM user create tables

This must come before step 8. The broker runs its migrations at STARTUP as the IAM user; without the grant the
startup probe fails, the revision never becomes ready and step 8's apply errors. The cause is SQLSTATE 42501
("permission denied") in the revision's logs, not a 503.

`scripts/bootstrap-cloudsql.ps1` does it all in Docker: it runs the pinned Auth Proxy and `psql` images on a private
Docker network (nothing is published on the host, so it can't touch a local postgres), with your own login
(application default credentials) mounted read-only, and the postgres password only as an environment variable from
the vault. It needs `roles/cloudsql.client` (an Owner has it). Least privilege, no ownership transfer and no role
membership (on PostgreSQL 16+ granting the IAM role to `postgres` may be refused):
`GRANT CONNECT, CREATE ON DATABASE fleet` and `GRANT USAGE, CREATE ON SCHEMA public` to the IAM user.

```powershell
$env:AWS_PROFILE = "fleet"      # the script calls terraform output
../../../scripts/with-secrets.ps1 -Names FLEET_CLOUDSQL_POSTGRES_PASSWORD -- pwsh -NoProfile -File ../../../scripts/bootstrap-cloudsql.ps1
```

Expected output (the second line is `max_connections`; 25 on `db-f1-micro`):

```
 result
---------
 granted
 max_connections
-----------------
 25
```

(psql's table layout may differ slightly.) Both image references in the script are checked against the pins in
`cloudrun.tf` and `compose.yaml` by `scripts/tests/test_gcp_stack.py`.

## 7. Build and push the image (a unique tag per build)

Tags are immutable and `:latest` is never used: the tag is the short git SHA.

```powershell
gcloud auth configure-docker us-central1-docker.pkg.dev
$repo = tf output -raw registry_path
$sha  = git rev-parse --short HEAD
docker build --platform linux/amd64 -t "$repo/broker:$sha" broker     # Cloud Run is amd64
docker push "$repo/broker:$sha"
docker buildx imagetools inspect "$repo/broker:$sha" | Select-String Digest     # sha256:...
```

Old tagged images are never deleted automatically. When the registry nears 0.5 GB, delete old ones by hand
(`gcloud artifacts docker images delete`), never the deployed digest.

## 8. Second apply, by digest

```powershell
$env:TF_VAR_broker_image = "$repo/broker@sha256:<digest from step 7>"
# bare form again (same reason as step 3); `$names` is defined there
../../../scripts/with-secrets.ps1 -Names $names -- terraform plan "-out=tfplan"
../../../scripts/with-secrets.ps1 -Names $names -- terraform apply tfplan
```

(Not a secret, so it can live in the shell. A tag is refused by the variable's validation.)

**An apply that is not about an image keeps the image that is running.** Since Q16 (ADR 0058) `scripts/tf-fleet.ps1 plan`
does this itself: it reads the broker's, kill switch's and job's live digests (`scripts/live-images.ps1`) and refuses to
plan if one cannot be read or is empty. A `TF_VAR_*_image` (or `-var`) you set is kept; set one only to change that image.
The manual read below is for a plain `terraform` outside the wrapper. Never use a digest from a file you saved earlier
(not a `%TEMP%` file, not a note):

```powershell
$region = "us-central1"
$live = gcloud run services describe <svc> --region $region --format='value(spec.template.spec.containers[0].image)'
$env:TF_VAR_broker_image = $live      # <svc> is the broker; the kill switch has its own service and variable
```

Why: a stale file nearly rolled the kill switch back to the pre-flood image (caught in plan review, 2026-11-28). The
service is the only source of truth for what runs now, and `tf plan` is read for any image line it changes.

## 9. Smoke test

The health route is `/health`, not `/healthz`: Google's front end reserves some paths ending in "z" on run.app URLs and
answers `/healthz` with its own HTML 404 (measured 2026-11-28; ADR 0029, Q106). Three checks (the first call is a cold
start: a few seconds):

```powershell
$url = tf output -raw service_url
Set-Content body.json '{"capabilities":["smoke"],"models":["smoke"]}'     # no secret in it
curl.exe -i "$url/health"                                                  # 204 no body: the broker is up
curl.exe -i "$url/nope"                                                    # 404 {"detail":"Not Found"}: the broker answered
curl.exe -i -X POST -H "Content-Type: application/json" -d "@body.json" "$url/lease"      # 401: no token
Remove-Item body.json
```

Then `/lease` with a named worker token (the registry, below; the single legacy secret `fleet-worker-token` is
destroyed once `worker_token_registry` is true, so never read it here). The vault hands the token to Python as an
environment variable, so it is never on a command line; expect `204` (an empty queue, or nothing matching):

```powershell
../../../scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN_PC -- python -c "import http.client,json,os,sys,urllib.parse as p; t=os.environ['FLEET_WORKER_TOKEN_PC']; c=http.client.HTTPSConnection(p.urlparse(sys.argv[1]).netloc); c.request('POST','/lease',json.dumps({'capabilities':['smoke'],'models':['smoke']}),{'Authorization':'Bearer '+t,'Content-Type':'application/json'}); print(c.getresponse().status)" $url
```

The unknown-path 404 as JSON proves the request reached the container; a revision that never started means the grant
(step 6); a `401` with the token means the stored version has stray bytes (step 4's check).

## Rotating the broker's tokens

Steps follow docs/secrets.md; the Cloud Run parts:

With `worker_token_registry` false (the legacy setup), both `-previous` secrets exist, empty; with it true, only
`fleet-admin-token-previous` does, and worker tokens rotate per registry entry instead (revoke or replace one entry in
`fleet-worker-tokens`, see "Revoke one token" below). A revision that references a secret with no version can't
start, so versions come first, then the flag. The steps below apply to the admin token, and to the worker token only in
the legacy setup.
1. Copy the current values into versions of `fleet-worker-token-previous` and `fleet-admin-token-previous` (the step 4
   commands, reading the current token from the vault, e.g. a `..._PREVIOUS` vault entry as in docs/secrets.md).
2. Add the NEW tokens as new versions of `fleet-worker-token` and `fleet-admin-token` (step 4 commands).
3. Apply with `TF_VAR_rotation_in_progress=true`: a new revision passes the previous tokens too and reads `latest`.
   Both old and new tokens now work. Switch the workers.
4. Set `rotation_in_progress` back to false and apply (the env refs go). Then disable and destroy superseded versions
   (`gcloud secrets versions disable N --secret=...`, then `gcloud secrets versions destroy N --secret=...`): the free tier is 6 active versions.

## Announcing a worker release (ADR 0095)

After a `worker-v<version>` tag builds the release, verify the bundle before trusting its hash: a tampered release
would carry a matching `.sha256` file too. Download `fleet-worker-app-<version>.zip`, run (after `git fetch --tags`)
`gh attestation verify fleet-worker-app-<version>.zip -R Sour-Dev-Home/gpu-fleet --source-ref refs/tags/worker-v<version> --source-digest "$(git rev-parse 'worker-v<version>^{commit}')" --signer-workflow Sour-Dev-Home/gpu-fleet/.github/workflows/release-worker.yml`
(without the last three flags, an attestation from any workflow on any branch passes), then `sha256sum` that
verified file and check it equals the release's `.sha256`, and that a rebuild of the tag gives the same SHA-256
(docs/runbook.md, "Releasing a worker update", step 3). Copy the version and that SHA-256 into `worker_release` in the
git-ignored tfvars (`app_url` is
`https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-v<version>/fleet-worker-app-<version>.zip`; the
variable's validation refuses any other URL). Then `terraform plan` (the only change should be the broker's
`FLEET_WORKER_RELEASE` env), `infra-reviewer`, and the maintainer applies. Never `apply` from an agent session. A
rollback is an older release in the same variable; `null` announces nothing.

## Named worker tokens (ADR 0029)

Each worker (your PC, Colab, a volunteer) gets its own token with its own clearance, and can be revoked alone. The
broker keeps only SHA-256 hashes. Terraform creates the secret `fleet-worker-tokens` (a container, plus the broker's
read access, never a version) and the flag `worker_token_registry` (default false) decides whether the broker reads it.
Until the flag is set, nothing changes: one worker token, cleared for `open`.

**Deploy order (two applies, never combined):**
- Apply A, first: build and push the broker image from this branch (steps 7 and 8), then ONE apply that sets
  `broker_image` to the new digest, together with the `/health` startup probe, with `worker_token_registry` still false.
  The image and the probe change in the same revision: the old image has no `/health`, the new one no `/healthz`, so never
  roll the new image with `gcloud` under the old probe.
- Apply B, later: add a version to `fleet-worker-tokens` (step 2 below), then a separate apply with
  `worker_token_registry=true`.

Clearance is the maintainer's choice per token: your own tokens (`pc`, `colab`) get full clearance (the private
Colab is yours, Q96); volunteer tokens (phase 10) get `open` only. Footage stays on the maintainer's own backends.

1. Make a token per worker. The script stores it in the vault and prints only the registry entry:
   ```powershell
   ../../../scripts/new-worker-token.ps1 -Name pc -Clearance footage,derived,open
   ../../../scripts/new-worker-token.ps1 -Name colab -Clearance footage,derived,open
   ```
2. Assemble the registry: `{"tokens": [<entry>, <entry>]}` (the printed entries, comma-separated). Put that JSON in the
   vault as `FLEET_WORKER_TOKENS` (`Set-Secret -Vault fleet -Name FLEET_WORKER_TOKENS`, it prompts), then add it as a
   version with the same Python command as step 4:
   ```powershell
   $add = "import os,shutil,subprocess,sys; subprocess.run([shutil.which('gcloud'),'secrets','versions','add',sys.argv[2],'--data-file=-'],input=os.environ[sys.argv[1]].encode(),check=True)"
   ../../../scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKENS -- python -c $add FLEET_WORKER_TOKENS fleet-worker-tokens
   ```
3. Apply with `TF_VAR_worker_token_registry=true`: the new revision reads `latest` of the secret and gets neither
   `FLEET_WORKER_TOKEN` nor `FLEET_WORKER_CLEARANCE` (both set is a startup error). A malformed registry stops the
   revision from starting (the log names the entry and the rule, never the text): the previous revision keeps serving.
   With the flag true, Terraform also stops managing the legacy single-token secrets: this apply (and any later one)
   destroys `fleet-worker-token` and `fleet-worker-token-previous` and the broker's access to them. That is intended,
   the registry replaces them (the plan shows them as `will be destroyed`; any other destroy is a stop). A local or
   legacy setup with the flag false keeps them. `fleet-worker-tokens` itself has `deletion_protection = true`.
   **Rollback after this apply:** pre-registry revisions can't start (their env refs point at the destroyed secrets),
   so going back means deploying a new revision (set `worker_token_registry` false, re-create the legacy secrets and
   their versions first, then apply), not by routing traffic to an old revision.
4. Give each worker its own token: `with-secrets.ps1 -Names FLEET_WORKER_TOKEN_PC -- <worker command>`
   (the worker reads it as `FLEET_WORKER_TOKEN`; map the name in the command, as for the other secrets).

**Add or revoke tokens (after the first registry version):** `scripts/registry.ps1 add <name> -Clearance ...` or
`scripts/registry.ps1 remove <name>` (ADR 0058). It reads the registry the broker serves (the pin in
`scripts/tf-fleet.ps1`; the vault's `FLEET_WORKER_TOKENS` copy is no longer read), adds the new version through stdin,
moves the pin, and plans with the live image digests; it first checks that the broker serves the pinned version and that
no newer enabled version exists, and it refuses unless the only change is the registry version (runbook "If a run is
refused or interrupted" covers a stop mid-run). Then
review the plan and `scripts/tf-fleet.ps1 apply tfplan` (ADR 0045); the next request with that token gets 401 once the new revision serves. Then disable and destroy the
old versions, never the pinned one (`gcloud secrets versions disable N --secret=fleet-worker-tokens`, then `destroy`):
a pin set back to an old version would trust the revoked token again. Then `Remove-Secret -Vault fleet -Name
FLEET_WORKER_TOKEN_<NAME>`. A new version alone changes nothing: the broker serves the pinned one.

## Cloud Run job (ADR 0033)

`fleet-job` is one more worker: start it by hand, and it leases `open` jobs until the queue is empty, then exits.
It runs CPU-only with the `echo` runner until L4 quota exists (`job_gpu`). Its token is `gpujob`, cleared for `open`.
Its own secret, `fleet-worker-token-gpujob`, is readable only by the job's account. Work from this folder with the `tf`
wrapper and `$repo` from step 7.

1. Make the token and register it. This is the same registry change as a revocation, with an entry added instead of
   removed:
   ```powershell
   ../../../scripts/new-worker-token.ps1 -Name gpujob -Clearance open
   ```
   Add the printed entry to `FLEET_WORKER_TOKENS` in the vault. Add the new registry as a version of
   `fleet-worker-tokens` (Named worker tokens, step 2), then pin its number and plan and apply, as under **Revoke
   one token** (ADR 0045; this procedure predates it and once used a `gcloud` roll).
2. Apply A, without `job_image`: it creates the job's account, its secret (no version) and the read grant. The plan
   shows 3 to add and 0 to destroy, and 1 to change only if step 1's pin has not been applied yet (the broker's
   registry `version`).
3. Put the token into its secret from the vault (`$add` as in Named worker tokens, step 2):
   ```powershell
   ../../../scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN_GPUJOB -- python -c $add FLEET_WORKER_TOKEN_GPUJOB fleet-worker-token-gpujob
   ```
4. Build and push the worker image (step 7 with `worker`), and read its digest:
   ```powershell
   docker build --platform linux/amd64 -t "$repo/worker:$sha" ../../../worker
   docker push "$repo/worker:$sha"
   docker buildx imagetools inspect "$repo/worker:$sha" | Select-String Digest
   ```
5. Apply B, only after step 3: a job whose token secret has no version cannot start. Set
   `$env:TF_VAR_job_image = "$repo/worker@sha256:<digest>"`, then plan. It shows 1 to add (the job). Then apply.
   - **Rotating `gpujob` later needs no apply.** Add a new version of its secret. The job reads `latest` when each
     task starts, so the next execution uses it; a running one keeps the old token.
6. Run a batch:
   - Enqueue `echo` jobs: `fleet-enqueue --demo 20 --data-class open --upload-inputs`, as in the runbook.
   - Then: `$jr = tf output -raw job_region; gcloud run jobs execute fleet-job --region $jr --wait`.
   - The execution ends about 2 minutes after the queue is empty (`--idle-exit`). The execution's logs show
     `worker started`, the jobs and `idle`.
   - **One execution at a time.** Parallelism 1 holds only within an execution, so a second `execute` starts a
     second paid task, which shares the `fleet-job` metrics series. Check `gcloud run jobs executions list --job
     fleet-job --region $jr` first. On a GPU, the quota of 1 refuses the second one.

**Before any apply that is not about the job's image**, the wrapper's `plan` reads the live digest for you (step 8). By hand:
```powershell
$env:TF_VAR_job_image = gcloud run jobs describe fleet-job --region (tf output -raw job_region) --format='value(spec.template.spec.template.spec.containers[0].image)'
```
Without it, the plan removes the job. The job is stateless, but it has `deletion_protection = true` (Q16): a destroy needs
a deliberate two-step change (set it false, apply, then destroy).

**GPU later:** `TF_VAR_job_gpu=true` once Cloud Run L4 quota exists (Q112). Also set `TF_VAR_job_region` if quota
was granted in another region; an image in that region's registry pulls faster. Changing `job_region` replaces the job
(a new location is a new resource), and the replace fails at apply while `deletion_protection = true`: a two-step change.
First set `deletion_protection = false` in `job.tf`, plan and apply; then change `job_region`, plan and apply; then set
protection back to `true`. The wrappers (`tf-fleet.ps1`, `registry.ps1`) read the job's digest in `TF_VAR_job_region`,
else `TF_VAR_region`, so export the same values before planning.
- The plan refuses `job_gpu` while the runner is still `echo`, which would pay for an L4 and use none of it. Round 2
  brings the model server first.
- If Cloud Run rejects the GPU job's create, add `launch_stage = "BETA"` to the job, and check the plan for it.

## Kill switch (ADR 0024)

At 100% of the $20 monthly budget (`budget_usd`) a private Cloud Run service, pushed by Pub/Sub, removes `allUsers`
from the broker's invoker role: callers get Google's 403. Budget data lags by hours, so this caps the damage, not
the first dollar. It needs `TF_VAR_billing_account` (the billing account ID, in the vault: `Set-Secret -Vault fleet
-Name TF_VAR_billing_account`) alongside the other variables, and the deploying user needs Billing Account
Administrator (or Costs Manager) on the billing account, plus Pub/Sub Admin. The google provider here sets
`user_project_override` and `billing_project` so the budget API call is billed to the project.

**Before trusting $20**: open the billing report for this project with credits excluded and confirm normal running
is about $10-11 gross (the budget counts gross spend, free-tier usage included). `currency_code = "USD"` must
match the billing account's currency.

**Build, push, apply** (the same as steps 7 and 8, image name `killswitch`, tag = short SHA). The first apply with
`killswitch_image` null already creates the budget, topic and accounts; the service and subscription come with the image:

```powershell
$sha  = git rev-parse --short HEAD
docker build --platform linux/amd64 -t "$repo/killswitch:$sha" killswitch
docker push "$repo/killswitch:$sha"
docker buildx imagetools inspect "$repo/killswitch:$sha" | Select-String Digest     # sha256:...
$env:TF_VAR_killswitch_image = "$repo/killswitch@sha256:<digest>"
tf plan "-out=tfplan"; tf apply tfplan
```

(UNVERIFIED until the first apply: whether Cloud Billing's publisher account is
`billing-budget-alert@system.gserviceaccount.com` and whether the Pub/Sub service agent needs the token-creator
grant. If the apply refuses a member, check Cloud Billing's budget-notification docs. The first real notification can
take hours: after the drill, check the killswitch logs again once the budget has sent one.)

**How to tell it fired**
- `curl.exe -i "$url/lease"` answers `403` with Google's HTML page (not the broker's JSON 401).
- The killswitch logs (`gcloud run services logs read fleet-killswitch --region us-central1`) show
  `budget reached: public access removed` with the cost and budget.
- `tf plan` shows `google_cloud_run_v2_service_iam_member.public` "to add". That is the switch having fired, and
  the `broker_is_public` check warns too. If you did not intend a reset: stop and investigate first, because any
  apply (even an unrelated one) restores public access.
- An email "fleet kill switch changed the broker's IAM policy" arrives for every SetIamPolicy by the switch.

**Reset**: fix the cause (a flood? check the broker's logs and the bill), raise `budget_usd` if the spend was
legitimate, then `tf apply`: the plan re-adds the `allUsers` binding. If spend is still at the budget, the next
notification (several a day) trips it again.

**Drill** (do this after the first deploy, and after any change to the switch). It makes the broker UNREACHABLE for
a minute or so, so do it when nobody depends on it:

```powershell
gcloud pubsub topics publish fleet-budget --message='{"costAmount": 21, "budgetAmount": 20}'
# wait up to a minute, then:
curl.exe -i "$url/nope"        # a GET: expect 403 (Google's page); the killswitch logs say "public access removed"
                               # (not a bodyless POST: Google answers 411 before any IAM check)
tf plan                        # expect the public binding "to add"
tf apply                       # restores it; the broker answers 404 JSON on /nope again
```

This proves the push, the OIDC token and the IAM edit, not that Cloud Billing can publish to the topic: only a real
notification does (the budget's topic subscription shows deliveries in the console).

**After the apply that makes the kill switch's ingress internal-only, re-run the drill** (above): Pub/Sub push to an
internal-only service in the same project is documented as allowed but UNVERIFIED here. If the push is refused,
revert `ingress` to `INGRESS_TRAFFIC_ALL` (the invoker binding is still the gate).

### Flood alert (Q93)

The same switch also acts on the broker's 4xx alert: more than 5 client errors per second for 5 minutes (a
sustained flood; a worker with a wrong token polls about once a second and does not reach it). Cloud Monitoring
publishes the incident through a Pub/Sub notification channel to the topic `fleet-flood`; its own push
subscription (same pusher account and OIDC) calls the kill switch's `/alert` path. The switch acts only on
`incident.state == "open"` of the policy named in `FLEET_FLOOD_POLICY` (the alert policy's display name, set by
Terraform); anything else is logged and acknowledged. The budget path (`/`) and the alert path never accept each
other's payloads. Reset is the same as above: fix the cause, then `tf apply`.

Monitoring publishes as its notification service agent
(`service-<project number>@gcp-sa-monitoring-notification.iam.gserviceaccount.com`, Google's notification-options
docs, checked 2026-11-26). Monitoring creates that agent with the project's first Pub/Sub channel, so Terraform
creates the channel before the topic grant.

**Drill** (cuts public access, like the budget drill; a fake message, not a real incident). The message needs a
current `started_at` (epoch seconds): the switch ignores an incident more than 1 hour old, or one without a date,
so a redelivered old message can't undo a restore (ADR 0028).

```powershell
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$msg = '{"version":"1.2","incident":{"state":"open","policy_name":"fleet-broker: 4xx request rate","started_at":' + $now + '}}'
gcloud pubsub topics publish fleet-flood --message=$msg
# wait up to a minute: curl.exe -i "$url/nope" answers 403; the logs say "flood alert: public access removed"
# the same with "state":"closed" or another policy_name: logged and ignored, the broker stays reachable
tf plan; tf apply              # restores the public binding
```

## S3 mode (ADR 0025)

The broker leases presigned S3 URLs and signs them with AWS credentials from workload identity federation
(no stored key). The four settings (`FLEET_RESULTS_BUCKET`, `FLEET_AWS_ROLE_ARN`, `FLEET_AWS_AUDIENCE`,
`AWS_REGION`) are set together from `s3_mode` (default true); the bucket and role are read from the AWS stack's
remote state, so this stack needs the AWS login too. The audience is `aws_federation_audience` and must equal the
AWS stack's `federation_audience` (a test compares the defaults).

**Apply order**
1. The AWS stack first (`infra/aws/fleet`; done).
2. Build and push a new broker image from `main` (steps 7: it now includes boto3), and note its digest.
3. This stack: `$env:TF_VAR_broker_image = "$repo/broker@sha256:<digest>"`, then `tf plan` / `tf apply` as in step 8.

**First-federation check** (broker logs: `gcloud run services logs read fleet-broker --region us-central1`)
- A revision that starts is a good sign (partial config is a startup error), but credentials are fetched lazily.
- Enqueue an open job and lease it with the worker token: the response must carry `input_url`, an https URL on
  the bucket's host.
- A failure shows as `AccessDenied` on `AssumeRoleWithWebIdentity` in the logs and a 5xx on `/lease`: the role's
  trust policy disagrees with the token (audience, or the service account's unique ID). Check the audience first.

**Rollback**: `tf apply -var s3_mode=false` removes all four settings together (and skips the AWS state read). The
broker is back to its previous mode; workers must not set `FLEET_RESULTS_HOST` against it.

**Workers** need `FLEET_RESULTS_HOST` = the bucket's virtual-hosted host, `<bucket>.s3.amazonaws.com` in us-east-1:

```powershell
$bucket = terraform -chdir=infra/aws/fleet output -raw results_bucket
$env:FLEET_RESULTS_HOST = "$bucket.s3.amazonaws.com"
```

## Grafana Cloud export (ADR 0027)

The broker's metrics, logs and traces go to Grafana Cloud Free over OTLP/HTTP; the local LGTM stack stays for
development. **Platform metrics** (Cloud Run request counts and latency, Cloud SQL CPU and disk) stay in the
Google Cloud console under Monitoring and are not exported.

**Why a scheduler.** Cloud Run bills request-based: CPU only while a request runs, so the SDK's background exporter
starves between requests. Cloud Scheduler calls `POST /telemetry/flush` once a minute with an OIDC ID token of the
service account `fleet-scheduler` (audience = the fixed custom audience `fleet-telemetry-flush`); the broker verifies the signature, audience, email
and `email_verified`, collects the gauges once and force-flushes metrics, traces and logs (10 s cap). No admin token
is stored in Scheduler. **Cost:** 43,200 requests a month (one a minute) against Cloud Run's 2M free requests, and
Scheduler's 3 free jobs (this is one). The broker is not kept warm; the flush wakes it, which is the point.

**One write-only token per source** (Grafana console, Administration, Cloud access policies: scopes
`metrics:write`, `logs:write`, `traces:write`, expiry 90 days): `fleet-broker`, `pc-alloy`, `pc-worker`. Basic auth:
user = the stack's OTLP instance ID, password = the token. Vault entries (prompted, never in chat):

```powershell
Set-Secret -Vault fleet -Name FLEET_GRAFANA_OTLP_URL           # the OTLP gateway base URL ending in /otlp
Set-Secret -Vault fleet -Name FLEET_GRAFANA_INSTANCE_ID        # the numeric OTLP instance ID
Set-Secret -Vault fleet -Name FLEET_GRAFANA_TOKEN_BROKER
Set-Secret -Vault fleet -Name FLEET_GRAFANA_TOKEN_PC_ALLOY     # see scripts/setup-alloy.ps1
Set-Secret -Vault fleet -Name FLEET_GRAFANA_TOKEN_PC_WORKER    # see scripts/grafana-env.ps1
Set-Secret -Vault fleet -Name TF_VAR_grafana_otlp_endpoint     # the same URL as FLEET_GRAFANA_OTLP_URL
Set-Secret -Vault fleet -Name TF_VAR_grafana_instance_id       # the same ID as FLEET_GRAFANA_INSTANCE_ID
```

**Turn it on** (the secret container always exists; the broker reads `latest` at start, so add the version FIRST):

```powershell
$add = "import os,shutil,subprocess,sys; subprocess.run([shutil.which('gcloud'),'secrets','versions','add',sys.argv[2],'--data-file=-'],input=os.environ[sys.argv[1]].encode(),check=True)"
../../../scripts/with-secrets.ps1 -Names FLEET_GRAFANA_TOKEN_BROKER -- python -c $add FLEET_GRAFANA_TOKEN_BROKER fleet-grafana-token-broker
# check the stored bytes as in step 4 (no trailing newline), then:
tf apply        # the wrapper already sets grafana_export=true (and worker_token_registry=true); review the plan first
```

(Python hands the exact bytes to gcloud, as in step 4: no `\r\n`.) With `grafana_export = false` (the default) the broker's
environment has none of the Grafana settings, the job does not exist, and the two `TF_VAR_grafana_*` names are not
needed. With it true and either value missing, the plan fails with a clear message.

**What the plan shows.** The OTLP endpoint and the instance ID are identifiers, not secrets, so Terraform stores them
in two Secret Manager secrets WITH their versions (`fleet-grafana-otlp-endpoint`, `fleet-grafana-instance-id`; the values
sit in the private state) and the broker reads them as secret references pinned to those versions. That keeps one
sensitive value from turning the whole `env` set into "(sensitive value)": the plan shows every env name, the
non-sensitive values and the secret references, and only the two `google_secret_manager_secret_version` resources show
`secret_data` as (sensitive). Still one apply. A changed endpoint or ID makes a new version and so a new revision.
The broker reads `os.environ`, so it does not care how Cloud Run fills the variable.

**Verify:** `gcloud scheduler jobs run fleet-telemetry-flush --location us-central1`, then
`gcloud run services logs read fleet-broker --region us-central1` (a flush is a `POST /telemetry/flush` with 204) and
Grafana Explore for `service_name="fleet-broker"`. The deployer needs Cloud Scheduler Admin and Service Account
User on `fleet-scheduler`. The Scheduler service agent needs no `tokenCreator` grant: it gets
`roles/cloudscheduler.serviceAgent` automatically when the API is enabled, and that role can mint tokens for
same-project service accounts. **UNVERIFIED until the first apply:** that Grafana's gateway accepts the exporter's
gzip/protobuf bodies on the free tier, and that Cloud Run accepts the `fleet-telemetry-flush` custom audience as
written (the provider validates the field; the token path itself has not run).

**IAM and the kill switch.** `fleet-scheduler` holds `roles/run.invoker` on the broker service as its own additive
member (`scheduler_invokes`), so flushes still work while the kill switch has removed `allUsers`: the telemetry that
explains an incident keeps flowing, at 43,200 calls a month. The switch rewrites the policy read-modify-write and drops
only `allUsers` (a test in `killswitch/tests` pins that other members stay), and this stack has no authoritative IAM
binding or policy on the service, so an apply neither removes the scheduler's member nor fights the switch. Note that a
switch that has fired still shows only `public` "to add" in a plan.

### Rotating the Grafana tokens (90-day expiry, one per source)

Put the expiry date in the vault entry's metadata or your calendar; a token that expires silently looks like "no data".
In every case: create the NEW token first, switch the consumer, then delete the old token in the console.
- **Broker** (`FLEET_GRAFANA_TOKEN_BROKER`): Grafana console, add a token to the `fleet-broker` policy; `Set-Secret -Vault
  fleet -Name FLEET_GRAFANA_TOKEN_BROKER` (prompts); add the Secret Manager version with the command above; start a
  new revision (this secret is still read at `latest`, so roll it: `gcloud run services update fleet-broker --region
  us-central1 --update-env-vars "ROLLED_AT=$((Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ'))"`, a bare
  update being refused; then plan and apply with `scripts/tf-fleet.ps1` to remove `ROLLED_AT` and gcloud's `client`
  fields, the drift this roll leaves, ADR 0045); then delete the old token in the
  console and disable and destroy the old secret version.
- **Alloy on the PC** (`FLEET_GRAFANA_TOKEN_PC_ALLOY`): new token on the `pc-alloy` policy; `Set-Secret`; run
  `scripts/setup-alloy.ps1` again (it rewrites the ACL-protected token file and restarts the service); delete the old token.
- **Worker** (`FLEET_GRAFANA_TOKEN_PC_WORKER`): new token on the `pc-worker` policy; `Set-Secret`; the next process
  started through `scripts/grafana-env.ps1` uses it; delete the old token.

## 10. Teardown

Deletion protection is on at four levels. Set `deletion_protection = false` on the instance AND
`deletion_protection_enabled = false` in its `settings`, `deletion_protection = false` on the Cloud Run
service, and `deletion_protection = false` on `fleet-job` (`job.tf`); plan it with `tf-fleet.ps1 plan -out=tfplan`,
review it, then `tf-fleet.ps1 apply tfplan` (the wrapper refuses an apply without a saved plan); then `tf destroy` (the wrapper refuses `-auto-approve`, so Terraform's yes prompt always shows). The APIs are left enabled (`disable_on_destroy = false`).
Stopping the instance instead (`gcloud sql instances patch fleet --activation-policy=NEVER`) stops compute charges
but keeps the disk (about $1.70/month).

The existing console budget (if any) is not in this stack; it is imported later (as with AWS). The kill switch's own
budget is (see "Kill switch").
