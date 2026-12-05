# 0069. Run jobs from fleet-review: broker-signed admin transfers, the admin token read live, a per-job-type runner

**Status:** Accepted (maintainer, 2026-12-04)
**Date:** 2026-12-04
**Builds on:** [0025](0025-presigned-urls-and-aws-federation.md), [0026](0026-telemetry-signals.md),
[0052](0052-chapter-to-pass1-shots-enqueue-results.md), [0057](0057-fleet-dash-live-page-and-snapshot.md). Spec:
`docs/superpowers/specs/2026-12-04-runner-design.md`.

## Context
Sending a scene to pass 1 takes a vault password, an `aws login` that expires within hours, a bucket name and three
commands. The maintainer asked for one button. Workers already move bytes only through broker-signed URLs (0025);
the maintainer's own uploads and fetches still use a personal AWS login. The admin token already lives in Google
Secret Manager (`fleet-admin-token`, read by Cloud Run).

## Decision
- **Two admin-only broker routes**, job-type neutral: `POST /inputs/upload-urls` (PUT URLs signed for exact size,
  SHA-256 and if-none-match, 1–100 items) and `POST /results/download-urls` (each job's state, and a GET URL only
  for done jobs; `sign: false` for polling). Pending comes from the broker's job state, not S3.
- **IAM:** the broker role gains `s3:PutObject` on `inputs/open/*` and `inputs/footage/*`; nothing else.
  Two statements in the results bucket policy enforce what the app signs: a `PutObject` under `inputs/*` or
  `results/*` without `If-None-Match` is refused (the bucket is unversioned, so an overwrite is unrecoverable), and so
  is any non-STANDARD storage class; the bucket policy refuses unconditional and non-STANDARD writes for everyone.
  `fleet-enqueue` therefore sends `If-None-Match: *` and treats a 412 as "already there".
  `scripts/probe-presign.py` checks both after apply.
- **Footage inputs are refreshed by delete, then re-upload.** `inputs/footage/` expires 14 days after a write, and a
  conditional PUT keeps an old object's clock, so a footage input enqueued again on day 13 could vanish on day 14.
  In `POST /inputs/upload-urls`, per footage item, the broker HEADs the key: absent, sign; written under
  `FOOTAGE_REFRESH_DAYS = 7` days ago (half the expiry, so a job enqueued now has at least 7 days), answer
  `{"sha256", "present": true}` with no URL and the client skips the upload; older, `DeleteObject` then sign, and
  the new PUT starts a fresh 14-day clock. `open` inputs never expire and are signed as before (a 412 means already
  there). A HEAD or delete failure is a 503 `storage_unavailable`, never a URL signed on a guess. The role gains
  `s3:DeleteObject` on `inputs/footage/*` only; it already has `s3:ListBucket`, so a missing key HEADs as 404.
  **Race:** a worker downloading in the gap between the delete and the re-upload gets a 404 and the job retries
  (lease expiry). Accepted: both happen only when the maintainer re-enqueues footage older than 7 days.
  **A signed URL that is never used** (the client crashes, the PUT fails, or an admin-token holder asks on
  purpose) leaves that footage input deleted until it is enqueued again: the delete happens at signing, and a
  caller names a key by hash without proving it holds the bytes. Two concurrent requests for one stale key can
  likewise delete the first one's fresh upload. Bounded: admin token only, footage older than 7 days (gone by day
  14 anyway), no content can be swapped (the PUT is signed for size, SHA-256 and If-None-Match), and enqueuing
  again restores it. The `--via-broker` client retries a failed footage PUT and reports one that still fails. An
  object whose age S3 does not report is treated as fresh, never deleted.
- **`--via-broker`** on `fleet-enqueue` and `fleet-results fetch`; the AWS-login modes stay.
- **fleet-review reads the admin token from Secret Manager per run** with the maintainer's gcloud login and passes it
  only to the child process. It is never logged, written or sent to the browser.
