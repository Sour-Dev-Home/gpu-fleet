# 0039. Pass 1 footage jobs

**Status:** Proposed (maintainer decisions Q149-Q160, 2026-12-01; to be accepted with the phase 9b trial)
**Date:** 2026-12-01
**Builds on:** [0006](0006-lease-lifecycle.md) (leases, lazy expiry), [0012](0012-context-hash-in-result-key.md) (add-only
schema), [0015](0015-data-class-clearance-capabilities.md) (data class, clearance), [0025](0025-presigned-urls-and-aws-federation.md) (S3
inputs), [0026](0026-telemetry-signals.md) (telemetry), [0038](0038-batches-and-progress-view.md) (batches, the progress view).

## Context
Phase 9 reads the game's footage (Metaphor #1013): pass 1 describes each shot by itself, pass 2 (first appearance, order,
names) works on the cached descriptions. Pass 1 is the first job that sends copyrighted video to a worker, and the first that
can fail in a way the worker can name (the model answered, but not in the schema). Today a failed attempt is only a lease
that runs out: three attempts and 3 x the lease time are spent before a human sees "dead", with no reason.

## Decision
- **Footage inputs expire (Q149).** Objects under `inputs/footage/` in the results bucket expire after 14 days, through an
  optional `expire_prefix_days` map on the `private-bucket` module (`{"inputs/footage/" = 14}`). The module's two existing
  rules keep their empty filter; the new rule adds a third action on a narrower filter, which S3 accepts. Results are the
  cache and are kept; `derived` and `open` inputs are not expired.
- **Who may receive footage (Q150).** Footage jobs go only to `pc` and to the maintainer's own Colab, `colab2`. The rule is
  who *controls the machine*, not who owns the hardware: a rented GPU or a volunteer's machine gets none, a notebook session
  the maintainer signs in to does.
- **`POST /fail` (Q151).** Worker role only, like `/complete`. Body `{job_id, lease_token, reason, detail, retryable}`.
  - `reason` is one of `bad_output`, `bad_input`, `model_error`, `oom`, `timeout` (422 otherwise).
  - `detail` is printable ASCII, at most 200 characters, may be empty. It is a **code-plus-counts message**
    (`json parse failed at char 412`, `frames=8 tokens=9120`), never model text, a file name or a title. The broker can
    enforce only the length and the charset (422 otherwise); keeping content out is the worker's job, so the route says so.
  - A stale, unknown, cancelled or finished lease is refused with **409 `{"detail": "lease lost"}`**, exactly as
    `/heartbeat` and `/complete` refuse it. A repeat of a `/fail` that already took effect finds no leased row either, so it
    is the same 409 (a worker whose first answer was lost learns the job is no longer its own, and moves on).
  - `retryable: true` ends the lease now: the job goes back to `queued` while `attempts < max_attempts`, else `dead`.
    `retryable: false` makes it `dead` now. The claim already counted this attempt (`attempts + 1` when it leased), so a fail
    adds nothing: three retryable fails kill a job at max 3, the same as three expired leases. `leased_by` is unchanged.
  - Both store `last_error` = `"<reason>: <detail>"` (or just the reason when the detail is empty): a new add-only `TEXT`
    column (ADR 0012). `last_error` is kept when the job later completes; the view shows it only for dead jobs.
  - Success is 204. The one UPDATE is conditional on the lease token and `state = 'leased'`, so a fail racing a completion or
    a cancel has exactly one winner.
  - Telemetry: counter `fleet.jobs.failed` with labels `reason` (5), `outcome` (`requeued` or `dead`) and `token` (one per
    registry entry), all low-cardinality; and one log line with the reason and outcome, never the detail.
  - The progress view lists `last_error` next to each dead job; `fleet-progress` prints it through its existing
    control-character `clean()`.
- **One schema-checked pass1 JSON (Q152).** The worker's output must parse and match the schema. Prompt, schema and sampling
  settings are versioned together as `pass1-v1`, which is the `prompt_version` and so part of the result key. One repair
  retry in the worker; if that fails too, `/fail` with `bad_output`.
