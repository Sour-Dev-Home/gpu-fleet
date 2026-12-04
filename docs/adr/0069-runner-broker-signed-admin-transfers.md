# 0069. Run jobs from fleet-review: broker-signed admin transfers, the admin token read live, a per-job-type runner

**Status:** Proposed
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
- **`--via-broker`** on `fleet-enqueue` and `fleet-results fetch`; the AWS-login modes stay.
- **fleet-review reads the admin token from Secret Manager per run** with the maintainer's gcloud login and passes it
  only to the child process. It is never logged, written or sent to the browser.
- **A runner of steps per job type** in fleet-review, each step a subprocess of an existing CLI; only pass 1 is
  wired. Progress comes from the admin route, so the admin token never gains the viewer role (0057's wall).

## Consequences
- The PC needs only a gcloud login; no AWS login, vault password or bucket name to send footage to pass 1.
- A new job type (pass 2, rendering) reuses the routes and adds a prepare step and a worker runner.
- Holding the admin token now also allows placing objects under `inputs/`. They are inert until a job names them
  and keyed by their own hash, so they cannot replace another input; `inputs/footage/` still expires in 14 days.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Broker-signed PUT/GET URLs for the admin | Keep the personal `aws login` | The broker role writes `inputs/` too (wider blast radius of a stolen broker role) | A second human operator needs uploads (then per-person roles) |
| Bytes go straight to S3 | Stream uploads through the broker | Nothing material; streaming would pay Cloud Run CPU per MB and hit its 32 MB request cap | Never |
| Admin token read live from Secret Manager | The local vault copy | Each run needs a valid gcloud login and network to Google | gcloud logins prove more annoying than the vault password |
| Job state from the admin route | Give the admin token the viewer role for `/batches` | A second way to read progress | The two progress shapes drift |
| Subprocesses of the existing CLIs | New in-process code paths | Process start-up per step (about a second) and parsing printed counts | A step needs live per-item progress |
| One runner, only pass 1 wired | A pass-1-only panel | About an hour of generality now | Never: pass 2 is next |
| Runs held in fleet-review's memory | A persisted run queue | A restart loses the live view (Run again resumes, every step is rerun-safe) | Run all confirmed lands |

## Alternatives considered
- **Putting the button in fleet-dash:** rejected; fleet-dash is read-only by design (0057) and serves a public
  snapshot. It would need the admin token.
- **A long-lived AWS access key on the PC:** rejected; 0025 keeps humans and workers off stored cloud keys.
