# Run pass 1 from fleet-review: one button, no AWS login, no vault password

**Status:** design for review (2026-12-04). ADR: [0069](../../adr/0069-runner-broker-signed-admin-transfers.md) (Proposed).
**Builds on:** ADR 0025 (presigned URLs, workers hold no cloud keys), 0026 (claimability), 0046 (fleet-review),
0052 (chapter to pass 1 shots, enqueue, results), 0057 (fleet-dash is read-only), Q6 2026-12-03 (read secrets live
from Secret Manager instead of vault copies).

## 1. Why

Sending one scene to pass 1 today takes a vault password, an `aws login` that expires within hours, a bucket name
that is not a secret but lived nowhere handy, and three commands with long arguments (runbook "From confirmed
borders to pass 1 results"). Chapter 1 has dozens of scenes. The maintainer asked for it to be one action.

**Success:** on a confirmed scene's page, one press of **Run pass 1** cuts the shots, uploads and enqueues them,
shows progress, and fetches the results, with only a gcloud login on the PC (which already exists for Terraform)
and no AWS login, vault password, bucket name or command line.

## 2. What changes

| Part | Change |
|---|---|
| Broker | Two admin-only routes: `POST /inputs/upload-urls`, `POST /results/download-urls` (section 3) |
| AWS IAM | The broker role gains `s3:PutObject` on `inputs/open/*` and `inputs/footage/*` (section 4) |
| `fleet-enqueue` | `--via-broker`: uploads through broker-signed PUT URLs instead of the caller's AWS login |
| `fleet-results fetch` | `--via-broker`: job states and signed GET URLs from the broker instead of the caller's S3 reads |
| fleet-review | A per-job-type step runner, the **Run pass 1** panel on the scene page, a pass 1 dot per scene in the chapter view (section 5) |
| Secrets | fleet-review reads `fleet-admin-token` from Google Secret Manager for each run (section 6) |

The CLIs keep their current modes; `--via-broker` is added beside them. Every runner step is a subprocess of a CLI
that can still be run by hand.

## 3. Broker routes

Both use the existing admin bearer check (`app.py`, `admin` dependency). Worker and viewer tokens get 403. Both are
job-type neutral: nothing in them names shots, scenes or pass 1.

**`POST /inputs/upload-urls`**
- Body: `{data_class, items: [{sha256, size}]}`; 1 to 100 items; `sha256` 64 lowercase hex; `size` 1 to 200 MB
  (`MAX_FOOTAGE_BYTES`, ADR 0039, moved where both the route and `fleet-enqueue` read it). An unknown data class, a
  bad item or more than 100 items: 400. A body that is not this shape: 422. 100 items is about 10 KB, inside the
  broker's 16 KB body limit (`MAX_BODY_BYTES`), which stays.
- Answer: `{items: [{sha256, url, headers}]}` in the body's order. Each URL is `s3.put_url` on
  `inputs/<data class>/<sha256>`: signed for that exact length, that SHA-256 and `If-None-Match: *`, valid 300 s
  (`PUT_SECONDS`). `headers` are the signed headers the uploader must send.
- No S3 call is made to answer (signing is local), so the route costs no S3 request.

**`POST /results/download-urls`**
- Body: `{job_ids: [...], sign: bool}`; 1 to 100 ids; `sign` defaults to true.
- Answer: `{jobs: [{job_id, state, attempts, url?}]}`; `state` is the broker's job state (queued, leased, done,
  dead, cancelled); an unknown id gives `state: "unknown"`. `url` is present only when `sign` is true and the job is
  done: a GET URL on `results/<data class>/<result key>`, valid 600 s (`GET_SECONDS`).
- Pending comes from the job state, never from S3: the broker role has no `s3:ListBucket`, so a missing object
  answers 403, which would look like an access error.

## 4. IAM

`infra/aws/fleet/broker_role.tf`: the broker's write statement grows from `results/open/*`, `results/footage/*` to
also `inputs/open/*`, `inputs/footage/*`. Nothing else: no `ListBucket`, no `DeleteObject`, no new principal. The
`inputs/footage/` 14-day expiry stays. Run infra-reviewer, show the plan, apply only after the maintainer approves.

What this widens: anyone holding the admin token can now place objects under `inputs/` without an AWS login. The
admin token can already create jobs and cancel them; an input is inert until a job names its hash, and its key is
its own hash, so it cannot overwrite another input.

## 5. fleet-review: the runner and the panel

**Runner (job-type neutral).** `review/src/fleet_review/runner.py` runs a list of steps per job type. A step is a
name and a command built from the scene and `runner.json`; it runs as a subprocess, its exit code decides, and its
last output lines are kept for the panel (no game text: the CLIs print counts and ids). Job types are entries in one
table:

```
pass1:  prepare = fleet-segment shots --scene S   → enqueue --via-broker → wait → fetch --via-broker
```

Only pass 1 is wired now. A later job type adds a prepare step and an entry (section 8).

- **One run per scene**: a second press, or a second tab, gets "already running". Runs live in the server process;
  after a restart, press Run again (every step is rerun-safe: shots reuse clips, enqueue merges by job id, fetch
  keeps what it has).
- **A failed step stops the run** and shows its message; the steps after it stay grey.
- **Wait** polls `POST /results/download-urls` with `sign: false` every 15 s for the scene's job ids (from
  `pass1-jobs.json`), until every job is done or dead. 43 jobs is one call per poll.
- **`<data>/review/runner.json`**: `{"pass1": {"model": "qwen3-vl:8b-instruct", "prompt_version": "pass1-v2",
  "data_class": "footage"}, "broker_url": "..."}`. Missing file: those defaults, and the broker URL from
  `FLEET_BROKER_URL`. Unknown keys: a clear error.