- **The shot is the input (Q153).** The input is the shot's mp4; the worker samples frames with PyAV.
- **Sampling (Q154).** 1 frame per 2 s, at least 2 and at most 8, long side at most 1280 px, `num_ctx` 12288.
- **Model (Q155).** `qwen3-vl:8b`, pinned by Ollama digest in the worker's `models.lock`; the runner refuses a mismatch.
- **Trial clips (Q156).** Cut at shot boundaries, at most 30 s (a longer shot is split with 1 s of overlap), audio removed,
  720p, by `scripts/cut-clip.ps1`.
- **Colab (Q157).** Clips go to `/tmp` only, are deleted after each job and never go to Drive. `colab2` gains `footage` and
  `derived` clearance by a registry roll.
- **`scene` and `shot` (Q158).** Optional `scene` (same rule as a batch, `^[a-z0-9][a-z0-9-]{0,62}$`, a counter id such as
  `ch1-s007`, never a title) and `shot` (an integer 0 to 9999) on `POST /jobs`, any data class; nullable add-only columns.
  They are **not** part of the result key. The batch view adds `scenes`: `{scene, done, total}` per scene, at most 200,
  sorted by scene, within the viewer's clearance. A job's first enqueue keeps its scene and shot (the insert is idempotent).
- **`fleet-enqueue --files PATH...`.** One job per file, in the given order, `shot` = the file's 0-based position, with
  `--model`, `--prompt-version` (both required), `--data-class`, `--batch`, `--scene`. Each file is uploaded under the
  existing input key (the `--upload-inputs` code; a bucket is required). The job id is `<batch>-<first 16 hex of the
  input's SHA-256>`, never the file name (ADR 0038, "job ids carry no content"). A footage file over 200 MB (200 x 1024 x
  1024 bytes) is refused before anything is uploaded. The same file twice in one list is one job.
- **The trial (Q159).** One complete chapter 1 cutscene, then a pass 2 dry run by hand, judged against the guides.
- **Guides (Q160).** Copies of the guides and a cited checklist go into the Metaphor repo before the pass1 prompt is final.
- **Order does not matter in pass 1.** Jobs run in any order, results are cached, and a description records appearance only.
  First appearance, ordering and names are pass 2 (Metaphor #1013).

## Napkin math (why one shot per job)
A shot of 8 frames is about 8 x 1000 = 8K tokens of image input, which is about 1.2 GB of KV cache at the model's size. A
whole cutscene of 15 shots as one request is about 120K tokens, about 18 GB of KV cache on top of the weights, which does not
fit in 16 GB of VRAM. One shot per job also makes each result independently cacheable and each failure small.

## Consequences
- A worker that can name a failure frees the job at once instead of after the lease runs out: a `bad_output` costs seconds,
  not 3 x the lease TTL. A worker that cannot report (a crash) is unchanged: the lease expires.
- `detail` is the worker's text in the broker's database and, through the viewer, on the maintainer's terminal. It is bounded
  and ASCII-only and goes through `clean()`, but nothing stops a worker from putting model text in it: this is a rule for the
  worker's code, checked in its tests, not enforced here.
- A footage input older than 14 days is gone from S3; a re-run after that needs the clips uploaded again (`fleet-enqueue
  --files` does it; results already stored are reused).
- Retryable fails count toward `max_attempts`: a systematic `bad_output` makes every job dead after 3 tries, which is the
  point (poison jobs stop), and `last_error` says why.

## Alternatives considered
- **Fail without a `retryable` flag (the broker decides).** Rejected: only the worker knows whether another try can help
  (`oom` on a smaller frame set can; `bad_input` cannot).
- **A second error code for a repeated `/fail`.** Rejected: the lease is gone either way; the same 409 keeps the worker's
  handling of `/heartbeat`, `/complete` and `/fail` identical.
- **Free text in `detail`, truncated.** Rejected: the view would print model output about copyrighted footage on a terminal.
- **Expiring footage inputs by an S3 tag or a bucket for footage.** Rejected: a prefix rule needs no change to the keys or
  the broker, and the data lock already covers the prefix.