- **A job-type contract**: a type supplies its model, prompt version, data class, a prepare command (scope in,
  manifest out) and its file names; enqueue, wait, fetch, the panel and the chapter-view dots are shared. The
  generic manifest needs only `id file sha256`; pass 1 is the first adapter and keeps `manifest.tsv`,
  `pass1-jobs.json` and `pass1/<shot>-<piece>.json`. Job types are registered in code, not config, so
  `runner.json` cannot name a program to run.
- **A runner** runs a type's steps as subprocesses of the CLIs; only pass 1 is wired. Progress comes from the admin
  route, so the admin token never gains the viewer role (0057's wall).

## Consequences
- The PC needs only a gcloud login; no AWS login, vault password or bucket name to send footage to pass 1.
- A new job type touches three places: a prepare command, a worker runner, one entry in `runner.py`'s job-type table (code, so it is reviewed).
- Holding the admin token now also allows placing objects under `inputs/`. They are inert until a job names them
  and keyed by their own hash, so they cannot replace another input; `inputs/footage/` still expires 14 days after the
  write, and re-enqueuing restarts that clock only through the delete and re-upload above.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Broker-signed PUT/GET URLs for the admin | Keep the personal `aws login` | The broker role writes `inputs/` too (wider blast radius of a stolen broker role) | A second human operator needs uploads (then per-person roles) |
| Bytes go straight to S3 | Stream uploads through the broker | Nothing material; streaming would pay Cloud Run CPU per MB and hit its 32 MB request cap | Never |
| Admin token read live from Secret Manager | The local vault copy | Each run needs a valid gcloud login and network to Google | gcloud logins prove more annoying than the vault password |
| Job state from the admin route | Give the admin token the viewer role for `/batches` | A second way to read progress | The two progress shapes drift |
| No rate limit on the admin routes | A per-token request or byte cap | One call can sign up to 100 x 200 MB uploads; budgets only alert, they do not stop spend. Accepted: the admin token can already enqueue jobs | The admin token is shared with anyone else |
| `inputs/open/` never expires | A lifecycle rule on open inputs (footage expires after 14 days) | Open inputs accumulate and are billed forever | Open inputs pass a few GB |
| Bucket policy refuses unconditional and non-STANDARD writes for everyone | A Deny in the broker role's policy only | The maintainer's own uploads are conditional too: `fleet-enqueue` sends `If-None-Match: *` and treats 412 and 409 as already there | A legitimate flow needs an overwrite (then a new key or a scoped exception) |
| Delete a stale footage input (older than 7 days) before re-upload | Allow footage overwrites (B); CopyObject refresh (a PutObject, refused by the conditional-write rule) | One HEAD per footage item, a narrow `s3:DeleteObject` on `inputs/footage/*`, and a gap between delete and re-upload where a worker's download 404s and the job retries; an unused URL (crash, failed PUT, or an admin-token holder on purpose) leaves the input deleted until the next enqueue | Footage is re-enqueued often enough that the HEAD cost or the gap matters |
| Subprocesses of the existing CLIs | New in-process code paths | Process start-up per step (about a second) and parsing printed counts | A step needs live per-item progress |
| A job-type contract with pass 1 as its first adapter | A pass-1-only panel, enqueue and fetch | About half a day of generality now, and a preset layer between pass 1's names and the generic ones | Never: pass 2 is next |
| Job types registered in code | Job types fully in `runner.json` | A new type needs a code change and review | Never: config that names programs to run is a code-execution path |
| Runs held in fleet-review's memory | A persisted run queue | A restart loses the live view (Run again resumes, every step is rerun-safe) | Run all confirmed lands |

## Alternatives considered
- **Putting the button in fleet-dash:** rejected; fleet-dash is read-only by design (0057) and serves a public
  snapshot. It would need the admin token.
- **A long-lived AWS access key on the PC:** rejected; 0025 keeps humans and workers off stored cloud keys.
