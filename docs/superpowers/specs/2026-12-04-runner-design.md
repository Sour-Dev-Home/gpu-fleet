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
| `fleet-enqueue` | `--via-broker`: uploads through broker-signed PUT URLs instead of the caller's AWS login; reads the generic manifest (section 5) |
| `fleet-results fetch` | `--via-broker`: job states and signed GET URLs from the broker instead of the caller's S3 reads; writes the generic result layout |
| fleet-review | The job-type contract and a step runner over it, one panel rendered from the step table, a dot per scene and job type in the chapter view; pass 1 is the first adapter (section 5) |
| Secrets | fleet-review reads `fleet-admin-token` from Google Secret Manager for each run (section 6) |

The CLIs keep their current modes; `--via-broker` is added beside them. Every runner step is a subprocess of a CLI
that can still be run by hand.

## 3. Broker routes

Both use the existing admin bearer check (`app.py`, `admin` dependency). Worker and viewer tokens get 401 (the admin check's answer for any other token, `app.py:169`). Both are
job-type neutral: nothing in them names shots, scenes or pass 1.

**`POST /inputs/upload-urls`**
- Body: `{data_class, items: [{sha256, size}]}`; 1 to 100 items; `sha256` 64 lowercase hex; `size` 1 to 200 MB
  (`MAX_FOOTAGE_BYTES`, ADR 0039, moved where both the route and `fleet-enqueue` read it). An unknown data class, a
  bad item or more than 100 items: 400. A body that is not this shape: 422. 100 items is about 10 KB, inside the
  broker's 16 KB body limit (`MAX_BODY_BYTES`), which stays. (`results/download-urls` with 100 job ids of the full
  200 characters exceeds that limit and gets 413; the runner asks in chunks small enough.)
- Answer: `{items: [{sha256, url, headers}]}` in the body's order. Each URL is `s3.put_url` on
  `inputs/<data class>/<sha256>`: signed for that exact length, that SHA-256 and `If-None-Match: *`, valid 300 s
  (`PUT_SECONDS`). `headers` are the signed headers the uploader must send.
- No S3 call is made to answer (signing is local), so the route costs no S3 request.

**`POST /results/download-urls`**
- Body: `{job_ids: [...], sign: bool}`; 1 to 100 ids; `sign` defaults to true.
- Answer: `{jobs: [{job_id, state, attempts, url?}]}`; `state` is the broker's job state (queued, leased, done,
  dead, cancelled); an unknown id gives `state: "unknown"`. `url` is present only when `sign` is true and the job is
  done: a GET URL on `results/<data class>/<result key>`, valid 600 s (`GET_SECONDS`).
- Pending comes from the job state, never from S3: the broker's record is authoritative (a result is checked by
  `/complete` before a job is done) and it saves an S3 request per job per poll.

## 4. IAM

`infra/aws/fleet/broker_role.tf`: the broker's write statement grows from `results/open/*`, `results/footage/*` to
also `inputs/open/*`, `inputs/footage/*`. Nothing else: no new `ListBucket` (the existing `ListForHonest404` stays), no `DeleteObject`, no new principal. The
`inputs/footage/` 14-day expiry stays. Run infra-reviewer, show the plan, apply only after the maintainer approves.

What this widens: anyone holding the admin token can now place objects under `inputs/` without an AWS login. The
admin token can already create jobs and cancel them; an input is inert until a job names its hash, and its key is
its own hash, so it cannot overwrite another input.

## 5. The job-type contract, the runner and the panel

**The contract.** A job type supplies only what is specific to it; everything else is shared and written once.

| A job type provides | Shared, written once |
|---|---|
| `name`, `model`, `prompt_version`, `data_class` (in `runner.json`; the class only among those the type allows in code) | enqueue (upload, `POST /jobs`, the record) |
| a **prepare** command: scope (a scene) in, a manifest out | wait (job states, dead-job requeue) |
| its file names: manifest, record, result folder (defaults below) | fetch (states, signed GETs, result checks, the layout) |
| a worker runner for its prompt versions (worker package) | the panel, the chapter-view dots, the queue reason "not run" |

- **Generic manifest** (`<scope>/<type>.manifest.tsv`): required columns `id file sha256`, in any order; other columns
  belong to the job type and transport ignores them. `id` is unique in the file and safe as a file name.
- **Record** (`<scope>/<type>-jobs.json`): job id, result key and data class per manifest `id`, merged by job id.
- **Results** (`<scope>/<type>/<id>.json`); only files for the current manifest's ids stay (today's pass 1 rule).
- **Pass 1 is the first adapter** and keeps its existing names, so no data or test moves: manifest `manifest.tsv`
  (its `id` is `<shot>-<piece>`, derived from the existing columns), record `pass1-jobs.json`, results
  `pass1/<shot>-<piece>.json`. `fleet-enqueue --manifest` and `fleet-results fetch` learn the generic form; the pass 1
  form becomes a named preset of it.