**Panel** (scene page, under the border review; only for confirmed scenes):

```
Pass 1   [ Run pass 1 ]   qwen3-vl:8b-instruct · pass1-v2
 ✓ Cut shots     43 shots
 ✓ Signed in     Secret Manager
 ✓ Enqueued      43 jobs · 43 uploaded · 0 already there
 ● Running       31 done · 2 leased · 10 queued · 0 dead
 ○ Fetch
 ⚠ Nothing leased for 5 min: is a footage worker running?
```

- Dead jobs list their id, attempts and a **Requeue** button (the existing `POST /jobs/{id}/requeue`).
- On success: "43 of 43 fetched" and a link to the results.
- The page polls fleet-review's own `GET /api/run/{scene}` (no token in the browser); POSTs carry the page's
  existing session token.
- **Chapter view:** a pass 1 dot per scene: none, running, done, failed.

## 6. The admin token

At the start of each run fleet-review calls `gcloud secrets versions access latest --secret fleet-admin-token`
(the project from `gcloud config`, or `runner.json`'s `gcp_project`). The token goes only into the child process's
environment (`FLEET_ADMIN_TOKEN`); it is never logged, written, sent to the browser or kept after the run.

| Failure | The panel says |
|---|---|
| gcloud not installed | "Install the Google Cloud CLI" |
| gcloud login expired | "Run `gcloud auth login`, then press Run again" |
| Permission denied on the secret | "Your account needs Secret Manager Secret Accessor on fleet-admin-token" |
| Broker unreachable or 429 | The CLI's retries, then its message |
| S3 checksum mismatch on a PUT | That clip's error; the run stops; nothing recorded for the clip |

## 7. Testing

Every behaviour change has a test that fails without it; `scripts/mutate.py` on the done-only rule, the item cap
and the per-scene lock.

| Layer | Pinned |
|---|---|
| Broker routes | worker and viewer tokens 403; 101 items 400; bad hash or size 400; unknown data class 400; PUT signed with length, checksum and if-none-match (stub S3 client, as `/upload-url`'s tests); a URL only for done jobs; `sign: false` gives none; unknown id → `unknown` |
| `fleet-enqueue --via-broker` | URLs requested per chunk just before upload; 412 counts as already there; checksum error stops and records nothing; `pass1-jobs.json` identical to the S3 path's |
| `fleet-results fetch --via-broker` | the existing fetch tests run against both paths; pending from state, not from a 403 |
| Runner | order; a failure stops the rest; one run per scene; gcloud failure messages; a planted marker token appears in no log, page, API answer or file |
| Live | after the IAM apply: ch1-s007 end to end on the real broker and the laptop worker |

## 8. Other job types (Blender rendering as the worked example)

The fleet already separates **transport** (broker, S3, leases, claimability) from **work** (a runner in the worker
that declares the prompt versions it implements). A new job type touches four places, none of them the broker:

| Piece | Pass 1 today | Blender render |
|---|---|---|
| Input | one clip, `inputs/<class>/<sha256>` | the `.blend` file (packed textures), plus a small JSON naming the frame; or one input per frame range |
| Job's `model` / `prompt_version` | `qwen3-vl:8b-instruct` / `pass1-v2` | `blender-4.2` / `render-v1` (the version of the render settings) |
| Worker runner | Ollama call → JSON | `blender -b file.blend -f N` → PNG bytes |
| Who can take it | footage: the maintainer's machines | `open` if the scene is the maintainer's own work: volunteers with a GPU too |
| Result | JSON, KBs | a PNG per frame: 1080p ≈ 2–6 MB, under the 10 MB result cap; 4K needs one job per tile or a raised cap |
| fleet-review prepare step | cut shots | pack the `.blend`, write one job row per frame |

- **Claimability** (ADR 0026) already routes it: a worker declares `models: [blender-4.2]`, `capabilities:
  [render-v1]` and only such workers lease render jobs; `fleet.jobs.unclaimable` alerts when none are polling.
- **Content addressing still pays:** the same `.blend` for 240 frames is one upload; the result key (input hash +
  model + version + frame) makes re-renders of unchanged frames free.
- **Napkin math:** a 240-frame 1080p shot at ~30 s/frame on one GPU is 2 h; on 4 workers 30 min. Results ≈ 240 × 4 MB
  ≈ 1 GB per shot: S3 storage about $0.02/month, downloads to the PC fit AWS's 100 GB a month of free data transfer out.
- **What it would need that pass 1 does not:** a Blender worker image (Docker, GPU), a result cap or tiling decision
  for large frames, and an ADR for the new job type. Not built in this spec.

## 9. Making the whole fleet easy to drive (direction, not built here)

fleet-review is the **cockpit** (it acts, on this PC, with the maintainer's logins); fleet-dash is the **window**
(read-only, live, shareable). Keeping that split is what lets the dashboard be public.

| Annoyance today | Where it goes |
|---|---|
| Three commands per scene | This spec: one button per scene |
| Twenty scenes per chapter | Next: **Run all confirmed** on the chapter view, queuing scenes one after another |
| Remembering to start a worker | The panel's "nothing leased" hint now; later fleet-dash shows live workers per data class |
| Watching a terminal | fleet-dash's batch page (ADR 0057) already shows live progress; a phone notification (ntfy, free) when a batch finishes or a job dies |
| Starting fleet-review by hand | A `fleet` launcher: starts fleet-review on a fixed port and opens the browser |
| Many review queues | fleet-review's queue already ranks reasons; the runner adds "pass 1 not run" for confirmed scenes |

## 10. Out of scope

Run all confirmed; pass 2's runner entry (after Task 8 and ADR 0068); Blender; notifications; the launcher;
starting workers from fleet-review (ADR 0063: the PC worker stays off unless asked).