- **Adding a job type touches three places:** a prepare command, a worker runner, and one entry in `runner.py`'s job-type table (its model and prompt version then live in `runner.json`). No
  change to the broker, enqueue, fetch, the panel or the chapter view.

**Runner.** `review/src/fleet_review/runner.py` runs a job type's steps for a scope. A step is a name and a command
built from the scope and the type's entry; it runs as a subprocess, its exit code decides, and its last output lines
are kept for the panel (no game text: the CLIs print counts and ids). Steps per type:
`prepare → enqueue --via-broker → wait → fetch --via-broker`. Only pass 1 (`prepare = fleet-segment shots --scene S`)
is wired now.

- **One run per scene**: a second press, or a second tab, gets "already running". Runs live in the server process;
  after a restart, press Run again (every step is rerun-safe: shots reuse clips, enqueue merges by job id, fetch
  keeps what it has).
- **A failed step stops the run** and shows its message; the steps after it stay grey.
- **Wait** polls `POST /results/download-urls` with `sign: false` every 15 s for the scene's job ids (from
  `pass1-jobs.json`), until every job is done or dead. 43 jobs is one call per poll.
- **`<data>/review/runner.json`**: `{"gcp_project": "...", "types": {"pass1": {"model": "qwen3-vl:8b-instruct",
  "prompt_version": "pass1-v2"}}}`. Missing file: those defaults. Unknown keys: a clear error. The prepare command
  and file names are code, not config: a job type is registered in `runner.py`'s table, so `runner.json` cannot
  name an arbitrary program to run.
  - The broker URL, where the admin token is sent, comes from `FLEET_BROKER_URL` only (final review M6). A
    `broker_url` key is refused with a message saying so: the file sits in the footage folder.
  - A type's allowed data classes are fixed in code (pass 1: `footage` only). Config may pick among them and never
    lower a type's data class (final review I1): an `open` job goes to volunteers, and its input never expires.
  - On-disk "done" after a restart counts a scene's results only when the configured model and prompt version
    made them (final review M7).

**Panel**, rendered from the type's step table (one component for every job type; scene page, under the border
review; only for confirmed scenes). Pass 1 as an example:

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
- **Chapter view:** a dot per scene and job type: none, running, done, failed.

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
| Broker routes | worker and viewer tokens 401; 101 items 400; bad hash or size 400; unknown data class 400; PUT signed with length, checksum and if-none-match (stub S3 client, as `/upload-url`'s tests); a URL only for done jobs; `sign: false` gives none; unknown id → `unknown` |
| `fleet-enqueue --via-broker` | URLs requested per chunk just before upload; 412 counts as already there; checksum error stops and records nothing; `pass1-jobs.json` identical to the S3 path's |
| `fleet-results fetch --via-broker` | the existing fetch tests run against both paths; pending from job state, not from S3 |
| Contract | a manifest missing `id`, `file` or `sha256`, or with a repeated or unsafe `id`: a clear error; extra columns ignored; the pass 1 preset reads today's `manifest.tsv` and writes today's names byte-for-byte (existing tests unchanged); a test-only second job type with its own names runs through enqueue, wait, fetch and the panel with no type-specific code |
| Runner | order; a failure stops the rest; one run per scene and type; gcloud failure messages; a planted marker token appears in no log, page, API answer or file |
| Live | after the IAM apply: first one `open` clip by hand (data class `open`, a clip you may share; the urllib PUT and GET have never run against real S3), then ch1-s007 (footage) from the panel, end to end on the real broker and the laptop worker (runbook, "Running pass 1 from fleet-review") |

## 8. Extensibility check

The design is judged by how many places a new job type touches. With the contract (section 5): a prepare command, a
worker runner, and one entry in `runner.py`'s job-type table. Every layer below is already type-neutral:

| Layer | Why a new type needs no change there |
|---|---|
| Broker and its two new routes | a job is (input hash, model, prompt version, data class); nothing names shots or scenes |
| Routing | claimability (ADR 0026) matches a job to workers declaring its model and prompt version |
| Storage | inputs and results are content-addressed: dedup and safe retries for every type |
| Worker | runners register by the prompt versions they implement (`loop.py`); the loop does not change |
| fleet-review | enqueue, wait, fetch, the panel and the chapter dots run from the contract |

Limits a future type may meet, each its own decision when it comes: the 10 MB result cap (large binary outputs) and
the 200 MB input cap. No other job type is planned; pass 2's entry follows Task 8 of its own plan.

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

Run all confirmed; pass 2's runner entry (after Task 8 and ADR 0068); any other job type; notifications; the launcher;
starting workers from fleet-review (ADR 0063: the PC worker stays off unless asked).
